"""M4-1：Bug 生命周期、详情和处理记录 API。"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from backend.aitestpilot.db_executor import get_runner
from backend.db import Repository, get_db
from ._helpers import _now, _uid


router = APIRouter()

BUG_STATUSES = ("OPEN", "FIXED", "VERIFIED", "CLOSED", "REOPENED")
_TRANSITIONS = {
    "OPEN": {"FIXED", "REOPENED"},
    "FIXED": {"VERIFIED", "REOPENED"},
    "VERIFIED": {"CLOSED", "REOPENED"},
    "CLOSED": {"REOPENED"},
    "REOPENED": {"FIXED"},
}


async def _notify_lifecycle(bug: Any, event_type: str) -> None:
    """Webhook 是观测能力，失败绝不影响 Bug 操作。"""
    try:
        from backend.services import feature_store
        flags = feature_store.load_features().model_dump()
        if not (flags.get("enable_aitestpilot") and flags.get("enable_atp_api_platform")):
            return
        from backend.aitestpilot.webhook_notifier import get_notifier
        await get_notifier().notify_bug_lifecycle(bug.project_id, bug, event_type)
    except Exception:  # noqa: BLE001
        pass


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        parsed = json.loads(value or "")
        return parsed if isinstance(parsed, type(fallback)) else fallback
    except Exception:  # noqa: BLE001 - 历史坏 JSON 不阻断详情
        return fallback


def _bug_to_dict(row: Any, *, comments: list[Any] | None = None) -> dict[str, Any]:
    evidence = getattr(row, "evidence", None)
    if not isinstance(evidence, dict) or not evidence:
        evidence = _loads(getattr(row, "evidence_json", "{}"), {})
    related = getattr(row, "related_case_ids", None)
    if not isinstance(related, list) or not related:
        related = _loads(getattr(row, "related_case_ids_json", "[]"), [])
    result = {
        "id": row.id,
        "project_id": row.project_id,
        "title": row.title,
        "description": row.description,
        "severity": row.severity,
        "bug_type": row.bug_type,
        "status": row.status,
        "assignee": getattr(row, "assignee", "") or "",
        "resolved_at": getattr(row, "resolved_at", "") or "",
        "verified_run_id": getattr(row, "verified_run_id", "") or "",
        "related_case_ids": related,
        "evidence": evidence,
        "cluster_id": getattr(row, "cluster_id", None),
        "ai_confidence": (getattr(row, "ai_confidence", 75) or 0) / 100,
        "created_at": row.created_at,
        "updated_at": getattr(row, "updated_at", "") or row.created_at,
    }
    if comments is not None:
        result["comments"] = [{
            "id": item.id,
            "bug_id": item.bug_id,
            "author": item.author,
            "content": item.content,
            "action": item.action,
            "created_at": item.created_at,
        } for item in comments]
    return result


def _validate_transition(current: str, target: str) -> None:
    if target not in BUG_STATUSES:
        raise HTTPException(400, f"不支持的 Bug 状态：{target}")
    if target == current:
        return
    if target == "REOPENED":
        return
    if target not in _TRANSITIONS.get(current, set()):
        raise HTTPException(400, f"非法状态流转：{current} → {target}")


@router.get("/bugs")
async def list_bugs(project_id: str = Query(...), req: Request = None):
    async for db in get_db():
        rows = await Repository("bugs", db).list(project_id=project_id)
        return [_bug_to_dict(row) for row in sorted(rows, key=lambda item: item.created_at or "", reverse=True)]


@router.get("/bugs/{bug_id}")
async def get_bug(bug_id: str):
    async for db in get_db():
        bug = await Repository("bugs", db).get(bug_id)
        if not bug:
            raise HTTPException(404, "Bug 不存在")
        comments = await Repository("bug_comments", db).list(project_id=bug.project_id, bug_id=bug_id)
        comments = sorted(comments, key=lambda item: item.created_at or "")
        return _bug_to_dict(bug, comments=comments)


@router.patch("/bugs/{bug_id}")
async def update_bug(bug_id: str, req: Request):
    """更新状态、处理人并可附带备注；每次状态变更写入时间线。"""
    try:
        body = await req.json()
    except Exception:
        body = {}
    async for db in get_db():
        bug_repo = Repository("bugs", db)
        bug = await bug_repo.get(bug_id)
        if not bug:
            raise HTTPException(404, "Bug 不存在")
        current = str(getattr(bug, "status", "OPEN") or "OPEN")
        target = str(body.get("status") or current).upper()
        _validate_transition(current, target)
        now = _now()
        updates: dict[str, Any] = {"updated_at": now}
        if "assignee" in body:
            updates["assignee"] = str(body.get("assignee") or "")[:128]
        if target != current:
            updates["status"] = target
            if target == "FIXED":
                updates["resolved_at"] = now
            elif target == "REOPENED":
                updates["resolved_at"] = ""
                updates["verified_run_id"] = ""
        updated = await bug_repo.update(bug_id, updates)

        note = str(body.get("note") or "").strip()
        if target != current or note:
            action = "STATUS" if target != current else "COMMENT"
            content = note or f"状态变更：{current} → {target}"
            await Repository("bug_comments", db).create({
                "id": _uid(),
                "bug_id": bug_id,
                "project_id": bug.project_id,
                "author": str(body.get("author") or updates.get("assignee") or "系统")[:128],
                "content": content[:4000],
                "action": action,
                "created_at": now,
            })
        await _notify_lifecycle(updated, "bug.updated")
        if target == "VERIFIED" and target != current:
            await _notify_lifecycle(updated, "bug.verified")
        elif target == "CLOSED" and target != current:
            await _notify_lifecycle(updated, "bug.closed")
        elif target == "REOPENED" and target != current:
            await _notify_lifecycle(updated, "bug.reopened")
        return _bug_to_dict(updated)


@router.post("/bugs/{bug_id}/comments")
async def add_bug_comment(bug_id: str, req: Request):
    try:
        body = await req.json()
    except Exception:
        body = {}
    content = str(body.get("content") or "").strip()
    if not content:
        raise HTTPException(400, "处理记录不能为空")
    async for db in get_db():
        bug = await Repository("bugs", db).get(bug_id)
        if not bug:
            raise HTTPException(404, "Bug 不存在")
        comment = await Repository("bug_comments", db).create({
            "id": _uid(),
            "bug_id": bug_id,
            "project_id": bug.project_id,
            "author": str(body.get("author") or getattr(bug, "assignee", "") or "系统")[:128],
            "content": content[:4000],
            "action": "COMMENT",
            "created_at": _now(),
        })
        updated = await Repository("bugs", db).update(bug_id, {"updated_at": _now()})
        if updated:
            await _notify_lifecycle(updated, "bug.updated")
        return {
            "id": comment.id,
            "bug_id": comment.bug_id,
            "author": comment.author,
            "content": comment.content,
            "action": comment.action,
            "created_at": comment.created_at,
        }


@router.post("/bugs/{bug_id}/verify")
async def verify_bug(bug_id: str):
    """M4-2：按 Bug 关联用例创建复验 run，执行器收尾时自动关闭或重开 Bug。"""
    async for db in get_db():
        bug_repo = Repository("bugs", db)
        bug = await bug_repo.get(bug_id)
        if not bug:
            raise HTTPException(404, "Bug 不存在")
        related = getattr(bug, "related_case_ids", None)
        if not isinstance(related, list) or not related:
            related = _loads(getattr(bug, "related_case_ids_json", "[]"), [])
        case_ids = [str(item) for item in related if str(item)]
        if not case_ids:
            raise HTTPException(400, "Bug 没有关联用例，无法发起复验")
        cases = await Repository("test_cases", db).list(project_id=bug.project_id)
        available = {item.id for item in cases}
        missing = [item for item in case_ids if item not in available]
        if missing:
            raise HTTPException(400, f"关联用例不存在：{', '.join(missing)}")
        evidence = getattr(bug, "evidence", None)
        if not isinstance(evidence, dict) or not evidence:
            evidence = _loads(getattr(bug, "evidence_json", "{}"), {})
        parent_run_id = str(evidence.get("run_id") or "")
        run = await Repository("test_runs", db).create({
            "id": _uid(),
            "project_id": bug.project_id,
            "name": f"复验：{bug.title}"[:256],
            "trigger_type": "BUG_VERIFY",
            "triggered_by": "bug_verify",
            "case_ids_json": json.dumps(case_ids),
            "env_json": "{}",
            "status": "QUEUED",
            "summary_json": "{}",
            "progress_json": json.dumps({"current": 0, "total": len(case_ids), "percent": 0, "message": "Bug 复验排队中"}),
            "parent_run_id": parent_run_id or None,
            "max_retries": 0,
            "created_at": _now(),
        })
        await Repository("bug_comments", db).create({
            "id": _uid(),
            "bug_id": bug.id,
            "project_id": bug.project_id,
            "author": "系统",
            "content": f"已发起复验运行：{run.id}",
            "action": "VERIFY_STARTED",
            "created_at": _now(),
        })
        await bug_repo.update(bug.id, {"updated_at": _now()})
        get_runner().enqueue(run.id)
        return {"bug_id": bug.id, "run_id": run.id, "case_ids": case_ids, "status": "QUEUED"}
