"""向量索引二进制存储（替代 vector_store/*.faiss / .npy / .pkl 文件）。

每个 (project, namespace, backend) 一行，payload 存完整二进制。
K8s 单容器部署无 PVC，容器重启后数据仍在 MySQL 中。

用法：
    from backend.services.vector_blob_store import load_blob, save_blob

    faiss_bytes = load_blob("my_project", "chunks", "faiss")
    save_blob("my_project", "chunks", "faiss", raw_bytes)
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from backend.db.models import VectorBlob
from backend.db.session import session_scope

log = logging.getLogger(__name__)


def load_blob(project: str, namespace: str, backend: str) -> Optional[bytes]:
    """读取向量索引二进制。不存在返回 None。"""
    with session_scope() as s:
        row = s.get(VectorBlob, (project, namespace, backend))
        if row is None:
            return None
        return row.payload


def save_blob(project: str, namespace: str, backend: str, payload: bytes) -> None:
    """写入（或覆盖）向量索引二进制。UPSERT 语义。"""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with session_scope() as s:
        row = s.get(VectorBlob, (project, namespace, backend))
        if row is None:
            row = VectorBlob(
                project=project, namespace=namespace, backend=backend,
                payload=payload, updated_at=now,
            )
            s.add(row)
        else:
            row.payload = payload
            row.updated_at = now


def delete_project(project: str) -> None:
    """删除一个项目下的所有向量索引（级联删除，由 FK 触发也可手动调）。"""
    with session_scope() as s:
        s.query(VectorBlob).filter(VectorBlob.project == project).delete()


__all__ = ["load_blob", "save_blob", "delete_project"]