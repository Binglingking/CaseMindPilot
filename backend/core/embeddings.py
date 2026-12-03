"""Sentence-transformers backed embeddings (lazy loaded, cached).

Redis 缓存策略（P2）：
- 每个 `text` 的 embedding 结果按 `emb:{model}:{sha256(text)}` 缓存 7 天
- 缓存 miss 走真实 SentenceTransformer.encode
- NullRedis 场景下所有 get 返回 None → 每次都走真实调用（本地开发可接受）

对外接口 `embed(texts) -> ndarray` 保持不变；调用方无需感知缓存层。
"""
from __future__ import annotations

import base64
import hashlib
import logging
import threading
from typing import Optional

import numpy as np

from backend.config import settings
from backend.db.redis_client import get_redis

log = logging.getLogger(__name__)


_model = None
_lock = threading.Lock()

# 7 天 —— embedding 结果对同一文本是纯函数，长 TTL 收益最大
_EMB_TTL = 7 * 24 * 3600


def _load():
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer
                _model = SentenceTransformer(settings.embedding_model)
    return _model


def _cache_key(text: str) -> str:
    """Key 里带 model 名，切换模型时自动隔离。"""
    h = hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]
    return f"emb:{settings.embedding_model}:{h}"


def _decode_vec(raw: str) -> Optional[np.ndarray]:
    """base64 → float32 向量。失败返回 None。"""
    try:
        return np.frombuffer(base64.b64decode(raw), dtype="float32")
    except Exception:
        return None


def _encode_vec(vec: np.ndarray) -> str:
    return base64.b64encode(vec.astype("float32").tobytes()).decode("ascii")


def embed(texts: list[str]) -> np.ndarray:
    """批量嵌入。命中缓存的直接返回，未命中的一起送 encode 后回写。"""
    if not texts:
        return np.zeros((0, 512), dtype="float32")

    r = get_redis()
    # 1) 尝试逐条命中 Redis
    keys = [_cache_key(t) for t in texts]
    cached: list[Optional[np.ndarray]] = [None] * len(texts)
    try:
        raws = r.mget(keys) if hasattr(r, "mget") else [r.get(k) for k in keys]
    except Exception as e:
        log.warning("embed cache mget failed: %s", e)
        raws = [None] * len(texts)

    for i, raw in enumerate(raws or []):
        if raw:
            v = _decode_vec(raw)
            if v is not None:
                cached[i] = v

    # 2) 收集 miss 的索引，一次性 encode
    miss_idx = [i for i, v in enumerate(cached) if v is None]
    if miss_idx:
        model = _load()
        miss_texts = [texts[i] for i in miss_idx]
        vecs = model.encode(miss_texts, normalize_embeddings=True, convert_to_numpy=True)
        vecs = vecs.astype("float32")

        # 3) 回写 Redis + 填回 cached
        for k, i in enumerate(miss_idx):
            cached[i] = vecs[k]
            try:
                r.setex(keys[i], _EMB_TTL, _encode_vec(vecs[k]))
            except Exception as e:
                log.warning("embed cache setex failed: %s", e)

    # 4) 组装完整矩阵
    return np.stack(cached, axis=0).astype("float32")


def dim() -> int:
    model = _load()
    return int(model.get_sentence_embedding_dimension())
