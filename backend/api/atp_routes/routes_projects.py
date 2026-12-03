"""项目管理 API — /api/atp/projects"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from backend.db import get_db, Repository
from backend.db.models_atp import ATPProject as Project
from backend.aitestpilot.db_executor import get_runner
from backend.aitestpilot.project_env import row_to_config
from ._helpers import _uid, _now, _load_features

router = APIRouter()

# M2-1 项目环境配置：每个 CaseMind 项目一份（关联键 = 项目名字符串）
_BROWSERS = ("chromium", "firefox", "webkit")


def _env_defaults() -> dict:
    return {
        "base_url": "",
        "browser": "chromium",
        "headless": True,
        "viewport": {"width": 1440, "height": 900},
        "timeout_seconds": 30,
        "max_retries": 1,
        "credentials": {},
        "login_case_id": "",
    }


def _parse_credentials(raw) -> dict:
    """凭证接受 dict 或 JSON 字符串；M2-3（已过会）按明文存储。"""
    if raw in (None, ""):
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, f"凭证必须是合法的 JSON 对象：{exc}")
        if not isinstance(parsed, dict):
            raise HTTPException(400, "凭证必须是 JSON 对象（键值对）")
        return parsed
    raise HTTPException(400, "凭证必须是 JSON 对象（键值对）")


def _to_int(value, label: str, minimum: int, default: int) -> int:
    if value in (None, ""):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{label} 必须是整数")
    if parsed < minimum:
        raise HTTPException(400, f"{label} 不能小于 {minimum}")
    return parsed


class ProjectCreateBody:
    """Pydantic 兼容的请求体"""
    def __init__(self, name: str = "", description: str = ""):
        self.name = name
        self.description = description


@router.get("/projects")
async def list_projects(req: Request):
    async for db in get_db():
        repo = Repository("projects", db)
        rows = await repo.list()
        return [{"id": r.id, "name": r.name, "description": r.description, "created_at": r.created_at} for r in rows]


@router.post("/projects")
async def create_project(req: Request):
    import json as _json
    body = await req.json()
    name = body.get("name", "")
    description = body.get("description", "")
    async for db in get_db():
        repo = Repository("projects", db)
        existing = await repo.find_by(name=name)
        if existing:
            raise HTTPException(400, f"Project '{name}' already exists")
        obj = await repo.create({
            "id": _uid(), "name": name, "description": description, "created_at": _now(),
        })
        return {"id": obj.id, "name": obj.name}


@router.put("/projects/{project_id}")
async def update_project(project_id: str, req: Request):
    body = await req.json()
    async for db in get_db():
        repo = Repository("projects", db)
        obj = await repo.update(project_id, body)
        if not obj:
            raise HTTPException(404, "Project not found")
        return {"id": obj.id, "name": obj.name}


@router.get("/project-env")
async def get_project_env(project_id: str = Query("")):
    """M2-1：读取项目测试环境配置；未配置时返回默认值（configured=False）。"""
    if not project_id.strip():
        raise HTTPException(400, "project_id 不能为空")
    async for db in get_db():
        repo = Repository("projects", db)
        row = await repo.find_by(project_name=project_id.strip())
        if not row:
            return {"configured": False, "config": _env_defaults()}
        return {"configured": True, "config": row_to_config(row)}


@router.put("/project-env")
async def save_project_env(req: Request):
    """M2-1：保存项目测试环境配置（upsert，按 CaseMind 项目名）。

    凭证 credentials_json 按用户决定明文存储（🔴 2026-09-07 已过会）；
    仅执行时注入 Worker，不会写进 run.env_json。
    """
    body = await req.json()
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")
    browser = str(body.get("browser") or "chromium").strip()
    if browser not in _BROWSERS:
        raise HTTPException(400, f"browser 仅支持 {'/'.join(_BROWSERS)}")
    headless_raw = body.get("headless", True)
    headless = headless_raw if isinstance(headless_raw, bool) else str(headless_raw).lower() in ("true", "1", "yes")
    fields = {
        "base_url": str(body.get("base_url") or "").strip()[:512],
        "browser": browser,
        "headless": headless,
        "viewport_w": _to_int(body.get("viewport_w"), "视口宽度", 1, 1440),
        "viewport_h": _to_int(body.get("viewport_h"), "视口高度", 1, 900),
        "timeout_seconds": _to_int(body.get("timeout_seconds"), "超时秒数", 1, 30),
        "max_retries": _to_int(body.get("max_retries"), "失败重试次数", 0, 1),
        "credentials_json": json.dumps(_parse_credentials(body.get("credentials")), ensure_ascii=False),
        "login_case_id": str(body.get("login_case_id") or "").strip(),
        "updated_at": _now(),
    }
    async for db in get_db():
        repo = Repository("projects", db)
        row = await repo.find_by(project_name=project_id)
        if row:
            obj = await repo.update(row.id, fields)
        else:
            obj = await repo.create({
                "id": _uid(), "name": project_id, "project_name": project_id,
                "description": "", "created_at": _now(), **fields,
            })
        return {"configured": True, "config": row_to_config(obj)}