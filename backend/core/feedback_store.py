"""用户反馈持久化（SQLite）。"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.core.project import project_manager
from backend.db.models import Feedback, Project, Sequence
from backend.db.session import session_scope
from backend.schemas.feedback import FeedbackRecord


FEEDBACK_FILE = "feedback.json"
SEQ_FILE = "feedback.seq.json"
_SEQUENCE_NAME = "feedback"


def _path(project: str) -> Path:
    return project_manager.mem_dir(project) / FEEDBACK_FILE


def _seq_path(project: str) -> Path:
    return project_manager.mem_dir(project) / SEQ_FILE


def _project_slug(project: str) -> str:
    slug = "".join(
        char for char in project
        if ("a" <= char <= "z") or ("A" <= char <= "Z") or ("0" <= char <= "9") or char in "_-"
    )[:8]
    return slug or "x"


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


def next_feedback_id(project: str) -> str:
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
        next_value = session.execute(statement).scalar_one()
    return f"fb_{_project_slug(project)}_{next_value - 1:06d}"


def _row_from_model(project: str, record: FeedbackRecord) -> Feedback:
    return Feedback(
        project=project,
        feedback_id=record.feedback_id,
        target_type=record.target_type,
        target_id=record.target_id,
        kind=record.kind,
        module=record.module,
        pipeline_id=record.pipeline_id,
        created_at=record.created_at,
        payload=record.model_dump(),
    )


def _model_from_row(row: Feedback) -> FeedbackRecord:
    return FeedbackRecord.model_validate(row.payload)


def load_all(project: str) -> list[FeedbackRecord]:
    with session_scope() as session:
        rows = session.scalars(
            select(Feedback)
            .where(Feedback.project == project)
            .order_by(Feedback.feedback_id)
        ).all()
        result: list[FeedbackRecord] = []
        for row in rows:
            try:
                result.append(_model_from_row(row))
            except Exception:
                continue
        return result


def save_all(project: str, records: Iterable[FeedbackRecord]) -> None:
    unique = {record.feedback_id: record for record in records}
    with session_scope() as session:
        _ensure_project(session, project)
        session.execute(delete(Feedback).where(Feedback.project == project))
        session.add_all(_row_from_model(project, record) for record in unique.values())


def find_by_id(project: str, feedback_id: str) -> FeedbackRecord | None:
    with session_scope() as session:
        row = session.get(Feedback, {"project": project, "feedback_id": feedback_id})
        return _model_from_row(row) if row is not None else None


def append_one(project: str, record: FeedbackRecord) -> FeedbackRecord:
    with session_scope() as session:
        _ensure_project(session, project)
        row = session.get(Feedback, {"project": project, "feedback_id": record.feedback_id})
        if row is not None:
            session.delete(row)
            session.flush()
        session.add(_row_from_model(project, record))
    return record


def delete_one(project: str, feedback_id: str) -> bool:
    with session_scope() as session:
        row = session.get(Feedback, {"project": project, "feedback_id": feedback_id})
        if row is None:
            return False
        session.delete(row)
    return True


def clear_all(project: str) -> None:
    with session_scope() as session:
        session.execute(delete(Feedback).where(Feedback.project == project))


def find_by_target(project: str, target_id: str) -> list[FeedbackRecord]:
    with session_scope() as session:
        rows = session.scalars(
            select(Feedback)
            .where(Feedback.project == project, Feedback.target_id == target_id)
            .order_by(Feedback.created_at, Feedback.feedback_id)
        ).all()
        return [_model_from_row(row) for row in rows]


def find_latest_per_target(project: str) -> dict[str, FeedbackRecord]:
    latest: dict[str, FeedbackRecord] = {}
    for record in load_all(project):
        current = latest.get(record.target_id)
        if current is None or record.created_at > current.created_at:
            latest[record.target_id] = record
    return latest
