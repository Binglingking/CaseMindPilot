"""数据库连接与 Session 生命周期。

设计（见 plan §2）：
  - 单进程全局 engine + sessionmaker
  - store 模块用 `session_scope()` 上下文管理器：进入即开事务，正常退出 commit，
    异常 rollback，退出关 session（`expire_on_commit=False` 让返回给上层的对象仍可读）
  - FastAPI route 用 `Depends(get_session)`
  - SQLite PRAGMA：WAL（读不阻塞写）、foreign_keys=ON、busy_timeout=5000（并发抽取
    worker 排队而不是立刻抛 database is locked）
  - `ensure_schema()` 首启跑 alembic upgrade head；测试路径可绕过用 create_all

⚠️ 事务里不要做 LLM 调用 / 长 IO / 阻塞网络请求：SQLite 只允许单 writer，
   事务持有过久会让其他 writer 阻塞到 busy_timeout。
"""
from __future__ import annotations

import logging
import os
from threading import RLock
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

log = logging.getLogger(__name__)


# 全局单例（进程内共享）。测试路径通过 monkeypatch 直接替换这两个引用。
_engine: Optional[Engine] = None
_SessionLocal: Optional[sessionmaker] = None
_single_connection_lock = RLock()
_uses_single_connection = False


# ---------------------------------------------------------------------------
# URL 解析
# ---------------------------------------------------------------------------

def _default_db_path() -> Path:
    """默认 DB 文件位置：memory/casemind.db。

    从 settings.memory_dir 拼出来；这样测试 monkeypatch memory_dir 后
    自动跟着走（虽然测试路径通常直接注入 in-memory engine，不走这里）。
    """
    from backend.config import settings
    return settings.memory_dir / "casemind.db"


def resolve_db_url() -> str:
    """决定 DB URL：CASEMIND_DB_URL env > 默认 sqlite 文件（本地开发兜底）。

    通过 CASEMIND_DB_URL 配置外部数据库；本地开发默认使用 SQLite 文件。
    """
    env_url = os.environ.get("CASEMIND_DB_URL")
    if env_url:
        return env_url
    db_path = _default_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Windows 路径要用 forward slash；as_posix() 处理
    return f"sqlite:///{db_path.as_posix()}"


# ---------------------------------------------------------------------------
# Engine 初始化
# ---------------------------------------------------------------------------

