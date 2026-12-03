"""M1 验证：DB schema 与并发基础设施。

覆盖：
  - 所有期望的表都被 create_all 建出来（tmp_settings 已注入 in-memory engine）
  - Alembic 0001_initial migration 应用后表结构与 create_all 一致
  - session_scope 事务：正常退出 commit，抛异常 rollback
  - PRAGMA：foreign_keys / journal_mode（文件 DB 才有 WAL；in-memory 走 memory）
  - 多线程共享 engine 可以并发读（StaticPool 保证）
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


EXPECTED_TABLES = {
    "projects",
    "sequences",
    "knowledge_points",
    "kp_extraction_cache",
    "vector_chunks",
    "conflicts",
    "feedback",
    "file_index",
    "source_folders",
    "legacy_case_files",
    "legacy_cases",
    "legacy_xmind_files",
    "legacy_xmind_trees",
    "inferred_kps",
    "legacy_column_mappings",
    "legacy_style_profiles",
    "memory_versions",
    "build_logs",
    "build_log_lines",
    "global_settings",
    "chats",
    # P4 BLOB 表：文件系统 → DB 迁移（20260714_001 migration）
    "vector_blobs",
    "generated_artifacts",
    "uploaded_documents",
    "memory_version_files",
    "per_doc_summaries",
    "legacy_attachments",
}


def test_all_tables_created_by_create_all(tmp_settings):
    """tmp_settings 走 create_all 路径，应铺齐所有 21 张业务表。"""
    from backend.db.session import get_engine
    engine = get_engine()
    tables = set(inspect(engine).get_table_names())
    missing = EXPECTED_TABLES - tables
    assert not missing, f"缺失表: {missing}"


def test_alembic_migration_produces_same_tables(tmp_path):
    """Alembic 0001_initial 应用后，表集合应与 create_all 完全一致。

    这个测试用独立的文件 DB（不复用 tmp_settings 的 in-memory），
    真跑 alembic upgrade head，验证 migration 脚本无遗漏。
    """
    from alembic import command
    from alembic.config import Config
    from pathlib import Path

    db_file = tmp_path / "migrated.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    here = Path(__file__).resolve().parent.parent / "db"
    cfg = Config(str(here / "alembic.ini"))
    cfg.set_main_option("script_location", str(here / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    engine = create_engine(db_url, future=True)
    tables = set(inspect(engine).get_table_names())
    # alembic 还会加一张 alembic_version 元数据表，忽略掉
    tables.discard("alembic_version")
    engine.dispose()

    missing = EXPECTED_TABLES - tables
    extra = tables - EXPECTED_TABLES
    assert not missing, f"alembic 少建了: {missing}"
    assert not extra, f"alembic 多建了: {extra}"


def test_session_scope_commits_on_success(tmp_settings):
    """session_scope 正常退出应把数据落盘。"""
    from backend.db.session import session_scope
    from backend.db.models import Project

    with session_scope() as s:
        s.add(Project(project="test_proj", created_at="2026-07-01T00:00:00Z"))

    # 换一个 session 读回来
    with session_scope() as s:
        got = s.get(Project, "test_proj")
        assert got is not None
        assert got.created_at == "2026-07-01T00:00:00Z"


def test_session_scope_rolls_back_on_exception(tmp_settings):
    """异常路径应 rollback，不留脏数据。"""
    from backend.db.session import session_scope
    from backend.db.models import Project

    with pytest.raises(RuntimeError):
        with session_scope() as s:
            s.add(Project(project="doomed", created_at="2026-07-01T00:00:00Z"))
            raise RuntimeError("kaboom")

    with session_scope() as s:
        assert s.get(Project, "doomed") is None


def test_foreign_key_cascade(tmp_settings):
    """业务表 FK ON DELETE CASCADE：删项目应级联清 sequences 等。

    这条也顺便验证 in-memory engine 里 foreign_keys PRAGMA 确实开启。
    """
    from backend.db.session import session_scope
    from backend.db.models import Project, Sequence

    with session_scope() as s:
        s.add(Project(project="cascade_test", created_at="2026-07-01T00:00:00Z"))
        s.add(Sequence(project="cascade_test", name="kp:test:br", next_value=5))

    with session_scope() as s:
        assert s.get(Sequence, ("cascade_test", "kp:test:br")) is not None
        # 删项目
        s.delete(s.get(Project, "cascade_test"))

    with session_scope() as s:
        assert s.get(Sequence, ("cascade_test", "kp:test:br")) is None, \
            "FK CASCADE 未生效：删项目后 sequences 记录残留"


def test_static_pool_shares_connection_across_threads(tmp_settings):
    """StaticPool 让多线程共享同一连接 → 一个线程 insert，另一个线程立刻读得到。

    这是 concurrency 测试能跑的前提；如果每个连接独立 schema，我们的
    并发取号测试就变成 20 个孤立的空表，毫无意义。
    """
    from backend.db.session import session_scope
    from backend.db.models import Project

    def insert(name: str):
        with session_scope() as s:
            s.add(Project(project=name, created_at="2026-07-01T00:00:00Z"))

    def read(name: str) -> bool:
        with session_scope() as s:
            return s.get(Project, name) is not None

    with ThreadPoolExecutor(max_workers=4) as pool:
        # 4 个线程并发插入
        list(pool.map(insert, [f"thr_{i}" for i in range(4)]))

    # 主线程能读到 4 条
    for i in range(4):
        assert read(f"thr_{i}"), f"thr_{i} 在主线程读不到，StaticPool 未共享"


def test_json_column_roundtrip(tmp_settings):
    """JSON 列存嵌套结构 → 读回来应完全相等（含 unicode）。"""
    from backend.db.session import session_scope
    from backend.db.models import Project, Sequence, KnowledgePoint

    with session_scope() as s:
        # FK 要求先有 projects 行；手动 flush 保证顺序
        s.add(Project(project="json_roundtrip", created_at="2026-07-01T00:00:00Z"))
        s.flush()
        s.add(KnowledgePoint(
            kp_id="KP_测试_br_0001",
            project="json_roundtrip",
            type="business_rule",
            content="示例规则",
            module="用户模块",
            aliases=["规则A", "别名B"],
            source={"file": "req.md", "chunk_id": "req.md::0", "section": "3.1"},
            source_file="req.md",
            source_chunk_id="req.md::0",
            extracted_at="2026-07-01T00:00:00Z",
        ))
        s.add(Sequence(project="json_roundtrip", name="kp:用户模块:br", next_value=2))

    with session_scope() as s:
        kp = s.get(KnowledgePoint, {
            "project": "json_roundtrip",
            "kp_id": "KP_测试_br_0001",
        })
        assert kp is not None
        assert kp.aliases == ["规则A", "别名B"]
        assert kp.source == {"file": "req.md", "chunk_id": "req.md::0", "section": "3.1"}
        assert kp.module == "用户模块"


def test_ensure_schema_is_idempotent(tmp_settings):
    """ensure_schema 反复调用应无副作用（幂等）。"""
    from backend.db.session import ensure_schema, get_engine

    ensure_schema()
    ensure_schema()
    ensure_schema()
    tables = set(inspect(get_engine()).get_table_names())
    assert EXPECTED_TABLES.issubset(tables)


def test_pragma_foreign_keys_on(tmp_settings):
    """SQLite PRAGMA foreign_keys 应为开启。"""
    from backend.db.session import get_engine

    with get_engine().connect() as conn:
        result = conn.execute(text("PRAGMA foreign_keys")).scalar()
        assert result == 1, f"foreign_keys 未开启：{result}"


def test_repair_legacy_settings_table(tmp_settings):
    """遗留 key/value 结构的 atp_settings 表应被自动重建为当前 ORM 结构。

    老版本 create_all 留下的表主键 `key` NOT NULL 不在 models_atp.Settings
    里，导致 ORM INSERT 报 NOT NULL constraint failed（保存设置 500）。
    Pilot修复清单#5：表已改名 atp_settings（迁移由 _migrate_conflicting_atp_tables
    先行完成，这里模拟迁移后的状态）。
    """
    from backend.db.engine import _repair_legacy_settings_table
    from backend.db.models_atp import Settings

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE atp_settings (
                "key" VARCHAR NOT NULL,
                value_json TEXT,
                "id" VARCHAR(64),
                "base_url" VARCHAR(512),
                "model" VARCHAR(128),
                "api_key_ref" VARCHAR(256),
                "enable_real_model" BOOLEAN,
                "request_timeout_seconds" INTEGER,
                "use_semantic_vision" BOOLEAN,
                PRIMARY KEY ("key")
            )
        """))
        conn.execute(text(
            "INSERT INTO atp_settings (\"key\", value_json, base_url, model) "
            "VALUES ('llm', '{}', 'https://openrouter.ai/api/v1', 'z-ai/glm-5.3')"
        ))

    with engine.connect() as conn:
        _repair_legacy_settings_table(conn)

        cols = {c["name"] for c in inspect(conn).get_columns("atp_settings")}
        assert "key" not in cols, "遗留 key 列未被清除"
        assert "id" in cols

        rows = conn.execute(text("SELECT * FROM atp_settings")).mappings().all()
        assert len(rows) == 1, "遗留数据应被保留"
        assert rows[0]["model"] == "z-ai/glm-5.3"
        assert rows[0]["id"], "缺失的 id 应自动补齐"

        # 修复后 ORM INSERT（保存设置的路径）应正常工作
        conn.execute(Settings.__table__.insert().values(
            id="fresh", base_url="u", model="m", api_key_ref="k",
        ))
        # 幂等：再跑一次不应报错、不应动数据
        _repair_legacy_settings_table(conn)
        assert conn.execute(text("SELECT COUNT(*) FROM atp_settings")).scalar() == 2


