"""Versioned snapshots of the project summary and its prompt."""
from __future__ import annotations

import logging
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from threading import Lock, RLock
from weakref import WeakValueDictionary

from sqlalchemy import select, update

from backend.core.project import project_manager
from backend.core.timeutil import utc_iso_z
from backend.db.models import MemoryVersion, MemoryVersionFile, Project
from backend.db.session import session_scope

logger = logging.getLogger(__name__)
MEMORY_FILES = ("memory.md", "memory_prompt.txt")
_project_locks = WeakValueDictionary()
_locks_guard = Lock()


@contextmanager
def memory_write_lock(project: str, *, blocking: bool = True):
    with _locks_guard:
        lock = _project_locks.setdefault(project.casefold(), RLock())
    if not lock.acquire(blocking=blocking):
        raise RuntimeError("该项目已有记忆写入任务，请等待任务结束")
    try:
        yield
    finally:
        lock.release()

def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


def _versions_dir(project: str) -> Path:
    d = project_manager.mem_dir(project) / "versions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_files(session, project: str, version: str, files: dict[str, str]) -> None:
    now = utc_iso_z()
    for name, value in files.items():
        row = session.get(MemoryVersionFile, (project, version, name))
        if row is None:
            session.add(MemoryVersionFile(project=project, version_id=version, filename=name,
                                          content=value, created_at=now))
        else:
            row.content = value
            row.created_at = now


def current_revision(project: str) -> str | None:
    with session_scope() as session:
        row = session.get(MemoryVersionFile, (project, "current", "state"))
        return row.content if row is not None else None


def write_current(session, project: str, memory_md: str, prompt: str,
                  *, expected_revision: str | None) -> None:
    _ensure_project(session, project)
    revision = uuid.uuid4().hex
    if expected_revision is None:
        session.add(MemoryVersionFile(project=project, version_id="current", filename="state",
                                      content=revision, created_at=utc_iso_z()))
        session.flush()
    else:
        result = session.execute(update(MemoryVersionFile).where(
            MemoryVersionFile.project == project, MemoryVersionFile.version_id == "current",
            MemoryVersionFile.filename == "state", MemoryVersionFile.content == expected_revision,
        ).values(content=revision, created_at=utc_iso_z()))
        if result.rowcount != 1:
            raise RuntimeError("项目记忆在操作期间另有更新，请重新加载后重试")
    _write_files(session, project, "current", dict(zip(MEMORY_FILES, (memory_md, prompt))))


def read_current(project: str) -> tuple[str, str]:
    with session_scope() as session:
        files = {row.filename: row.content for row in session.scalars(select(MemoryVersionFile).where(
            MemoryVersionFile.project == project, MemoryVersionFile.version_id == "current",
        ))}
    root = project_manager.mem_dir(project)
    for name in MEMORY_FILES:
        if name not in files:
            path = root / name
            files[name] = path.read_text(encoding="utf-8") if path.is_file() else ""
    return files["memory.md"], files["memory_prompt.txt"]


def read_user_notes(project: str) -> str:
    with session_scope() as session:
        row = session.get(MemoryVersionFile, (project, "current", "user_notes"))
        if row is not None:
            return row.content
    directory = project_manager.mem_dir(project) / "per_doc"
    notes = []
    for path in sorted(directory.glob("augment_*.md")):
        _, separator, contents = path.read_text(encoding="utf-8").partition("## 用户提供\n")
        if separator and contents.strip():
            notes.append(contents.strip())
    return "\n\n".join(notes)


def save_user_notes(session, project: str, contents: str) -> None:
    _write_files(session, project, "current", {"user_notes": contents})