def init_engine(url: Optional[str] = None) -> Engine:
    """初始化全局 engine + SessionLocal。可重复调用（幂等替换）。

    参数
    ----
    url : 显式覆盖 DB URL（测试用）；不传则走 resolve_db_url()。
    """
    global _engine, _SessionLocal, _uses_single_connection

    db_url = url or resolve_db_url()
    log.info("initializing DB engine: %s", _mask_url(db_url))

    # future=True → SQLAlchemy 2.x 风格
    # check_same_thread=false：FastAPI + uvicorn 多线程访问同一连接必须关
    connect_args: dict = {}
    if db_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    engine_options: dict = {
        "future": True,
        "connect_args": connect_args,
    }
    # ``sqlite://`` 是测试用的共享内存数据库。普通连接池会为每个
    # session 建立独立连接，导致表和数据在不同线程中不可见。
    if db_url in {"sqlite://", "sqlite:///:memory:"}:
        engine_options["poolclass"] = StaticPool
        _uses_single_connection = True
    elif db_url.startswith("mysql"):
        _uses_single_connection = False
        # 内网 MySQL 连接池：避免空闲连接被 wait_timeout 踢掉
        engine_options.update({
            "pool_size": 10,
            "max_overflow": 20,
            "pool_pre_ping": True,    # 每次 checkout 前 ping，规避断连
            "pool_recycle": 3600,     # 1 小时强制回收，避免 MySQL 8h wait_timeout
        })
    else:
        _uses_single_connection = False
    _engine = create_engine(db_url, **engine_options)

    # SQLite 专属 PRAGMA：每次 driver-level 连接建立后立刻设置一次
    if db_url.startswith("sqlite"):
        @event.listens_for(_engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            try:
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.execute("PRAGMA busy_timeout=5000")
            finally:
                cur.close()

    _SessionLocal = sessionmaker(
        bind=_engine,
        autoflush=False,
        expire_on_commit=False,   # commit 后对象仍可读，避免 store 返回后 lazy load
        future=True,
    )
    return _engine


def get_engine() -> Engine:
    """获取全局 engine；未初始化会自动 init_engine() 一次（懒加载兜底）。"""
    if _engine is None:
        init_engine()
    assert _engine is not None
    return _engine


# ---------------------------------------------------------------------------
# Schema 管理
# ---------------------------------------------------------------------------

def ensure_schema() -> None:
    """确保 DB schema 是最新的。

    MySQL 首启：`create_all` 建所有表（幂等，已有表跳过），然后
    `alembic stamp head` 标记 migration 历史——这样后续 migration 可以正常跑。
    历史 migration 里的 SQLite hack（PRAGMA、_new 表 rename 等）不会在 MySQL 上执行。

    SQLite 本地/测试：跑 `alembic upgrade head` 走完整历史链。
    """
    from backend.db.models import Base

    engine = get_engine()
    is_mysql = engine.url.get_backend_name() == "mysql"

    if is_mysql:
        # MySQL 首启：create_all 建表 → stamp head
        from backend.db.models_atp import ATPBase
        Base.metadata.create_all(engine)
        ATPBase.metadata.create_all(engine)
        log.info("MySQL tables created (via create_all)")

        # 检查 alembic_version 表是否已 stamp
        from sqlalchemy import text as _sa_text
        from backend.db.migrations import _has_migrations
        if _has_migrations():
            with engine.connect() as conn:
                has_stamp = conn.execute(_sa_text(
                    "SELECT COUNT(*) FROM information_schema.tables "
                    "WHERE table_schema=DATABASE() AND table_name='alembic_version'"
                )).scalar()
            if not has_stamp:
                try:
                    from alembic import command
                    from alembic.config import Config as AlembicConfig
                    here = Path(__file__).parent
                    cfg = AlembicConfig()
                    cfg.set_main_option("script_location", str(here / "migrations"))
                    # SQLAlchemy 2.x 的 str(url) 会把密码遮蔽成 ***，必须显式关闭
                    cfg.set_main_option(
                        "sqlalchemy.url",
                        engine.url.render_as_string(hide_password=False),
                    )
                    command.stamp(cfg, "head")
                    log.info("alembic stamp head (MySQL fresh deploy)")
                except Exception as e:
                    log.warning("alembic stamp failed (%s); migrations will run on next restart", e)
        return

    # SQLite 路径：走 alembic upgrade head
    from backend.db.migrations import _has_migrations
    if _has_migrations():
        try:
            from alembic import command
            from alembic.config import Config as AlembicConfig

            here = Path(__file__).parent
            cfg = AlembicConfig()
            cfg.set_main_option("script_location", str(here / "migrations"))
            cfg.set_main_option(
                "sqlalchemy.url",
                engine.url.render_as_string(hide_password=False),
            )
            command.upgrade(cfg, "head")
            log.info("DB schema up to date (via alembic)")
            return
        except Exception as e:
            log.warning("alembic upgrade failed (%s); falling back to create_all", e)

    # 兜底：直接 create_all（测试路径 & 首启 alembic 未就绪时）
    Base.metadata.create_all(engine)
    log.info("DB schema ensured (via create_all)")


# ---------------------------------------------------------------------------
# Session 工具
# ---------------------------------------------------------------------------

@contextmanager
def session_scope() -> Iterator[Session]:
    """业务代码开事务的标准写法：

        with session_scope() as s:
            s.execute(...)

    正常退出 commit；抛异常 rollback；一律 close。
    """
    if _SessionLocal is None:
        init_engine()
    assert _SessionLocal is not None
    # StaticPool 的内存测试库只有一条底层连接；串行化 session 可避免
    # 多线程测试同时在同一 sqlite3 connection 上开启事务。
    lock = _single_connection_lock if _uses_single_connection else None
    if lock is not None:
        lock.acquire()
    s: Session = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
        if lock is not None:
            lock.release()


def get_session() -> Iterator[Session]:
    """FastAPI Depends 用的 session 生成器。用法：

        @router.get("/x")
        def handler(s: Session = Depends(get_session)):
            ...

    与 session_scope 语义一致，只是 yield 完由 FastAPI 收尾。
    """
    with session_scope() as s:
        yield s


# ---------------------------------------------------------------------------
# 杂项
# ---------------------------------------------------------------------------

def _mask_url(url: str) -> str:
    """日志里遮蔽密码，避免误留。"""
    if "@" not in url:
        return url
    prefix, rest = url.split("://", 1)
    if "@" not in rest:
        return url
    creds, host = rest.split("@", 1)
    if ":" in creds:
        user, _pw = creds.split(":", 1)
        creds = f"{user}:***"
    return f"{prefix}://{creds}@{host}"


__all__ = [
    "init_engine",
    "get_engine",
    "get_session",
    "ensure_schema",
    "session_scope",
    "resolve_db_url",
]