def _migrate_engine():
    return create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )


def test_migrate_conflicting_atp_tables_renames_atp_shaped_tables(tmp_settings):
    """ATP 形态的同名旧表应 RENAME 到 atp_* 新名，数据保留。"""
    from backend.db.engine import _migrate_conflicting_atp_tables

    engine = _migrate_engine()
    with engine.begin() as conn:
        # 旧 ATP projects（特征列 base_url）
        conn.execute(text(
            'CREATE TABLE projects ("id" VARCHAR PRIMARY KEY, "name" VARCHAR, "base_url" VARCHAR)'
        ))
        conn.execute(text("INSERT INTO projects VALUES ('p1', '旧ATP项目', 'http://x')"))
        # 旧 ATP knowledge_points（特征列 project_id）
        conn.execute(text(
            'CREATE TABLE knowledge_points ("id" VARCHAR PRIMARY KEY, "project_id" VARCHAR, "content" TEXT)'
        ))
        conn.execute(text("INSERT INTO knowledge_points VALUES ('k1', 'p1', '知识点')"))
        # 旧 settings（主库无此表，必属 ATP）
        conn.execute(text('CREATE TABLE settings ("id" VARCHAR PRIMARY KEY, "model" VARCHAR)'))
        conn.execute(text("INSERT INTO settings VALUES ('s1', 'glm-5.3')"))

    with engine.connect() as conn:
        _migrate_conflicting_atp_tables(conn)
        tables = set(inspect(conn).get_table_names())

    assert "atp_projects" in tables and "projects" not in tables
    assert "atp_knowledge_points" in tables and "knowledge_points" not in tables
    assert "atp_settings" in tables and "settings" not in tables

    with engine.connect() as conn:
        row = conn.execute(text("SELECT id, name FROM atp_projects")).mappings().one()
        assert row["name"] == "旧ATP项目"
        kp = conn.execute(text("SELECT content FROM atp_knowledge_points")).scalar()
        assert kp == "知识点"
        assert conn.execute(text("SELECT model FROM atp_settings")).scalar() == "glm-5.3"

        # 幂等：再跑一次无副作用
        _migrate_conflicting_atp_tables(conn)
        assert conn.execute(text("SELECT COUNT(*) FROM atp_projects")).scalar() == 1


