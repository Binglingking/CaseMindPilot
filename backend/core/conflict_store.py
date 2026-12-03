"""冲突记录持久化（SQLite）。

历史 JSON 文件只用于一次性迁移；运行时所有读写通过 ``conflicts`` 和
``sequences`` 表完成。
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.core.project import project_manager
from backend.db.models import Conflict, Project, Sequence
from backend.db.session import session_scope
from backend.schemas.conflict import ConflictPair


CONFLICTS_FILE = "conflicts.json"
SEQ_FILE = "conflicts.seq.json"
_SEQUENCE_NAME = "conflict"


def _path(project: str) -> Path:
    return project_manager.mem_dir(project) / CONFLICTS_FILE


def _seq_path(project: str) -> Path:
    return project_manager.mem_dir(project) / SEQ_FILE


def _project_slug(project: str) -> str:
    return "".join(
        char for char in project
        if ("a" <= char <= "z") or ("A" <= char <= "Z") or ("0" <= char <= "9") or char in "_-"
    )[:8] or "x"


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


def next_conflict_id(project: str) -> str:
    with session_scope() as session:
        _ensure_project(session, project)
        statement = sqlite_insert(Sequence).values(
            project=project,
            name=_SEQUENCE_NAME,
            next_value=2,
        ).on_conflict_do_update(
            index_elements=["project", "name"],
            set_={"next_value": Sequence.next_value + 1},
        ).returning(Sequence.next_value)
        while True:
            next_value = session.execute(statement).scalar_one()
            conflict_id = f"cf_{_project_slug(project)}_{next_value - 1:04d}"
            if session.get(Conflict, (project, conflict_id)) is None:
                return conflict_id


def _row_from_model(project: str, conflict: ConflictPair) -> Conflict:
    return Conflict(
        project=project,
        conflict_id=conflict.conflict_id,
        kp_id_a=conflict.kp_ids[0],
        kp_id_b=conflict.kp_ids[1],
        type=conflict.type,
        severity=conflict.severity,
        module=conflict.module,
        resolution=conflict.resolution,
        detected_at=conflict.detected_at,
        resolved_at=conflict.resolved_at,
        payload=conflict.model_dump(),
    )


def _model_from_row(row: Conflict) -> ConflictPair:
    return ConflictPair.model_validate(row.payload)


def load_all(project: str) -> list[ConflictPair]:
    with session_scope() as session:
        rows = session.scalars(
            select(Conflict)
            .where(Conflict.project == project)
            .order_by(Conflict.conflict_id)
        ).all()
        result: list[ConflictPair] = []
        for row in rows:
            try:
                result.append(_model_from_row(row))
            except Exception:
                continue
        return result


def save_all(project: str, conflicts: Iterable[ConflictPair]) -> None:
    unique = {conflict.conflict_id: conflict for conflict in conflicts}
    with session_scope() as session:
        _ensure_project(session, project)
        session.execute(delete(Conflict).where(Conflict.project == project))
        session.add_all(_row_from_model(project, conflict) for conflict in unique.values())


def find_by_id(project: str, conflict_id: str) -> ConflictPair | None:
    with session_scope() as session:
        row = session.get(Conflict, {"project": project, "conflict_id": conflict_id})
        return _model_from_row(row) if row is not None else None


def upsert_one(project: str, conflict: ConflictPair) -> ConflictPair:
    with session_scope() as session:
        _ensure_project(session, project)
        row = session.get(Conflict, {"project": project, "conflict_id": conflict.conflict_id})
        if row is not None:
            session.delete(row)
            session.flush()
        session.add(_row_from_model(project, conflict))
    return conflict


def delete_one(project: str, conflict_id: str) -> bool:
    with session_scope() as session:
        row = session.get(Conflict, {"project": project, "conflict_id": conflict_id})
        if row is None:
            return False
        session.delete(row)
    return True


def clear_all(project: str) -> None:
    """清空项目冲突，序号仍保持单调递增。"""
    with session_scope() as session:
        session.execute(delete(Conflict).where(Conflict.project == project))


def pair_key(kp_id_a: str, kp_id_b: str) -> tuple[str, str]:
    return (kp_id_a, kp_id_b) if kp_id_a <= kp_id_b else (kp_id_b, kp_id_a)


def existing_pair_keys(project: str) -> set[tuple[str, str]]:
    with session_scope() as session:
        rows = session.execute(
            select(Conflict.kp_id_a, Conflict.kp_id_b).where(Conflict.project == project)
        ).all()
    return {pair_key(kp_id_a, kp_id_b) for kp_id_a, kp_id_b in rows}