def mirror_current(project: str, memory_md: str, prompt: str) -> bool:
    """Keep local exports of the authoritative database projection."""
    root = project_manager.mem_dir(project)
    ok = True
    for name, value in zip(MEMORY_FILES, (memory_md, prompt)):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(value)
            os.replace(temporary, root / name)
        except OSError:
            logger.warning("记忆文件副本写入失败 [%s/%s]", project, name, exc_info=True)
            ok = False
        finally:
            if temporary is not None and temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    logger.warning("无法清理记忆临时文件 [%s]", project)
    return ok


def record_version(session, project: str, source: str, summary: str,
                   memory_md: str, prompt: str) -> dict:
    _ensure_project(session, project)
    ids = session.scalars(select(MemoryVersion.version_id).where(MemoryVersion.project == project))
    next_num = max((int(vid[1:]) for vid in ids if re.fullmatch(r"v[0-9]+", vid)), default=0) + 1
    vid = f"v{next_num:03d}"
    created_at = utc_iso_z()
    session.execute(update(MemoryVersion).where(
        MemoryVersion.project == project, MemoryVersion.is_current.is_(True),
    ).values(is_current=False))
    session.add(MemoryVersion(project=project, version_id=vid, created_at=created_at,
                              source=source, summary=summary, is_current=True))
    _write_files(session, project, vid, dict(zip(MEMORY_FILES, (memory_md, prompt))))
    return {"id": vid, "created_at": created_at, "source": source, "summary": summary}


def create_version(project: str, source: str, summary: str) -> dict | None:
    with memory_write_lock(project):
        memory_md, prompt = read_current(project)
        if not memory_md and not (project_manager.mem_dir(project) / "memory.md").exists():
            return None
        with session_scope() as session:
            return record_version(session, project, source, summary, memory_md, prompt)


def list_versions(project: str) -> list[dict]:
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(MemoryVersion)
                .where(MemoryVersion.project == project)
                .order_by(MemoryVersion.created_at.desc(), MemoryVersion.version_id.desc())
            ).all()
        return [
            {"id": r.version_id, "created_at": r.created_at or "",
             "source": r.source or "", "summary": r.summary or "", "scope": "summary"}
            for r in rows
        ]
    except Exception:
        return []


def get_version(project: str, version_id: str) -> dict | None:
    """读取版本快照。DB 优先，fallback 文件系统。"""
    if not re.fullmatch(r"v[0-9]+", version_id):
        return None
    try:
        from backend.services.memory_file_store import read_version_file
        md = read_version_file(project, version_id, "memory.md")
        if md is not None:
            result = {"id": version_id, "memory_md": md, "scope": "summary"}
            prompt = read_version_file(project, version_id, "memory_prompt.txt")
            if prompt is not None:
                result["memory_prompt"] = prompt
            return result
    except Exception:
        pass

    vdir = _versions_dir(project) / version_id
    mem_file = vdir / "memory.md"
    if not mem_file.exists():
        return None
    result = {
        "id": version_id,
        "memory_md": mem_file.read_text(encoding="utf-8"),
        "scope": "summary",
    }
    prompt_file = vdir / "memory_prompt.txt"
    if prompt_file.exists():
        result["memory_prompt"] = prompt_file.read_text(encoding="utf-8")
    return result


def restore_version(project: str, version_id: str) -> dict:
    with memory_write_lock(project):
        data = get_version(project, version_id)
        if data is None:
            raise ValueError(f"版本不存在: {version_id}")
        memory_md, prompt = data["memory_md"], data.get("memory_prompt", "")
        revision = current_revision(project)
        with session_scope() as session:
            write_current(session, project, memory_md, prompt, expected_revision=revision)
            session.execute(
                update(MemoryVersion)
                .where(MemoryVersion.project == project, MemoryVersion.is_current == True)
                .values(is_current=False)
            )
            session.execute(
                update(MemoryVersion)
                .where(MemoryVersion.project == project, MemoryVersion.version_id == version_id)
                .values(is_current=True)
            )
        mirror_synced = mirror_current(project, memory_md, prompt)
    return {"ok": True, "restored": version_id, "scope": "summary", "mirror_synced": mirror_synced}
