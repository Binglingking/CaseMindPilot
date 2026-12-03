"""Alembic 环境入口（online 模式，支持 SQLite 和 MySQL）。

关键点：
  - target_metadata 从 backend.db.models 拉，autogenerate 才能识别新表/字段
  - render_as_batch=True 仅 SQLite（SQLite 原生不支持 ALTER COLUMN，
    alembic batch mode 会自动生成 create-tmp-table + copy + rename 三段式）
  - MySQL 8 原生支持 ALTER TABLE，不需 batch mode
  - sqlalchemy.url 允许上层 command.upgrade() 传入覆盖（session.ensure_schema 会传）
"""
from __future__ import annotations

from pathlib import Path
import sys

from alembic import context
from sqlalchemy import engine_from_config, pool

# 让 alembic 能 import 到 backend 包（当从 CLI 直接跑 alembic 时）
_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent.parent.parent  # backend/db/migrations → repo root
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.db.models import Base  # noqa: E402

config = context.config

# ⚠️ 故意不调用 logging.config.fileConfig(config.config_file_name)。
# alembic.ini 里的 [loggers] 段会通过 fileConfig 重置所有已注册的 logger
# （默认 disable_existing_loggers=True），把测试里 caplog 抓的
# backend.core.* logger 全部禁掉，导致 test_hybrid_retrieval 里 caplog 检查
# 变成空——虽然 test_db_schema 自身不触碰这些 logger，但只要在同一 pytest
# session 里跑过 alembic upgrade，下游用 caplog 的测试就都受牵连。
# ensure_schema() 是被 backend/main.py 静默调用的，不需要 alembic 的日志配置；
# migrations 本身用 print + 默认 logger 即可。

target_metadata = Base.metadata


def _get_dialect_name() -> str:
    """获取当前连接的 dialect 名称（"sqlite" | "mysql"）。"""
    url = config.get_main_option("sqlalchemy.url")
    if url:
        if "sqlite" in url:
            return "sqlite"
        if "mysql" in url:
            return "mysql"
    # 线上模式能从 connection 取
    try:
        conn = getattr(context, "_proxy", None)
        if conn is None:
            conn = context.get_bind()
        if conn is not None:
            return conn.dialect.name
    except Exception:
        pass
    return "sqlite"  # 默认假设 SQLite


_IS_SQLITE = _get_dialect_name() == "sqlite"


def run_migrations_offline() -> None:
    """离线模式：生成 SQL 而不连库。CI/CD 场景可用，本项目不常用。"""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=_IS_SQLITE,   # 仅 SQLite 需要 batch mode
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：连库执行 upgrade/downgrade。ensure_schema() 走这里。"""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section) or {},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        is_sqlite = connection.dialect.name == "sqlite"
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=is_sqlite,    # MySQL 不需要 batch mode
            compare_type=True,            # 类型变更也生成 migration
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()