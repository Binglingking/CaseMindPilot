"""memory 版本文件 + 单文档摘要存储（替代 memory/<project>/versions/* + per_doc/*）。

K8s 单容器无 PVC，所有文本内容存入 MySQL：
  - MemoryVersionFile: 版本快照（memory.md / memory_prompt.txt）
  - PerDocSummary: 逐文档 LLM 摘要
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from backend.db.models import MemoryVersionFile, PerDocSummary
from backend.db.session import session_scope

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- 版本文件 ----

def save_version_file(project: str, version_id: str, filename: str, content: str) -> None:
    """写入一个版本快照文件。已存在则覆盖。"""
    now = _now()
    with session_scope() as s:
        row = s.get(MemoryVersionFile, (project, version_id, filename))
        if row is None:
            row = MemoryVersionFile(
                project=project, version_id=version_id, filename=filename,
                content=content, created_at=now,
            )
            s.add(row)
        else:
            row.content = content
            row.created_at = now


def read_version_file(project: str, version_id: str, filename: str) -> Optional[str]:
    """读取一个版本快照文件的内容。不存在返回 None。"""
    with session_scope() as s:
        row = s.get(MemoryVersionFile, (project, version_id, filename))
        return row.content if row else None


def delete_version_files(project: str, version_id: str) -> int:
    """删除某个版本的所有文件。返回删除行数。"""
    with session_scope() as s:
        return (
            s.query(MemoryVersionFile)
            .filter(MemoryVersionFile.project == project,
                    MemoryVersionFile.version_id == version_id)
            .delete()
        )


def delete_all_version_files(project: str) -> int:
    """删除某项目所有版本文件。"""
    with session_scope() as s:
        return (
            s.query(MemoryVersionFile)
            .filter(MemoryVersionFile.project == project)
            .delete()
        )


# ---- 单文档摘要 ----

def save_per_doc(project: str, doc_hash: str, content: str) -> None:
    """写入一个单文档摘要。已存在则覆盖。"""
    now = _now()
    with session_scope() as s:
        row = s.get(PerDocSummary, (project, doc_hash))
        if row is None:
            row = PerDocSummary(
                project=project, doc_hash=doc_hash,
                content=content, updated_at=now,
            )
            s.add(row)
        else:
            row.content = content
            row.updated_at = now


def read_per_doc(project: str, doc_hash: str) -> Optional[str]:
    """读取一个单文档摘要。不存在返回 None。"""
    with session_scope() as s:
        row = s.get(PerDocSummary, (project, doc_hash))
        return row.content if row else None


def delete_per_doc(project: str, doc_hash: str) -> bool:
    """删除一个单文档摘要。"""
    with session_scope() as s:
        row = s.get(PerDocSummary, (project, doc_hash))
        if row is None:
            return False
        s.delete(row)
        return True


def delete_all_per_docs(project: str) -> int:
    """删除某项目所有单文档摘要。"""
    with session_scope() as s:
        return (
            s.query(PerDocSummary)
            .filter(PerDocSummary.project == project)
            .delete()
        )


__all__ = [
    "save_version_file", "read_version_file", "delete_version_files",
    "delete_all_version_files",
    "save_per_doc", "read_per_doc", "delete_per_doc", "delete_all_per_docs",
]