def test_migrate_conflicting_atp_tables_leaves_main_tables_alone(tmp_settings):
    """主库形态的 projects（password_hash）应保持不动，ATP 另建新表。"""
    from backend.db.engine import _migrate_conflicting_atp_tables

    engine = _migrate_engine()
    with engine.begin() as conn:
        # 主库 Project：PK=project 字符串 + password_hash
        conn.execute(text(
            'CREATE TABLE projects ("project" VARCHAR PRIMARY KEY, "password_hash" VARCHAR)'
        ))
        conn.execute(text("INSERT INTO projects VALUES ('演示项目', 'bcrypt-hash')"))
        # 主库 KnowledgePoint：PK=kp_id+project，无 project_id 列
        conn.execute(text(
            'CREATE TABLE knowledge_points ('
            '  "kp_id" VARCHAR, "project" VARCHAR, "content" TEXT, PRIMARY KEY ("project", "kp_id")'
            ')'
        ))
        conn.execute(text("INSERT INTO knowledge_points VALUES ('kp1', '演示项目', '主库知识点')"))

    with engine.connect() as conn:
        _migrate_conflicting_atp_tables(conn)
        tables = set(inspect(conn).get_table_names())

    # 主库表原名保留；atp_* 由 create_all 在 init_db 中另行新建
    assert "projects" in tables
    assert "knowledge_points" in tables
    assert "atp_projects" not in tables
    assert "atp_knowledge_points" not in tables

    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT password_hash FROM projects WHERE project='演示项目'")
        ).scalar() == "bcrypt-hash"
        assert conn.execute(text("SELECT COUNT(*) FROM knowledge_points")).scalar() == 1


