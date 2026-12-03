"""CaseMindPilot 数据库层。

合并了 CaseMind 的同步 SQLAlchemy session + Alembic 迁移
和 CaseMindPilot 的异步 aitestpilot 引擎。

公共导入：

    from backend.db import Base, session_scope, get_session
    from backend.db import init_db, get_db  # async, for aitestpilot
"""
from backend.db.models import Base  # re-export
from backend.db.session import (
    get_engine,
    get_session,
    init_engine,
    ensure_schema,
    session_scope,
)
from backend.db.engine import init_db, get_db
from backend.db.repository import Repository

__all__ = [
    "Base",
    "get_engine",
    "get_session",
    "init_engine",
    "ensure_schema",
    "session_scope",
    "init_db",
    "get_db",
    "Repository",
]
