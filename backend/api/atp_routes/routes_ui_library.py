"""M5-1 页面探索 + 元素库 API — /api/atp/ui-library

设计依据：docs/M5_UI自动化方案调研_2026-09-21.md

端点：
  POST /ui-library/explore          触发页面探索，采集元素入库（项目级）
  GET  /ui-library/pages            页面列表
  GET  /ui-library/elements         元素列表（按 project/page/关键词过滤）
  POST /ui-library/elements         手工新增元素
  PUT  /ui-library/elements/{id}    编辑元素（选择器/名称/状态）
  DELETE /ui-library/elements/{id}  停用元素（软删除，保留被引用关系）

安全边界：元素库只存「可被 page.locator() 消费」的候选；不存任何凭证。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()


def _page_to_dict(row) -> dict:
    try:
        meta = json.loads(getattr(row, "meta_json", "") or "{}")
    except Exception:
        meta = {}
    return {
        "id": row.id,
        "project_id": row.project_id,
        "name": getattr(row, "name", "") or "",
        "url": getattr(row, "url", "") or "",
        "title": getattr(row, "title", "") or "",
        "element_count": int(getattr(row, "element_count", 0) or 0),
        "screenshot_path": getattr(row, "screenshot_path", "") or "",
        "meta": meta if isinstance(meta, dict) else {},
        "created_at": getattr(row, "created_at", "") or "",
        "updated_at": getattr(row, "updated_at", "") or "",
    }


def _element_to_dict(row) -> dict:
    try:
        candidates = json.loads(getattr(row, "candidates_json", "") or "[]")
    except Exception:
        candidates = []
    return {
        "id": row.id,
        "project_id": row.project_id,
        "page_id": getattr(row, "page_id", "") or "",
        "page_url": getattr(row, "page_url", "") or "",
        "name": getattr(row, "name", "") or "",
        "stable_key": getattr(row, "stable_key", "") or "",
        "role": getattr(row, "role", "") or "",
        "tag_name": getattr(row, "tag_name", "") or "",
        "label": getattr(row, "label", "") or "",
        "primary_selector": getattr(row, "primary_selector", "") or "",
        "candidates": candidates if isinstance(candidates, list) else [],
        "source": getattr(row, "source", "EXPLORED") or "EXPLORED",
        "status": getattr(row, "status", "ACTIVE") or "ACTIVE",
        "created_at": getattr(row, "created_at", "") or "",
        "updated_at": getattr(row, "updated_at", "") or "",
    }


def _normalize_candidates(raw) -> list[dict]:
    """校验并归一化候选选择器；非法结构直接 400。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise HTTPException(400, "candidates 必须是数组")
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict) or not str(item.get("selector") or "").strip():
            raise HTTPException(400, "candidates 每项必须含 selector")
        out.append({
            "selector": str(item["selector"]).strip(),
            "strategy": str(item.get("strategy") or "css"),
            "stability": str(item.get("stability") or "medium"),
        })
    return out


@router.post("/ui-library/explore")
async def explore_and_collect(req: Request):
    """探索项目被测系统并把元素写入元素库。

    请求体：``{"project_id": str, "base_url": str(可选，默认读项目环境配置)}``。
    探索失败不抛错——返回 ``error`` 字段供前端提示，已采集到的页面照常入库。
    """
    try:
        body = await req.json()
    except Exception:
        body = {}
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")

    from backend.aitestpilot.element_library import explore_pages, elements_from_snapshot, page_label
    from backend.aitestpilot.project_env import load_project_config

    async for db in get_db():
        config = await load_project_config(db, project_id)
        base_url = str(body.get("base_url") or config.get("base_url") or "").strip()
        if not base_url:
            raise HTTPException(400, "缺少 base_url：请先在测试环境配置里填写项目地址，或在请求体中传入。")

        viewport = config.get("viewport") or {}
        snapshot = await explore_pages(
            base_url,
            credentials=config.get("credentials") or {},
            browser=str(config.get("browser") or "chromium"),
            headless=bool(config.get("headless", True)),
            viewport=(int(viewport.get("width") or 1440), int(viewport.get("height") or 900)),
            timeout_s=float(config.get("timeout_seconds") or 30) * 4 or 120.0,
        )

        page_repo = Repository("ui_pages", db)
        element_repo = Repository("ui_elements", db)
        created_pages: list[str] = []
        total_elements = 0
        now = _now()

        for page_data in snapshot.get("pages", []):
            items = elements_from_snapshot(page_data)
            url = str(page_data.get("url") or base_url)
            page_id = _uid()
            await page_repo.create({
                "id": page_id,
                "project_id": project_id,
                "name": page_label(page_data, base_url),
                "url": url[:1024],
                "title": str(page_data.get("title") or "")[:512],
                "meta_json": json.dumps({
                    "login_attempted": snapshot.get("login_attempted", False),
                    "login_succeeded": snapshot.get("login_succeeded", False),
                    "source": "EXPLORED",
                }, ensure_ascii=False),
                "element_count": len(items),
                "created_at": now,
                "updated_at": now,
            })
            created_pages.append(page_id)
            for item in items:
                await element_repo.create({
                    "id": _uid(),
                    "project_id": project_id,
                    "page_id": page_id,
                    "page_url": url[:1024],
                    "name": item["name"][:256],
                    "stable_key": item["stable_key"][:256],
                    "role": item["role"][:64],
                    "tag_name": item["tag_name"][:32],
                    "label": item["label"][:256],
                    "primary_selector": item["primary_selector"][:512],
                    "candidates_json": json.dumps(item["candidates"], ensure_ascii=False),
                    "source": "EXPLORED",
                    "status": "ACTIVE",
                    "created_at": now,
                    "updated_at": now,
                })
                total_elements += 1

        return {
            "project_id": project_id,
            "base_url": base_url,
            "pages_created": len(created_pages),
            "elements_created": total_elements,
            "login_attempted": snapshot.get("login_attempted", False),
            "login_succeeded": snapshot.get("login_succeeded", False),
            "error": snapshot.get("error", ""),
        }


