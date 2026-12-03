"""Per-project file index — drives incremental diff (SQLite)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from sqlalchemy import delete, select

from backend.db.models import FileIndexEntry, Project
from backend.db.session import session_scope


@dataclass
class IndexEntry:
    path: str
    size: int
    mtime: float
    hash: str
    ingested_at: str
    summary_path: str = ""   # relative to mem_dir


@dataclass
class FileIndex:
    files: dict[str, IndexEntry] = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"files": {k: asdict(v) for k, v in self.files.items()}}

    @classmethod
    def from_json(cls, data: dict) -> "FileIndex":
        out = cls()
        for k, v in (data.get("files") or {}).items():
            try:
                out.files[k] = IndexEntry(**v)
            except Exception:
                continue
        return out


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


def index_path(project: str) -> Path:
    """旧 JSON 路径——保留用于兼容性诊断，运行时不再使用。"""
    from backend.core.project import project_manager
    return project_manager.mem_dir(project) / "file_index.json"


def load_index(project: str) -> FileIndex:
    with session_scope() as session:
        rows = session.scalars(
            select(FileIndexEntry).where(FileIndexEntry.project == project)
        ).all()
    idx = FileIndex()
    for row in rows:
        try:
            idx.files[row.path] = IndexEntry(
                path=row.path,
                size=row.size,
                mtime=row.mtime,
                hash=row.hash,
                ingested_at=row.ingested_at or "",
                summary_path=row.summary_path or "",
            )
        except Exception:
            continue
    return idx


def save_index(project: str, idx: FileIndex) -> None:
    with session_scope() as session:
        replace_index(session, project, idx)


def replace_index(session, project: str, idx: FileIndex) -> None:
    _ensure_project(session, project)
    session.execute(delete(FileIndexEntry).where(FileIndexEntry.project == project))
    session.add_all(FileIndexEntry(
        project=project,
        path=path,
        size=entry.size,
        mtime=entry.mtime,
        hash=entry.hash,
        ingested_at=entry.ingested_at,
        summary_path=entry.summary_path,
    ) for path, entry in idx.files.items())
