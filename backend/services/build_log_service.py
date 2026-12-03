"""Build log persistence (SQLite) — record each build with summary + detailed log."""
from __future__ import annotations

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.core.timeutil import utc_iso_z
from backend.db.models import BuildLog, BuildLogLine, Project, Sequence
from backend.db.session import session_scope

_BUILD_SEQUENCE = "build"


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


def create_build_log(project: str, build_type: str = "incremental") -> int:
    with session_scope() as session:
        _ensure_project(session, project)
        statement = sqlite_insert(Sequence).values(
            project=project,
            name=_BUILD_SEQUENCE,
            next_value=2,
        ).on_conflict_do_update(
            index_elements=["project", "name"],
            set_={"next_value": Sequence.next_value + 1},
        ).returning(Sequence.next_value)
        next_value = session.execute(statement).scalar_one()
        bid = next_value - 1
        session.add(BuildLog(
            project=project, build_id=bid, started_at=utc_iso_z(),
            status="running", type=build_type,
        ))
    return bid


def append_log(project: str, build_id: int, line: str) -> None:
    with session_scope() as session:
        # 获取当前最大 seq
        max_seq = session.scalar(
            select(BuildLogLine.seq)
            .where(BuildLogLine.project == project, BuildLogLine.build_id == build_id)
            .order_by(BuildLogLine.seq.desc())
            .limit(1)
        )
        next_seq = (max_seq or 0) + 1
        session.add(BuildLogLine(
            project=project, build_id=build_id, seq=next_seq,
            logged_at=utc_iso_z(), line=line,
        ))


def append_log_lines(project: str, build_id: int, lines: list[str]) -> None:
    for line in lines:
        append_log(project, build_id, line)


def complete_build(project: str, build_id: int, summary: str, status: str = "completed") -> None:
    with session_scope() as session:
        session.execute(
            update(BuildLog)
            .where(BuildLog.project == project, BuildLog.build_id == build_id)
            .values(finished_at=utc_iso_z(), status=status, summary=summary)
        )


def list_builds(project: str) -> list[dict]:
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(BuildLog)
                .where(BuildLog.project == project)
                .order_by(BuildLog.build_id.desc())
            ).all()
        return [
            {
                "id": r.build_id, "started_at": r.started_at or "",
                "finished_at": r.finished_at, "status": r.status or "",
                "summary": r.summary or "", "type": r.type or "",
                "version_id": r.version_id,
            }
            for r in rows
        ]
    except Exception:
        return []


def get_build(project: str, build_id: int) -> dict | None:
    try:
        with session_scope() as session:
            log_lines = session.scalars(
                select(BuildLogLine.line)
                .where(BuildLogLine.project == project, BuildLogLine.build_id == build_id)
                .order_by(BuildLogLine.seq)
            ).all()
        return {"log": list(log_lines)}
    except Exception:
        return {"log": []}


def set_build_version(project: str, build_id: int, version_id: str) -> None:
    try:
        with session_scope() as session:
            session.execute(
                update(BuildLog)
                .where(BuildLog.project == project, BuildLog.build_id == build_id)
                .values(version_id=version_id)
            )
    except Exception:
        pass


def get_build_entry(project: str, build_id: int) -> dict | None:
    try:
        with session_scope() as session:
            row = session.get(BuildLog, {"project": project, "build_id": build_id})
        if row is None:
            return None
        return {
            "id": row.build_id, "started_at": row.started_at or "",
            "finished_at": row.finished_at, "status": row.status or "",
            "summary": row.summary or "", "type": row.type or "",
            "version_id": row.version_id,
        }
    except Exception:
        return None