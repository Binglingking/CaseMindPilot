"""Redis 缓存工具：装饰器 + `get_or_set` 便捷函数。

用法：
    @cache(ttl=86400, key_prefix="llm")
    def call_llm(model: str, prompt: str) -> str: ...

    # 或者手动：
    result = get_or_set("emb:bge:abc123", 604800, lambda: embed_text("hello"))

Key 会自动加 hash 后缀，避免长文本 / 特殊字符做 key 出问题。
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
from typing import Any, Callable, Optional

from backend.db.redis_client import get_redis

log = logging.getLogger(__name__)


def make_key(prefix: str, *parts: Any) -> str:
    """把任意参数拼成一个 Redis key：`prefix:<hash of parts>`。

    hash 用 sha256 前 16 字节，冲突概率 <1/2^64，够业务级用。
    """
    canonical = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
    return f"{prefix}:{digest}"


def get_or_set(key: str, ttl: int, factory: Callable[[], Any]) -> Any:
    """经典 read-through 缓存：命中直接返回；未命中调 factory 生成并写回。

    ttl 秒；factory 返回值须 JSON 可序列化。工厂函数抛异常时不缓存并冒泡。
    """
    r = get_redis()
    try:
        raw = r.get(key)
    except Exception as e:  # NullRedis 不会抛，真实 Redis 断连才会
        log.warning("cache get failed for %s: %s", key, e)
        raw = None
    if raw is not None:
        try:
            return json.loads(raw)
        except Exception:
            # 值损坏（比如老版本格式），当作 miss
            log.warning("cache value corrupt at %s, ignoring", key)

    value = factory()
    try:
        serialized = json.dumps(value, ensure_ascii=False, default=str)
        r.setex(key, ttl, serialized)
    except Exception as e:
        log.warning("cache set failed for %s: %s", key, e)
    return value


def cache(ttl: int, key_prefix: str, skip_if: Optional[Callable[..., bool]] = None):
    """把一个纯函数用 Redis 缓存起来。

    ttl : 缓存秒数
    key_prefix : Redis key 前缀（选个能区分业务域的短串，比如 "llm" / "emb"）
    skip_if : 传入原函数参数 → 返回 True 时跳过缓存（例如温度 >0 的 LLM 调用）
    """
    def decorator(fn: Callable[..., Any]):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if skip_if is not None:
                try:
                    if skip_if(*args, **kwargs):
                        return fn(*args, **kwargs)
                except Exception:
                    # skip_if 内部报错就当不跳过
                    pass
            key = make_key(key_prefix, fn.__module__, fn.__name__, args, kwargs)
            return get_or_set(key, ttl, lambda: fn(*args, **kwargs))
        return wrapper
    return decorator


def invalidate(pattern: str) -> int:
    """删除匹配 pattern 的所有 key。用于设置更新后主动清缓存。

    注意：SCAN 在大 key 空间下可能耗时；只用于低频操作（比如 features 保存后）。
    """
    r = get_redis()
    try:
        # NullRedis.scan_iter 通过 __getattr__ 返回 noop，跳过循环
        keys = list(getattr(r, "scan_iter", lambda **_: [])(match=pattern))
        if not keys:
            return 0
        return int(r.delete(*keys) or 0)
    except Exception as e:
        log.warning("cache invalidate failed for %s: %s", pattern, e)
        return 0


__all__ = ["cache", "get_or_set", "make_key", "invalidate"]