@router.get("/ui-library/pages")
async def list_ui_pages(project_id: str = Query(""), req: Request = None):
    async for db in get_db():
        repo = Repository("ui_pages", db)
        rows = await repo.list()
        if project_id:
            rows = [r for r in rows if r.project_id == project_id]
        rows.sort(key=lambda r: getattr(r, "created_at", "") or "", reverse=True)
        return {"items": [_page_to_dict(r) for r in rows], "total": len(rows)}


@router.get("/ui-library/elements")
async def list_ui_elements(
    project_id: str = Query(""),
    page_id: str = Query(""),
    keyword: str = Query(""),
    status: str = Query(""),
    limit: int = Query(500, ge=1, le=2000),
    req: Request = None,
):
    async for db in get_db():
        repo = Repository("ui_elements", db)
        rows = await repo.list()
        if project_id:
            rows = [r for r in rows if r.project_id == project_id]
        if page_id:
            rows = [r for r in rows if getattr(r, "page_id", "") == page_id]
        if status:
            rows = [r for r in rows if (getattr(r, "status", "") or "").upper() == status.upper()]
        if keyword:
            low = keyword.lower()
            rows = [
                r for r in rows
                if low in (getattr(r, "name", "") or "").lower()
                or low in (getattr(r, "stable_key", "") or "").lower()
                or low in (getattr(r, "primary_selector", "") or "").lower()
            ]
        rows.sort(key=lambda r: (getattr(r, "page_url", "") or "", getattr(r, "created_at", "") or ""))
        return {"items": [_element_to_dict(r) for r in rows[:limit]], "total": len(rows)}


@router.post("/ui-library/elements")
async def create_ui_element(req: Request):
    try:
        body = await req.json()
    except Exception:
        body = {}
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")
    candidates = _normalize_candidates(body.get("candidates"))
    primary = str(body.get("primary_selector") or "").strip()
    if not primary and candidates:
        primary = candidates[0]["selector"]
    if not primary:
        raise HTTPException(400, "primary_selector 不能为空（或至少提供一个候选选择器）")

    async for db in get_db():
        repo = Repository("ui_elements", db)
        obj = await repo.create({
            "id": _uid(),
            "project_id": project_id,
            "page_id": str(body.get("page_id") or ""),
            "page_url": str(body.get("page_url") or "")[:1024],
            "name": str(body.get("name") or primary)[:256],
            "stable_key": str(body.get("stable_key") or "")[:256],
            "role": str(body.get("role") or "")[:64],
            "tag_name": str(body.get("tag_name") or "")[:32],
            "label": str(body.get("label") or "")[:256],
            "primary_selector": primary[:512],
            "candidates_json": json.dumps(candidates, ensure_ascii=False),
            "source": str(body.get("source") or "MANUAL").upper(),
            "status": "ACTIVE",
            "created_at": _now(),
            "updated_at": _now(),
        })
        return _element_to_dict(obj)


@router.put("/ui-library/elements/{element_id}")
async def update_ui_element(element_id: str, req: Request):
    try:
        body = await req.json()
    except Exception:
        body = {}

    async for db in get_db():
        repo = Repository("ui_elements", db)
        row = await repo.get(element_id)
        if not row:
            raise HTTPException(404, "Element not found")

        payload: dict = {"updated_at": _now()}
        if "name" in body:
            payload["name"] = str(body["name"])[:256]
        if "stable_key" in body:
            payload["stable_key"] = str(body["stable_key"])[:256]
        if "role" in body:
            payload["role"] = str(body["role"])[:64]
        if "label" in body:
            payload["label"] = str(body["label"])[:256]
        if "status" in body:
            payload["status"] = str(body["status"]).upper()
        if "primary_selector" in body:
            payload["primary_selector"] = str(body["primary_selector"])[:512]
        if "candidates" in body:
            payload["candidates_json"] = json.dumps(
                _normalize_candidates(body["candidates"]), ensure_ascii=False
            )

        updated = await repo.update(element_id, payload)
        return _element_to_dict(updated or row)


@router.delete("/ui-library/elements/{element_id}")
async def retire_ui_element(element_id: str, req: Request = None):
    """软删除：置为 RETIRED（保留历史引用，不做物理删除）。"""
    async for db in get_db():
        repo = Repository("ui_elements", db)
        row = await repo.get(element_id)
        if not row:
            raise HTTPException(404, "Element not found")
        await repo.update(element_id, {"status": "RETIRED", "updated_at": _now()})
        return {"id": element_id, "status": "RETIRED"}