"""统一 Redis 客户端封装。

通过 CASEMIND_REDIS_URL 配置 Redis。本地开发未配置时，get_redis() 返回
NullRedis，缓存操作自动跳过。Redis 只存带有效期的缓存。
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any, Optional

log = logging.getLogger(__name__)

# 集群内地址；本地跑时若没 export 这个变量，就会走 NullRedis。
_ENV_URL = os.environ.get("CASEMIND_REDIS_URL", "").strip()


# ---------------------------------------------------------------------------
# NullRedis：本地开发 / 单元测试兜底
# ---------------------------------------------------------------------------

class NullRedis:
    """空实现——所有操作都成功但不做任何事。

    这样上层不用在每次调 Redis 前判 `if redis:`；同时本地开发不需要真起
    Redis 就能跑（缓存失效走 DB 兜底路径）。
    """

    def get(self, *_a, **_kw) -> None:
        return None

    def set(self, *_a, **_kw) -> bool:
        return True

    def setex(self, *_a, **_kw) -> bool:
        return True

    def delete(self, *_a, **_kw) -> int:
        return 0

    def exists(self, *_a, **_kw) -> int:
        return 0

    def ping(self) -> bool:
        # readyz 用它探测 Redis 是否配好；返回 False 让 readyz 知道当前没配
        return False

    def incr(self, *_a, **_kw) -> int:
        return 1

    def expire(self, *_a, **_kw) -> bool:
        return True

    # pipeline / pubsub 的最小接口——业务真需要时再加

    def __getattr__(self, name: str) -> Any:
        # 未定义的方法一律返回 None，避免 AttributeError 打断业务
        def _noop(*_a, **_kw):
            return None
        return _noop


# ---------------------------------------------------------------------------
# 同步客户端
# ---------------------------------------------------------------------------

_sync_client: Optional[Any] = None
_sync_lock = threading.Lock()


def get_redis() -> Any:
    """获取同步 Redis 客户端。首次调用时懒初始化。

    环境变量 `CASEMIND_REDIS_URL` 未设置时返回 `NullRedis`。
    连接失败也返回 `NullRedis`（记 warning），避免启动阶段挂掉。
    """
    global _sync_client
    if _sync_client is not None:
        return _sync_client
    with _sync_lock:
        if _sync_client is not None:
            return _sync_client
        if not _ENV_URL:
            log.info("CASEMIND_REDIS_URL not set; using NullRedis (no-op cache)")
            _sync_client = NullRedis()
            return _sync_client
        try:
            import redis  # type: ignore
            pool = redis.ConnectionPool.from_url(
                _ENV_URL, decode_responses=True, max_connections=32,
                socket_connect_timeout=3, socket_timeout=5,
            )
            client = redis.Redis(connection_pool=pool)
            # 探活一次；失败就降级到 NullRedis
            client.ping()
            log.info("Redis connected: %s", _mask_url(_ENV_URL))
            _sync_client = client
        except Exception as e:
            log.warning("Redis init failed (%s); falling back to NullRedis", e)
            _sync_client = NullRedis()
        return _sync_client


# ---------------------------------------------------------------------------
# 异步客户端（aitestpilot 用）
# ---------------------------------------------------------------------------

_async_client: Optional[Any] = None
_async_lock = threading.Lock()


def get_async_redis() -> Any:
    """获取异步 Redis 客户端。同样懒初始化 + NullRedis 兜底。

    注意：异步版 NullRedis 的方法必须返回 awaitable。这里做了统一包装。
    """
    global _async_client
    if _async_client is not None:
        return _async_client
    with _async_lock:
        if _async_client is not None:
            return _async_client
        if not _ENV_URL:
            log.info("CASEMIND_REDIS_URL not set; using AsyncNullRedis (no-op cache)")
            _async_client = _AsyncNullRedis()
            return _async_client
        try:
            import redis.asyncio as aioredis  # type: ignore
            _async_client = aioredis.from_url(
                _ENV_URL, decode_responses=True, max_connections=32,
                socket_connect_timeout=3, socket_timeout=5,
            )
        except Exception as e:
            log.warning("Async Redis init failed (%s); falling back to AsyncNullRedis", e)
            _async_client = _AsyncNullRedis()
        return _async_client


class _AsyncNullRedis:
    """异步侧的 NullRedis——每个方法都返回 awaitable。"""

    async def get(self, *_a, **_kw):
        return None

    async def set(self, *_a, **_kw):
        return True

    async def setex(self, *_a, **_kw):
        return True

    async def delete(self, *_a, **_kw):
        return 0

    async def ping(self):
        return False

    async def close(self):
        return None

    def __getattr__(self, name: str):
        async def _noop(*_a, **_kw):
            return None
        return _noop


# ---------------------------------------------------------------------------
# 杂项
# ---------------------------------------------------------------------------

def _mask_url(url: str) -> str:
    """日志遮蔽密码。"""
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


def is_available() -> bool:
    """外部代码判 Redis 是否真的可用（用于 readyz、诊断）。"""
    c = get_redis()
    return not isinstance(c, NullRedis)


__all__ = ["get_redis", "get_async_redis", "is_available", "NullRedis"]
