"""用例集 API — /api/atp/suites

用例集是有序的用例集合，是批量执行的主单位：执行记录通过 ``test_runs.suite_id``
归属到用例集，报告可按集维度统计。「临时选用例执行」不归属任何集。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()


def _suite_to_dict(row) -> dict:
    try:
        case_ids = json.loads(getattr(row, "case_ids_json", "") or "[]")
    except Exception:
        case_ids = []
    try:
        tags = json.loads(getattr(row, "tags_json", "") or "[]")
    except Exception:
        tags = []
    return {
        "id": row.id,
        "project_id": row.project_id,
        "name": getattr(row, "name", "") or "",
        "description": getattr(row, "description", "") or "",
        "tags": tags if isinstance(tags, list) else [],
        # 有序：列表顺序即执行顺序
        "case_ids": case_ids if isinstance(case_ids, list) else [],
        "case_count": len(case_ids) if isinstance(case_ids, list) else 0,
        "created_at": getattr(row, "created_at", "") or "",
        "updated_at": getattr(row, "updated_at", "") or "",
    }


def _normalize_case_ids(raw) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise HTTPException(400, "case_ids 必须是数组")
    out: list[str] = []
    for item in raw:
        value = str(item or "").strip()
        if value and value not in out:  # 去重且保序
            out.append(value)
    return out


async def _validate_cases_belong(db, project_id: str, case_ids: list[str]) -> None:
    """校验用例存在且属于该项目，避免跨项目串集。"""
    if not case_ids:
        return
    repo = Repository("test_cases", db)
    for case_id in case_ids:
        case = await repo.get(case_id)
        if not case:
            raise HTTPException(400, f"用例不存在：{case_id}")
        if getattr(case, "project_id", "") != project_id:
            raise HTTPException(400, f"用例不属于当前项目：{case_id}")


@router.get("/suites")
async def list_suites(project_id: str = Query("")):
    async for db in get_db():
        rows = await Repository("test_suites", db).list()
        if project_id:
            rows = [r for r in rows if r.project_id == project_id]
        rows.sort(key=lambda r: getattr(r, "created_at", "") or "", reverse=True)
        return {"items": [_suite_to_dict(r) for r in rows], "total": len(rows)}


@router.post("/suites")
async def create_suite(req: Request):
    body = await req.json()
    project_id = str(body.get("project_id") or "").strip()
    name = str(body.get("name") or "").strip()
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")
    if not name:
        raise HTTPException(400, "用例集名称不能为空")
    case_ids = _normalize_case_ids(body.get("case_ids"))
    tags = body.get("tags") if isinstance(body.get("tags"), list) else []

    async for db in get_db():
        await _validate_cases_belong(db, project_id, case_ids)
        row = await Repository("test_suites", db).create({
            "id": _uid(), "project_id": project_id, "name": name[:256],
            "description": str(body.get("description") or ""),
            "tags_json": json.dumps(tags, ensure_ascii=False),
            "case_ids_json": json.dumps(case_ids, ensure_ascii=False),
            "created_at": _now(), "updated_at": _now(),
        })
        return _suite_to_dict(row)


@router.get("/suites/{suite_id}")
async def get_suite(suite_id: str):
    async for db in get_db():
        row = await Repository("test_suites", db).get(suite_id)
        if not row:
            raise HTTPException(404, "Suite not found")
        return _suite_to_dict(row)


@router.put("/suites/{suite_id}")
async def update_suite(suite_id: str, req: Request):
    body = await req.json()
    async for db in get_db():
        repo = Repository("test_suites", db)
        row = await repo.get(suite_id)
        if not row:
            raise HTTPException(404, "Suite not found")
        payload: dict = {"updated_at": _now()}
        if "name" in body and body["name"] is not None:
            name = str(body["name"]).strip()
            if not name:
                raise HTTPException(400, "用例集名称不能为空")
            payload["name"] = name[:256]
        if "description" in body and body["description"] is not None:
            payload["description"] = str(body["description"])
        if "tags" in body and body["tags"] is not None:
            if not isinstance(body["tags"], list):
                raise HTTPException(400, "tags 必须是数组")
            payload["tags_json"] = json.dumps(body["tags"], ensure_ascii=False)
        if "case_ids" in body and body["case_ids"] is not None:
            case_ids = _normalize_case_ids(body["case_ids"])
            await _validate_cases_belong(db, row.project_id, case_ids)
            payload["case_ids_json"] = json.dumps(case_ids, ensure_ascii=False)
        updated = await repo.update(suite_id, payload)
        return _suite_to_dict(updated or row)


@router.delete("/suites/{suite_id}")
async def delete_suite(suite_id: str):
    """删除用例集：只删集合本身，不动用例与历史执行记录。"""
    async for db in get_db():
        ok = await Repository("test_suites", db).delete(suite_id)
        if not ok:
            raise HTTPException(404, "Suite not found")
        return {"deleted": True, "suite_id": suite_id}
