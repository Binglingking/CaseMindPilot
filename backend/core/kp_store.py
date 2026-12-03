"""知识点持久化。

结构化知识点和序号保存在 SQLite 中；抽取缓存仍是按 chunk 存放的文件，便于
直接检查和清理。JSON 文件名常量只保留给一次性迁移工具使用，不参与运行时读写。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.core.project import project_manager
from backend.db.models import KnowledgePoint as KnowledgePointRow
from backend.db.models import Project, Sequence
from backend.db.session import session_scope
from backend.schemas.knowledge_point import KnowledgePoint


KP_FILE = "knowledge_points.json"
SEQ_FILE = "knowledge_points.seq.json"
CACHE_DIR = "kp_cache"

TYPE_ABBR = {
    "business_rule": "br",
    "input_constraint": "ic",
    "boundary": "bd",
    "exception_flow": "ef",
    "acceptance_criteria": "ac",
    "api_spec": "as",
    "data_field": "df",
}

_SLUG_KEEP = re.compile(r"[A-Za-z0-9_\-一-鿿]+")
_SEQUENCE_PREFIX = "kp:"


def _kp_path(project: str) -> Path:
    """旧 JSON 路径，仅供迁移工具和兼容性诊断使用。"""
    return project_manager.mem_dir(project) / KP_FILE


def _seq_path(project: str) -> Path:
    return project_manager.mem_dir(project) / SEQ_FILE


def _cache_dir(project: str) -> Path:
    directory = project_manager.mem_dir(project) / CACHE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _chunk_id_safe(chunk_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]+", "_", chunk_id)[:120]


def cache_path(project: str, chunk_id: str) -> Path:
    return _cache_dir(project) / f"{_chunk_id_safe(chunk_id)}.json"


def error_cache_path(project: str, chunk_id: str) -> Path:
    return _cache_dir(project) / f"{_chunk_id_safe(chunk_id)}.error.json"


def _module_slug(module: str) -> str:
    parts = _SLUG_KEEP.findall(module or "")
    slug = "-".join(parts) if parts else "未分类"
    return slug[:16]


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


def _sequence_name(module_slug: str, type_abbr: str) -> str:
    return f"{_SEQUENCE_PREFIX}{module_slug}:{type_abbr}"


def load_seq(project: str) -> dict[str, dict[str, int]]:
    """以旧 API 的字典格式返回 SQLite 中的 KP 序号。"""
    with session_scope() as session:
        rows = session.scalars(
            select(Sequence).where(
                Sequence.project == project,
                Sequence.name.like(f"{_SEQUENCE_PREFIX}%"),
            )
        ).all()
    result: dict[str, dict[str, int]] = {}
    for row in rows:
        _, module_slug, type_abbr = row.name.split(":", 2)
        result.setdefault(module_slug, {})[type_abbr] = row.next_value - 1
    return result


def save_seq(project: str, sequences: dict[str, dict[str, int]]) -> None:
    """兼容旧 API；完整替换该项目的 KP 序号空间。"""
    with session_scope() as session:
        _ensure_project(session, project)
        session.execute(
            delete(Sequence).where(
                Sequence.project == project,
                Sequence.name.like(f"{_SEQUENCE_PREFIX}%"),
            )
        )
        for module_slug, types in sequences.items():
            for type_abbr, value in types.items():
                session.add(Sequence(
                    project=project,
                    name=_sequence_name(module_slug, type_abbr),
                    next_value=int(value) + 1,
                ))


def next_kp_id(project: str, module: str, kp_type: str) -> str:
    """原子获取下一个项目内 KP ID。"""
    type_abbr = TYPE_ABBR.get(kp_type)
    if not type_abbr:
        raise ValueError(f"未知 KP 类型: {kp_type}")
    module_slug = _module_slug(module)
    sequence_name = _sequence_name(module_slug, type_abbr)
    with session_scope() as session:
        _ensure_project(session, project)
        statement = sqlite_insert(Sequence).values(
            project=project,
            name=sequence_name,
            next_value=2,
        ).on_conflict_do_update(
            index_elements=["project", "name"],
            set_={"next_value": Sequence.next_value + 1},
        ).returning(Sequence.next_value)
        while True:
            next_value = session.execute(statement).scalar_one()
            kp_id = f"KP_{module_slug}_{type_abbr}_{next_value - 1:04d}"
            if session.get(KnowledgePointRow, (project, kp_id)) is None:
                return kp_id


def _row_from_model(project: str, kp: KnowledgePoint) -> KnowledgePointRow:
    source = kp.source.model_dump()
    return KnowledgePointRow(
        project=project,
        kp_id=kp.kp_id,
        type=kp.type,
        content=kp.content,
        module=kp.module,
        aliases=kp.aliases,
        source=source,
        source_file=kp.source.file,
        source_chunk_id=kp.source.chunk_id,
        doc_version=kp.doc_version,
        confidence=kp.confidence,
        extracted_at=kp.extracted_at,
        edited_by_user=kp.edited_by_user,
        orphan=kp.orphan,
        extra={},
    )


def _model_from_row(row: KnowledgePointRow) -> KnowledgePoint:
    data = dict(row.extra or {})
    data.update({
        "kp_id": row.kp_id,
        "type": row.type,
        "content": row.content,
        "module": row.module,
        "aliases": row.aliases or [],
        "source": row.source or {
            "file": row.source_file,
            "chunk_id": row.source_chunk_id,
        },
        "doc_version": row.doc_version,
        "confidence": row.confidence,
        "extracted_at": row.extracted_at,
        "edited_by_user": row.edited_by_user,
        "orphan": row.orphan,
    })
    return KnowledgePoint.model_validate(data)


def load_all(project: str) -> list[KnowledgePoint]:
    with session_scope() as session:
        rows = session.scalars(
            select(KnowledgePointRow)
            .where(KnowledgePointRow.project == project)
            .order_by(KnowledgePointRow.kp_id)
        ).all()
        result: list[KnowledgePoint] = []
        for row in rows:
            try:
                result.append(_model_from_row(row))
            except Exception:
                continue
        return result


def save_all(project: str, kps: Iterable[KnowledgePoint]) -> None:
    """原子替换一个项目的 KP 集合；重复 ID 按最后一项保留。"""
    with session_scope() as session:
        replace_all(session, project, kps)


def replace_all(session, project: str, kps: Iterable[KnowledgePoint]) -> None:
    unique = {kp.kp_id: kp for kp in kps}
    _ensure_project(session, project)
    session.execute(delete(KnowledgePointRow).where(KnowledgePointRow.project == project))
    session.add_all(_row_from_model(project, kp) for kp in unique.values())


@dataclass
class MergeStats:
    added: int = 0
    replaced: int = 0
    preserved_edited: int = 0
    orphaned: int = 0
    kept_other: int = 0


def merge_kps(
    existing: list[KnowledgePoint],
    newly_extracted: list[KnowledgePoint],
    affected_chunk_ids: set[str],
    live_sources: set[str] | None = None,
    affected_sources: set[str] | None = None,
) -> tuple[list[KnowledgePoint], MergeStats]:
    stats = MergeStats()
    merged: list[KnowledgePoint] = []
    affected_sources = affected_sources or set()
    edited_ids = {kp.kp_id for kp in existing if kp.edited_by_user}
    for kp in existing:
        changed = kp.source.file in affected_sources
        same_chunk = kp.source.chunk_id in affected_chunk_ids
        if (changed or same_chunk) and not kp.edited_by_user:
            stats.replaced += 1
            continue
        removed = (live_sources is not None and kp.source.file not in live_sources
                   and not kp.source.chunk_id.startswith("legacy_inferred:"))
        if (removed or (changed and not same_chunk)) and not kp.orphan:
            stats.orphaned += 1
            kp = kp.model_copy(update={"orphan": True})
        if kp.edited_by_user and (changed or same_chunk):
            stats.preserved_edited += 1
        else:
            stats.kept_other += 1
        merged.append(kp)
    accepted = [kp for kp in newly_extracted if kp.kp_id not in edited_ids]
    merged.extend(accepted)
    stats.added = len(accepted)
    return merged, stats


def find_by_id(project: str, kp_id: str) -> KnowledgePoint | None:
    with session_scope() as session:
        row = session.get(KnowledgePointRow, {"project": project, "kp_id": kp_id})
        return _model_from_row(row) if row is not None else None


def upsert_one(project: str, kp: KnowledgePoint) -> KnowledgePoint:
    with session_scope() as session:
        _ensure_project(session, project)
        row = session.get(KnowledgePointRow, {"project": project, "kp_id": kp.kp_id})
        if row is not None:
            session.delete(row)
            session.flush()
        session.add(_row_from_model(project, kp))
    return kp


def delete_one(project: str, kp_id: str) -> bool:
    with session_scope() as session:
        row = session.get(KnowledgePointRow, {"project": project, "kp_id": kp_id})
        if row is None:
            return False
        session.delete(row)
    return True


def clear_all(project: str) -> None:
    with session_scope() as session:
        session.execute(delete(KnowledgePointRow).where(KnowledgePointRow.project == project))
        session.execute(
            delete(Sequence).where(
                Sequence.project == project,
                Sequence.name.like(f"{_SEQUENCE_PREFIX}%"),
            )
        )
    cache_directory = project_manager.mem_dir(project) / CACHE_DIR
    if cache_directory.exists():
        for path in cache_directory.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
