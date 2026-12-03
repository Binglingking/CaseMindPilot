"""用户上传文档存储（替代 memory/<project>/uploads/* 文件）。

K8s 单容器部署无 PVC，文档内容存入 MySQL `uploaded_documents` 表。
doc_id 由 sha256(content) 生成，相同内容去重。
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional

from backend.db.models import Project, UploadedDocument
from backend.db.session import session_scope

log = logging.getLogger(__name__)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def upload(project: str, filename: str, content: bytes,
           mime: str = "application/octet-stream") -> dict:
    """上传一个文档。返回 {"doc_id": "...", "existed": bool}。

    相同内容返回已存在的 doc_id（不重复存 BLOB）。
    """
    content_id = _sha256(content)
    name_id = _sha256(filename.encode("utf-8") + b"\0" + content)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    with session_scope() as s:
        if s.get(Project, project) is None:
            raise ValueError("上传资料前请先创建项目")
        existing = s.get(UploadedDocument, (project, name_id))
        if existing is None:
            original = s.get(UploadedDocument, (project, content_id))
            existing = original if original is not None and original.filename == filename else None
            doc_id = content_id if original is None else name_id
        if existing is not None:
            # Uploading a historical revision again makes it the current revision.
            if s.query(UploadedDocument).filter_by(project=project, filename=filename).filter(
                UploadedDocument.uploaded_at > existing.uploaded_at,
            ).first() is not None:
                existing.uploaded_at = _now()
            return {"doc_id": existing.doc_id, "existed": True}

        doc = UploadedDocument(
            project=project, doc_id=doc_id,
            filename=filename, ext=ext, mime=mime,
            size=len(content), content=content,
            uploaded_at=_now(),
        )
        s.add(doc)
        return {"doc_id": doc_id, "existed": False}


def read(project: str, doc_id: str) -> Optional[bytes]:
    """读取文档内容。不存在返回 None。"""
    with session_scope() as s:
        row = s.get(UploadedDocument, (project, doc_id))
        return row.content if row else None


def read_info(project: str, doc_id: str) -> Optional[dict]:
    """读取文档元信息（不含 BLOB 内容）。"""
    with session_scope() as s:
        row = s.get(UploadedDocument, (project, doc_id))
        if row is None:
            return None
        return {
            "doc_id": row.doc_id, "filename": row.filename,
            "ext": row.ext, "mime": row.mime, "size": row.size,
            "uploaded_at": row.uploaded_at,
        }


def list_docs(project: str) -> list[dict]:
    """列出某项目下所有上传文档的元信息。"""
    with session_scope() as s:
        rows = (
            s.query(UploadedDocument)
            .filter(UploadedDocument.project == project)
            .order_by(UploadedDocument.uploaded_at.desc(), UploadedDocument.doc_id.desc())
            .all()
        )
        return [
            {
                "doc_id": r.doc_id, "filename": r.filename,
                "ext": r.ext, "mime": r.mime, "size": r.size,
                "uploaded_at": r.uploaded_at,
            }
            for r in rows
        ]


def list_current_docs(project: str) -> list[dict]:
    by_name = {}
    for doc in list_docs(project):
        by_name.setdefault(doc["filename"], doc)
    return list(by_name.values())


def delete(project: str, doc_id: str) -> bool:
    """删除一个文档。返回 True 表示删了，False 表示不存在。"""
    with session_scope() as s:
        row = s.get(UploadedDocument, (project, doc_id))
        if row is None:
            return False
        s.delete(row)
        return True


def delete_all(project: str) -> int:
    """删除一个项目下的所有文档。返回删除行数。"""
    with session_scope() as s:
        count = (
            s.query(UploadedDocument)
            .filter(UploadedDocument.project == project)
            .delete()
        )
        return count


__all__ = ["upload", "read", "read_info", "list_docs", "delete", "delete_all"]
