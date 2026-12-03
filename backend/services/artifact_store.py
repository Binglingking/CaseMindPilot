"""生成物存储（替代 outputs/{testcases,xmind,req_analysis,...}/* 文件）。

K8s 单容器无 PVC，所有生成物（用例、思维导图、报告、截图、PDF 等）存入
MySQL `generated_artifacts` 表。

用法：
    from backend.services.artifact_store import write, read, list_artifacts, delete
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from backend.db.models import GeneratedArtifact
from backend.db.session import session_scope

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write(project: str, kind: str, filename: str, content: bytes,
          mime: str = "application/octet-stream") -> None:
    """写入一个生成物。已存在则覆盖（UPSERT）。"""
    now = _now()
    with session_scope() as s:
        row = s.get(GeneratedArtifact, (project, kind, filename))
        if row is None:
            row = GeneratedArtifact(
                project=project, kind=kind, filename=filename,
                mime=mime, size=len(content), content=content,
                created_at=now, updated_at=now,
            )
            s.add(row)
        else:
            row.mime = mime
            row.size = len(content)
            row.content = content
            row.updated_at = now


def read(project: str, kind: str, filename: str) -> Optional[bytes]:
    """读取生成物内容。不存在返回 None。"""
    with session_scope() as s:
        row = s.get(GeneratedArtifact, (project, kind, filename))
        return row.content if row else None


def read_info(project: str, kind: str, filename: str) -> Optional[dict]:
    """读取元信息（不含 BLOB）。"""
    with session_scope() as s:
        row = s.get(GeneratedArtifact, (project, kind, filename))
        if row is None:
            return None
        return {
            "kind": row.kind, "filename": row.filename,
            "mime": row.mime, "size": row.size,
            "created_at": row.created_at, "updated_at": row.updated_at,
        }


def list_artifacts(project: str, kind: Optional[str] = None) -> list[dict]:
    """列出某项目下的生成物（可按 kind 过滤）。"""
    with session_scope() as s:
        q = s.query(GeneratedArtifact).filter(GeneratedArtifact.project == project)
        if kind:
            q = q.filter(GeneratedArtifact.kind == kind)
        q = q.order_by(GeneratedArtifact.updated_at.desc())
        return [
            {
                "kind": r.kind, "filename": r.filename,
                "mime": r.mime, "size": r.size,
                "created_at": r.created_at, "updated_at": r.updated_at,
            }
            for r in q.all()
        ]


def rename(project: str, kind: str, old_name: str, new_name: str) -> bool:
    """重命名一个生成物。返回 True 成功，False 不存在或目标已存在。"""
    with session_scope() as s:
        row = s.get(GeneratedArtifact, (project, kind, old_name))
        if row is None:
            return False
        target = s.get(GeneratedArtifact, (project, kind, new_name))
        if target is not None:
            return False
        # SQLAlchemy 不支持直接改 PK，删旧插新是正确做法
        # 但因为共享 project/kind，只需改 filename PK
        s.delete(row)
        s.flush()
        row2 = GeneratedArtifact(
            project=project, kind=kind, filename=new_name,
            mime=row.mime, size=row.size, content=row.content,
            created_at=row.created_at, updated_at=_now(),
        )
        s.add(row2)
        return True


def delete(project: str, kind: str, filename: str) -> bool:
    """删除一个生成物。返回 True 成功，False 不存在。"""
    with session_scope() as s:
        row = s.get(GeneratedArtifact, (project, kind, filename))
        if row is None:
            return False
        s.delete(row)
        return True


def delete_all(project: str, kind: Optional[str] = None) -> int:
    """删除一个项目下所有（或指定 kind）的生成物。返回删除行数。"""
    with session_scope() as s:
        q = s.query(GeneratedArtifact).filter(GeneratedArtifact.project == project)
        if kind:
            q = q.filter(GeneratedArtifact.kind == kind)
        return q.delete()


__all__ = ["write", "read", "read_info", "list_artifacts", "rename", "delete", "delete_all"]