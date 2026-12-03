"""AITestPilot 的异步 DB 引擎。

生产环境走 MySQL 8（`mysql+asyncmy://...`）。本地开发若未设 `CASEMIND_DB_URL_ASYNC`
则回退到本地 SQLite 文件（`data/casemindpilot.db`），保持原有本地开发体验。

⚠️ 与 `backend/db/session.py` 的同步引擎连接的是**同一个 MySQL 数据库**——所有
ATP 表和 CaseMind 主库表并列共存。`init_db()` 只 `create_all(ATPBase)`，不影响
主库表；`ensure_schema()` 侧同理只处理 `Base`。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

log = logging.getLogger(__name__)


def _default_async_url() -> str:
    """默认 URL：环境变量优先；否则本地 SQLite 兜底。

    通过 CASEMIND_DB_URL_ASYNC 配置外部数据库。
    """
    env_url = os.environ.get("CASEMIND_DB_URL_ASYNC", "").strip()
    if env_url:
        return env_url

    # 本地兜底：SQLite 异步文件
    ROOT_DIR = Path(__file__).resolve().parent.parent.parent
    data_dir = ROOT_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "casemindpilot.db"
    return f"sqlite+aiosqlite:///{db_path.as_posix()}"


DATABASE_URL = _default_async_url()


def _pick_async_driver(url: str) -> str:
    """asyncmy 在 Windows 上偶有 Cython DLL 加载问题；不可用时降级 aiomysql（纯 Python）。

    Linux K8s 容器里 asyncmy 正常，性能更好；Windows 本地开发自动走 aiomysql。
    URL 形如 mysql+asyncmy://... 时做驱动替换，其他 scheme 原样返回。
    """
    if "+asyncmy" not in url:
        return url
    try:
        import asyncmy  # noqa: F401
        return url
    except Exception:
        log.warning("asyncmy unavailable (Windows DLL issue?); falling back to aiomysql")
        return url.replace("+asyncmy", "+aiomysql")


DATABASE_URL = _pick_async_driver(DATABASE_URL)


def _mask_url(url: str) -> str:
    """遮蔽密码用于日志。"""
    if "@" not in url:
        return url
    try:
        prefix, rest = url.split("://", 1)
        creds, host = rest.split("@", 1)
        if ":" in creds:
            user, _pw = creds.split(":", 1)
            creds = f"{user}:***"
        return f"{prefix}://{creds}@{host}"
    except Exception:
        return url


# MySQL 场景的连接池参数——内网连接可能空闲被 wait_timeout 关掉
_is_mysql = DATABASE_URL.startswith("mysql")
_engine_kwargs: dict = {"echo": False}
if _is_mysql:
    _engine_kwargs.update({
        "pool_size": 10,
        "max_overflow": 20,
        "pool_pre_ping": True,     # 每次 checkout 前 ping 一次，规避断连
        "pool_recycle": 3600,       # 1 小时强制回收，避开 MySQL wait_timeout 默认 8h
    })

log.info("ATP async engine: %s", _mask_url(DATABASE_URL))
engine = create_async_engine(DATABASE_URL, **_engine_kwargs)
async_session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db() -> AsyncSession:
    async with async_session_factory() as session:
        yield session


async def init_db():
    """启动时建表。MySQL 首启会自动建 ATP 全部表；已有表跳过。

    MySQL 部署不再走 `_add_missing_columns`——那是 SQLite 时代的 hack。
    将来要加字段用 Alembic migration。SQLite 本地开发保留旧行为，兼容老数据。

    Pilot修复清单#5：ATP 表改名 atp_* 后，先跑同名旧表迁移再 create_all，
    避免旧 "projects"/"knowledge_points"/"settings" 残留干扰新表创建。
    """
    from backend.db.models_atp import ATPBase

    async with engine.begin() as conn:
        # 先迁移同名旧表（改名），create_all 再按新名建表——顺序不能反，
        # 否则 checkfirst 看到 atp_* 已由 create_all 建出就会放弃迁移旧数据。
        if not _is_mysql:
            await conn.run_sync(_migrate_conflicting_atp_tables)
        await conn.run_sync(ATPBase.metadata.create_all)
        # 仅 SQLite 时跑老的 ALTER 兜底，避免 MySQL 上乱操作
        if not _is_mysql:
            await conn.run_sync(_add_missing_columns_sqlite, ATPBase)
        # 修复遗留的 key/value 结构 atp_settings 表（见函数 docstring）
        await conn.run_sync(_repair_legacy_settings_table)


def _migrate_conflicting_atp_tables(connection) -> None:
    """旧库一次性迁移：ATP 与 CaseMind 主库同名表迁到 atp_* 新名（Pilot修复清单#5）。

    历史上 ATP 的 projects/knowledge_points/settings 与主库 models.py 的
    同名表共用一个库且结构不同，create_all checkfirst 谁先建谁生效——
    这是「同库同名不同构」冲突的根源。

    真实旧库还存在「杂交表」：ATP 先建（PK=id），主库 ensure_schema 又把
    password_hash / kp_id 等列补到同一张表上。因此旧表归属按**主键形状**
    判断（ATP 全部以 `id` 为单列主键；主库 projects PK=project、
    knowledge_points PK=(project, kp_id)），标记列只作 PK 不可得时的兜底：

    - ``projects``：PK=id（或含 base_url 且不含 password_hash）→ RENAME 到 atp_projects；
      PK=project 或含 password_hash（纯主库/主库先建）→ 不动，ATP 另建新表。
    - ``knowledge_points``：PK=id（或含 project_id 且不含 kp_id）→ RENAME；
      否则不动。
    - ``settings``：主库从无此表（主库设置走 global_settings）→ 旧表必属 ATP → RENAME。

    幂等：新表已存在或旧表不存在即跳过。仅 SQLite 分支调用；
    MySQL 侧统一走 Alembic（修复清单 #15，延后）。
    """
    from sqlalchemy import inspect, text as sa_text

    try:
        inspector = inspect(connection)
        tables = set(inspector.get_table_names())

        def _cols(name: str) -> set[str]:
            return {c["name"] for c in inspector.get_columns(name)}

        def _pk(name: str) -> set[str]:
            try:
                return set(inspector.get_pk_constraint(name).get("constrained_columns") or [])
            except Exception:  # noqa: BLE001 - 某些方言拿不到 PK 时退回标记列
                return set()

        def _is_atp_shaped(name: str, atp_marker: str, main_marker: str) -> bool:
            pk = _pk(name)
            if pk:
                return pk == {"id"}  # ATP 表统一单列 id 主键
            cols = _cols(name)
            return atp_marker in cols and main_marker not in cols

        renames: list[tuple[str, str]] = []
        if "settings" in tables and "atp_settings" not in tables:
            renames.append(("settings", "atp_settings"))
        if "projects" in tables and "atp_projects" not in tables:
            if _is_atp_shaped("projects", "base_url", "password_hash"):
                renames.append(("projects", "atp_projects"))
            else:
                log.info("legacy 'projects' table belongs to main schema; leaving as-is")
        if "knowledge_points" in tables and "atp_knowledge_points" not in tables:
            if _is_atp_shaped("knowledge_points", "project_id", "kp_id"):
                renames.append(("knowledge_points", "atp_knowledge_points"))
            else:
                log.info("legacy 'knowledge_points' table belongs to main schema; leaving as-is")

        for old, new in renames:
            connection.execute(sa_text(f'ALTER TABLE "{old}" RENAME TO "{new}"'))
            log.warning("migrated legacy ATP table %s -> %s (data preserved)", old, new)
    except Exception as e:
        log.warning("conflicting ATP table migration skipped: %s", e)


def _repair_legacy_settings_table(connection) -> None:
    """修复遗留的 key/value 结构 `atp_settings` 表。

    老版本 create_all 留下的表主键是 `key`（NOT NULL），不在当前 ORM
    （models_atp.Settings，主键 `id`）里。ORM INSERT 不含 `key`，会触发
    NOT NULL constraint failed → 保存设置 500。SQLite 的 ALTER 改不了
    主键，只能重建：旧表改名腾位 → 按当前 ORM 建新表 → 回拷可映射列
    （缺 id 自动补）→ 删旧表。幂等：检测到 `key` 列才动手。

    Pilot修复清单#5：表已改名 atp_settings；旧名 "settings" 的迁移在
    `_migrate_conflicting_atp_tables` 里先行完成。
    """
    from uuid import uuid4

    from sqlalchemy import inspect, text as sa_text
    from sqlalchemy.schema import CreateTable

    try:
        inspector = inspect(connection)
        tables = inspector.get_table_names()
        if "atp_settings" not in tables:
            return
        cols = {c["name"] for c in inspector.get_columns("atp_settings")}
        if "key" not in cols:
            # 已是新结构；若上次修复中途失败残留了 legacy 表，顺手清掉
            if "atp_settings_legacy" in tables:
                connection.execute(sa_text('DROP TABLE "atp_settings_legacy"'))
            return

        from backend.db.models_atp import Settings
        log.warning("repairing legacy 'atp_settings' table (key/value schema detected)")

        legacy_name = "atp_settings_legacy"
        connection.execute(sa_text(f'DROP TABLE IF EXISTS "{legacy_name}"'))
        connection.execute(sa_text(f'ALTER TABLE "atp_settings" RENAME TO "{legacy_name}"'))

        connection.execute(sa_text(
            str(CreateTable(Settings.__table__).compile(dialect=connection.dialect))
        ))

        target_cols = [c.name for c in Settings.__table__.columns]
        rows = connection.execute(sa_text(f'SELECT * FROM "{legacy_name}"')).mappings().all()
        payload = []
        for r in rows:
            row = {k: v for k, v in r.items() if k in target_cols and v is not None}
            if not row.get("id"):
                row["id"] = str(uuid4())
            payload.append(row)
        if payload:
            connection.execute(Settings.__table__.insert(), payload)

        connection.execute(sa_text(f'DROP TABLE "{legacy_name}"'))
        log.info("legacy 'atp_settings' table rebuilt (%d row(s) preserved)", len(payload))
    except Exception as e:
        log.warning("legacy settings table repair skipped: %s", e)


def _add_missing_columns_sqlite(connection, base) -> None:
    """向旧 SQLite ATP 数据库补齐新增字段（保留历史数据）。

    只在 SQLite 分支跑。MySQL 侧统一走 Alembic。
    """
    from sqlalchemy import inspect, text as sa_text

    inspector = inspect(connection)
    for table in base.metadata.sorted_tables:
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing:
                continue
            type_sql = column.type.compile(dialect=connection.dialect)
            connection.execute(sa_text(
                f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {type_sql}'
            ))
