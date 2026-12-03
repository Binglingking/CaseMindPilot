"""统一 features 读写接口：Redis L1 → 文件持久化 L2。

原来 features 直接读写 `memory/_global/features.json`。K8s 部署里这个文件
每次容器重启就会重置到默认值——所以要么把它迁到 MySQL（P3 之后 global_settings 表可用），
要么把 Redis 当第一优先级（写穿透到文件，读优先 Redis）。

当前 P2 阶段：Redis 命中直接返回；未命中回退读文件（保留原逻辑）。
P3 完成后可以再加一层 `global_settings` 表兜底，让容器无本地文件也能读到。

Key 设计：
  global:features                60s TTL（每请求都读，短 TTL 平衡新鲜度和 hot-path 延迟）
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Optional

from backend import config as _cfg
from backend.config import Features
from backend.db.redis_client import get_redis
from backend.services import cache_service

log = logging.getLogger(__name__)

_REDIS_KEY = "global:features"
_TTL_SECONDS = 60   # 短 TTL：用户在设置页改后最多 60s 后各请求生效
_lock = threading.Lock()


def load_features() -> Features:
    """读取 features：Redis 命中直接返回；未命中读文件，回填 Redis。"""
    r = get_redis()
    try:
        raw = r.get(_REDIS_KEY)
        if raw:
            return Features.model_validate(json.loads(raw))
    except Exception as e:
        log.warning("feature_store: redis get failed: %s", e)

    # miss → 从文件读
    features = _load_from_file()

    # 回填 Redis（失败也不阻断）
    try:
        r.setex(_REDIS_KEY, _TTL_SECONDS, json.dumps(features.model_dump(), ensure_ascii=False))
    except Exception as e:
        log.warning("feature_store: redis setex failed: %s", e)

    return features


def save_features(features: Features) -> None:
    """写入 features：先写文件（主存储），再主动失效 Redis。

    不直接 SET Redis 是因为 TTL 触发下次读时会自动回填，避开双写不一致窗口。
    """
    with _lock:
        _save_to_file(features)

    # 主动失效，让下一次 load 走文件重新加载
    try:
        get_redis().delete(_REDIS_KEY)
    except Exception as e:
        log.warning("feature_store: redis del failed: %s", e)


def _load_from_file() -> Features:
    path = _cfg.FEATURES_STORE_PATH
    if not path.exists():
        return Features()
    try:
        return Features.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except Exception as e:
        log.warning("feature_store: load file failed: %s", e)
        return Features()


def _save_to_file(features: Features) -> None:
    path = _cfg.FEATURES_STORE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(features.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


__all__ = ["load_features", "save_features"]