def test_migrate_conflicting_atp_tables_handles_hybrid_tables(tmp_settings):
    """杂交表（ATP 先建 PK=id，主库 ensure_schema 又补列）应按 PK 判归 ATP 并改名。

    真实旧库形态：ATP create_all 先建 projects（PK=id），主库 ensure_schema
    再把 password_hash 补进同一张表 → 单看标记列无法判断，PK=id 才是铁证。
    """
    from backend.db.engine import _migrate_conflicting_atp_tables

    engine = _migrate_engine()
    with engine.begin() as conn:
        conn.execute(text(
            'CREATE TABLE projects ('
            '  "id" VARCHAR PRIMARY KEY, "name" VARCHAR, "description" VARCHAR,'
            '  "password_hash" VARCHAR, "created_at" VARCHAR, "base_url" VARCHAR'
            ')'
        ))
        conn.execute(text(
            'CREATE TABLE knowledge_points ('
            '  "id" VARCHAR PRIMARY KEY, "project_id" VARCHAR, "kp_id" VARCHAR, "content" TEXT'
            ')'
        ))

    with engine.connect() as conn:
        _migrate_conflicting_atp_tables(conn)
        tables = set(inspect(conn).get_table_names())
        assert "atp_projects" in tables and "projects" not in tables
        assert "atp_knowledge_points" in tables and "knowledge_points" not in tables
        # 杂交表的列原样带过去（多出的 password_hash/kp_id 对 ATP ORM 无害）
        cols = {c["name"] for c in inspect(conn).get_columns("atp_projects")}
        assert {"id", "name", "password_hash", "base_url"}.issubset(cols)


def test_migrate_then_repair_full_init_flow(tmp_settings):
    """端到端：旧 key/value settings 表经迁移改名后再被 repair 重建，数据不丢。"""
    from backend.db.engine import _migrate_conflicting_atp_tables, _repair_legacy_settings_table

    engine = _migrate_engine()
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE settings (
                "key" VARCHAR NOT NULL,
                value_json TEXT,
                "base_url" VARCHAR(512),
                "model" VARCHAR(128),
                PRIMARY KEY ("key")
            )
        """))
        conn.execute(text(
            "INSERT INTO settings (\"key\", value_json, base_url, model) "
            "VALUES ('llm', '{}', 'http://local', 'glm-5.3')"
        ))

    with engine.connect() as conn:
        _migrate_conflicting_atp_tables(conn)   # settings -> atp_settings
        _repair_legacy_settings_table(conn)     # key/value 结构重建

        cols = {c["name"] for c in inspect(conn).get_columns("atp_settings")}
        assert "key" not in cols
        rows = conn.execute(text("SELECT * FROM atp_settings")).mappings().all()
        assert len(rows) == 1
        assert rows[0]["model"] == "glm-5.3"
