"""用例管理 API — /api/atp/cases

ATP 只承载两类可执行用例（不再与 CaseMind 功能用例有任何关联）：
  - WEB：录制的浏览器用例（execution_engine=DOM，执行步骤 = 动作步骤数组）
  - API：结构化请求用例（execution_engine=SMOKE，执行步骤 = 请求规格对象）

执行步骤（``test_cases.exec_steps_json``）是**唯一执行源**：
  - 录制 / 手工编排 / 契约导入写入步骤；
  - 录制与手编直接 READY；AI 产物（一句话草稿、契约推断请求）进 PENDING_CONFIRM。
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()

# 用例类型 → 执行引擎：类型决定用哪个解释器跑执行步骤
CASE_TYPES = {"WEB": "DOM", "API": "SMOKE"}


def _case_to_dict(r) -> dict:
    return {
        "id": r.id, "project_id": r.project_id,
        "case_id": r.case_id, "title": r.title, "category": r.category,
        "priority": r.priority, "case_type": r.case_type,
        "execution_engine": r.execution_engine,
        "preconditions": r.preconditions,
        "tags": json.loads(r.tags_json or "[]"),
        "review_status": r.review_status,
        "automation_status": r.automation_status,
        "source": r.source, "hit_count": r.hit_count,
        "depends_on": json.loads(getattr(r, "depends_on_json", "[]") or "[]"),
        "phase": getattr(r, "phase", "normal") or "normal",
        # 执行步骤是唯一执行源：是否可执行 + 步骤来源都从用例上读
        "exec_source": getattr(r, "exec_source", "") or "",
        "has_exec_steps": bool((getattr(r, "exec_steps_json", "") or "").strip()),
        "step_count": _step_count(_load_exec_steps(r)),
        "last_passed_at": getattr(r, "last_passed_at", "") or "",
        "updated_at": getattr(r, "updated_at", "") or "",
        "created_at": r.created_at,
    }


def _loads(raw: str, fallback: Any) -> Any:
    try:
        return json.loads(raw or "")
    except Exception:  # noqa: BLE001 - 坏数据按空值处理
        return fallback


async def _last_results(db, project_id: str) -> dict[str, dict]:
    """每个用例最近一次执行结果（状态 + 时间）。

    列表页要显示「最近执行时间 / 上次结果」，用一次查询聚合，避免逐条查库。
    """
    runs = await Repository("test_runs", db).list(project_id=project_id)
    run_time = {r.id: (getattr(r, "created_at", "") or "") for r in runs}
    results = await Repository("test_results", db).list()
    latest: dict[str, dict] = {}
    for r in results:
        run_id = getattr(r, "run_id", "") or ""
        if run_id not in run_time:
            continue
        created = getattr(r, "created_at", "") or ""
        case_id = getattr(r, "case_id", "") or ""
        if not case_id:
            continue
        prev = latest.get(case_id)
        if prev is None or created > prev["_created"]:
            latest[case_id] = {
                "status": getattr(r, "status", "") or "",
                "duration_ms": getattr(r, "duration_ms", 0) or 0,
                "run_id": run_id,
                "created_at": created,
                "_created": created,
            }
    return latest


# ---------- 用例列表 / 详情 / 新建 / 更新 / 删除 ----------

@router.get("/cases")
async def list_cases(
    project_id: str = Query(...),
    kind: str = Query("", description="web | api；不传返回全部"),
    keyword: str = Query(""),
    status: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    req: Request = None,
):
    """用例列表（分页信封）。按 kind 过滤出 WebUI 或 API 用例。

    ATP 只有这两种用例；功能用例属 CaseMind 侧，不在这里出现。
    """
    kind = (kind or "").strip().lower()
    if kind and kind not in ("web", "api"):
        raise HTTPException(400, "kind 仅支持 web / api")
    wanted_type = {"web": "WEB", "api": "API"}.get(kind)

    async for db in get_db():
        rows = list(await Repository("test_cases", db).list(project_id=project_id))
        if wanted_type:
            rows = [r for r in rows if (getattr(r, "case_type", "") or "").upper() == wanted_type]
        else:
            rows = [r for r in rows
                    if (getattr(r, "case_type", "") or "").upper() in ("WEB", "API")]
        if keyword:
            needle = keyword.strip().lower()
            rows = [r for r in rows if needle in (getattr(r, "title", "") or "").lower()]
        if status:
            rows = [r for r in rows if (getattr(r, "automation_status", "") or "") == status]
        rows.sort(key=lambda r: (getattr(r, "updated_at", "") or "", getattr(r, "id", "")),
                  reverse=True)
        total = len(rows)
        start = (page - 1) * page_size
        page_rows = rows[start:start + page_size]
        latest = await _last_results(db, project_id)
        items = []
        for r in page_rows:
            item = _case_to_dict(r)
            item["last_result"] = {
                k: v for k, v in (latest.get(r.id) or {}).items() if not k.startswith("_")
            }
            items.append(item)
        return {
            "items": items, "total": total, "page": page, "page_size": page_size,
        }


@router.get("/cases/{case_id}")
async def get_case(case_id: str, req: Request):
    """用例详情（含描述步骤）——展开行渲染用。"""
    async for db in get_db():
        case = await Repository("test_cases", db).get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        steps = await Repository("case_steps", db).list(case_id=case_id)
        data = _case_to_dict(case)
        data["last_result"] = {
            k: v for k, v in ((await _last_results(db, case.project_id)).get(case_id) or {}).items()
            if not k.startswith("_")
        }
        data["steps"] = [{
            "step": s.step_no, "action": s.action, "expected": s.expected,
            "data": getattr(s, "data", "") or "",
        } for s in sorted(steps, key=lambda s: s.step_no or 0)]
        return data


@router.post("/cases", status_code=201)
async def create_case(req: Request):
    """新建空用例。

    ``kind=web`` 建 WebUI 用例（录制或手工编排执行步骤）；
    ``kind=api`` 建 API 用例（填结构化请求）。新建时没有执行步骤 → 「仅人工」。
    """
    body = await req.json()
    project_id = str(body.get("project_id") or "").strip()
    title = str(body.get("title") or "").strip()
    kind = str(body.get("kind") or "web").strip().upper()
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")
    if not title:
        raise HTTPException(400, "用例名称不能为空")
    if kind not in CASE_TYPES:
        raise HTTPException(400, "kind 仅支持 web / api")

    case_type = kind
    async for db in get_db():
        repo = Repository("test_cases", db)
        existing = [c for c in await repo.list(project_id=project_id)
                    if (getattr(c, "title", "") or "") == title
                    and (getattr(c, "case_type", "") or "").upper() == case_type]
        if existing:
            raise HTTPException(
                409, f"该项目已存在同名{('WebUI' if kind == 'WEB' else 'API')}用例：{title}")
        obj = await repo.create({
            "id": _uid(), "project_id": project_id,
            "case_id": str(body.get("case_id") or ""),
            "title": title,
            "case_type": case_type,
            "execution_engine": CASE_TYPES[case_type],
            "category": str(body.get("category") or ""),
            "priority": str(body.get("priority") or "P1"),
            "preconditions": str(body.get("preconditions") or ""),
            "tags_json": json.dumps(body.get("tags") or [], ensure_ascii=False),
            "review_status": "APPROVED",
            # 新建即无执行步骤：仅人工，等录制/编排后再变可执行
            "automation_status": "MANUAL_ONLY",
            "exec_steps_json": "", "exec_source": "",
            "source": str(body.get("source") or "MANUAL"),
            "created_at": _now(), "updated_at": _now(),
        })
        return _case_to_dict(obj)


@router.put("/cases/{case_id}")
async def update_case(case_id: str, req: Request):
    body = await req.json()
    async for db in get_db():
        repo = Repository("test_cases", db)
        case = await repo.get(case_id)
        if not case:
            raise HTTPException(404, "Not found")
        update_data: dict[str, Any] = {}
        for k in ("title", "priority", "preconditions", "phase"):
            if k in body and body[k] is not None:
                if k == "phase" and body[k] not in ("setup", "normal", "teardown"):
                    raise HTTPException(400, "phase 仅支持 setup / normal / teardown")
                if k == "title" and not str(body[k]).strip():
                    raise HTTPException(400, "用例名称不能为空")
                update_data[k] = body[k]
        if "tags" in body and body["tags"] is not None:
            if not isinstance(body["tags"], list):
                raise HTTPException(400, "tags 必须是数组")
            update_data["tags_json"] = json.dumps(body["tags"], ensure_ascii=False)
        update_data["updated_at"] = _now()
        obj = await repo.update(case_id, update_data)
        return _case_to_dict(obj)


@router.delete("/cases/{case_id}")
async def delete_case(case_id: str):
    """删除用例：连同描述步骤与执行步骤一起删；场景成员由场景侧自行清理。"""
    async for db in get_db():
        repo = Repository("test_cases", db)
        if not await repo.get(case_id):
            raise HTTPException(404, "Not found")
        await Repository("case_steps", db).delete_where(case_id=case_id)
        await repo.delete(case_id)
        # 从所有场景成员里剔除，避免场景指向已删用例
        suite_repo = Repository("test_suites", db)
        for suite in await suite_repo.list():
            ids = _loads(getattr(suite, "case_ids_json", "") or "[]", [])
            if case_id in ids:
                await suite_repo.update(suite.id, {
                    "case_ids_json": json.dumps([i for i in ids if i != case_id], ensure_ascii=False),
                    "updated_at": _now(),
                })
        return {"deleted": True, "case_id": case_id}


# ---------- 执行步骤（唯一执行源）----------

def _load_exec_steps(case: Any) -> Any:
    """读取用例的执行步骤：WEB=动作步骤数组，API=请求规格对象。"""
    raw = getattr(case, "exec_steps_json", "") or ""
    if not raw.strip():
        return None
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001 - 坏数据按“无执行步骤”处理
        return None


def _validate_smoke_spec(code: str) -> None:
    """校验产物是结构化 API 请求规格（执行契约），否则拒绝落库。"""
    from backend.aitestpilot.smoke_executor import parse_smoke_spec
    try:
        steps = parse_smoke_spec(code)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not steps:
        raise HTTPException(400, "请求规格没有任何请求步骤（requests 为空）。")
    for i, r in enumerate(steps, 1):
        if not isinstance(r, dict):
            raise HTTPException(400, f"第 {i} 个请求不是对象。")
        method = str(r.get("method", "")).upper()
        path = str(r.get("path", ""))
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
            raise HTTPException(400, f"第 {i} 个请求 method 非法：{r.get('method')!r}")
        if not path.startswith("/"):
            raise HTTPException(400, f"第 {i} 个请求 path 必须以 / 开头：{path!r}")


def _validate_exec_steps(case_type: str, steps: Any) -> Any:
    """按用例类型校验执行步骤。WEB 走动作目录校验，API 走请求规格校验。"""
    if case_type == "API":
        payload = steps if isinstance(steps, dict) else {"requests": steps}
        _validate_smoke_spec(json.dumps(payload, ensure_ascii=False))
        from backend.aitestpilot.smoke_executor import parse_smoke_spec
        parsed = parse_smoke_spec(json.dumps(payload, ensure_ascii=False))
        if not parsed:
            raise HTTPException(400, "API 用例至少需要一个请求步骤")
        return parsed

    from backend.aitestpilot.flow_recipe import validate_steps
    if not isinstance(steps, list):
        raise HTTPException(400, "WEB 用例的执行步骤必须是数组")
    try:
        return validate_steps(steps)
    except ValueError as e:
        raise HTTPException(400, str(e))


def _step_count(steps: Any) -> int:
    if isinstance(steps, list):
        return len(steps)
    if isinstance(steps, dict):
        return len(steps.get("requests") or [])
    return 0


@router.get("/cases/{case_id}/exec-steps")
async def get_exec_steps(case_id: str):
    """读取执行步骤 + 可选元素（编排界面据此渲染元素下拉）。"""
    async for db in get_db():
        case = await Repository("test_cases", db).get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        elements = []
        if (getattr(case, "case_type", "") or "").upper() != "API":
            rows = await Repository("ui_elements", db).list(project_id=case.project_id)
            elements = [{
                "id": r.id, "stable_key": r.stable_key, "name": r.name,
                "primary_selector": r.primary_selector, "page_url": r.page_url,
            } for r in rows if (getattr(r, "status", "ACTIVE") or "ACTIVE").upper() == "ACTIVE"]
        return {
            "case_id": case_id,
            "case_type": getattr(case, "case_type", "WEB"),
            "automation_status": getattr(case, "automation_status", "MANUAL_ONLY"),
            "exec_source": getattr(case, "exec_source", "") or "",
            "steps": _load_exec_steps(case),
            "elements": elements,
        }


@router.put("/cases/{case_id}/exec-steps")
async def save_exec_steps(case_id: str, req: Request):
    """保存执行步骤。

    source=RECORDED/MANUAL → 直接 READY（录制与手编视为已确认）；
    source=API_CONTRACT → READY（契约是确定性来源）；
    source=AI_DRAFT → PENDING_CONFIRM（AI 产物必须人工确认后才能执行）。
    """
    body = await req.json()
    steps = body.get("steps")
    source = str(body.get("source") or "MANUAL").upper()
    if source not in ("RECORDED", "MANUAL", "AI_DRAFT", "API_CONTRACT"):
        raise HTTPException(400, "source 仅支持 RECORDED / MANUAL / AI_DRAFT / API_CONTRACT")

    async for db in get_db():
        repo = Repository("test_cases", db)
        case = await repo.get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        case_type = (getattr(case, "case_type", "") or "WEB").upper()
        normalized = _validate_exec_steps("API" if case_type == "API" else "WEB", steps)
        status = "PENDING_CONFIRM" if source == "AI_DRAFT" else "READY"
        updated = await repo.update(case_id, {
            "exec_steps_json": json.dumps(normalized, ensure_ascii=False),
            "exec_source": source,
            "automation_status": status,
            "updated_at": _now(),
        })
        return {"case_id": case_id, "automation_status": updated.automation_status,
                "exec_source": updated.exec_source, "step_count": _step_count(normalized)}


@router.post("/cases/{case_id}/exec-steps/confirm")
async def confirm_exec_steps(case_id: str):
    """人工确认 AI 草稿 → READY（唯一能让 AI 产物可执行的路径）。"""
    async for db in get_db():
        repo = Repository("test_cases", db)
        case = await repo.get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        if not _load_exec_steps(case):
            raise HTTPException(400, "该用例还没有执行步骤，无法确认")
        updated = await repo.update(case_id, {"automation_status": "READY", "updated_at": _now()})
        return _case_to_dict(updated)


@router.delete("/cases/{case_id}/exec-steps")
async def delete_exec_steps(case_id: str):
    """清除执行步骤 → 回退为仅人工用例。"""
    async for db in get_db():
        repo = Repository("test_cases", db)
        case = await repo.get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        updated = await repo.update(case_id, {
            "exec_steps_json": "", "exec_source": "",
            "automation_status": "MANUAL_ONLY", "updated_at": _now(),
        })
        return _case_to_dict(updated)


@router.post("/cases/{case_id}/duplicate")
async def duplicate_case(case_id: str, req: Request):
    """复制用例：连同执行步骤一起复制成一条新用例（名称自动加「副本」后缀）。"""
    try:
        body = await req.json()
    except Exception:  # noqa: BLE001 - 允许无 body
        body = {}
    async for db in get_db():
        repo = Repository("test_cases", db)
        case = await repo.get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        title = str(body.get("title") or "").strip() or f"{getattr(case, 'title', '')} 副本"
        obj = await repo.create({
            "id": _uid(), "project_id": case.project_id,
            "case_id": "",
            "title": title[:512],
            "case_type": getattr(case, "case_type", "WEB"),
            "execution_engine": getattr(case, "execution_engine", "DOM"),
            "category": getattr(case, "category", "") or "",
            "priority": getattr(case, "priority", "P1") or "P1",
            "preconditions": getattr(case, "preconditions", "") or "",
            "tags_json": getattr(case, "tags_json", "[]") or "[]",
            "review_status": "APPROVED",
            "automation_status": getattr(case, "automation_status", "MANUAL_ONLY"),
            "exec_steps_json": getattr(case, "exec_steps_json", "") or "",
            "exec_source": getattr(case, "exec_source", "") or "",
            "source": "MANUAL",
            "created_at": _now(), "updated_at": _now(),
        })
        return _case_to_dict(obj)


# ---------- 一句话 → WebUI 步骤草稿（AI 只产出待确认草稿）----------

@router.post("/cases/{case_id}/draft-steps")
async def draft_exec_steps(case_id: str, req: Request):
    """把一句自然语言描述转成 WebUI 步骤草稿。

    元素强制来自项目元素库（stable_key 引用），产物标注 AI_DRAFT 进待确认区，
    绝不直接可执行（红线：AI 不产出可执行物）。
    """
    body = await req.json()
    instruction = str(body.get("instruction") or "").strip()
    if not instruction:
        raise HTTPException(400, "instruction 不能为空")

    async for db in get_db():
        case = await Repository("test_cases", db).get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        if (getattr(case, "case_type", "") or "").upper() == "API":
            raise HTTPException(400, "API 用例请在接口文档页生成请求草稿")
        rows = await Repository("ui_elements", db).list(project_id=case.project_id)
        elements = [{"stable_key": r.stable_key, "name": r.name, "page_url": r.page_url,
                     "primary_selector": r.primary_selector} for r in rows
                    if (getattr(r, "status", "ACTIVE") or "ACTIVE").upper() == "ACTIVE"]
        from backend.aitestpilot.action_catalog import catalog_payload
        from backend.aitestpilot.flow_recipe import bind_steps_to_library, validate_steps
        from backend.core.llm import chat_completion

        actions = ", ".join(item["action"] for item in catalog_payload()["actions"])
        element_lines = [f'- stable_key={e["stable_key"]!r} name={e["name"]!r} page={e["page_url"]!r}'
                         for e in elements[:120]]
        prompt = f"""你是 WebUI 测试编排助手。把用户的自然语言要求转成**结构化步骤 JSON**。

只输出 JSON：{{"steps": [{{"action": "...", "stable_key": "...", "value": "...", "expected": "...", "description": "..."}}]}}
action 只能是：{actions}
元素只能通过 stable_key 引用下面的可用元素，**禁止输出 CSS/XPath 选择器**。
可用元素：
{chr(10).join(element_lines) or "（元素库为空，无法生成元素步骤）"}

用例标题：{case.title}
用户要求：{instruction}"""
        try:
            raw = await chat_completion(messages=[{"role": "user", "content": prompt}],
                                        response_format={"type": "json_object"})
            parsed = json.loads(raw)
        except Exception as e:  # noqa: BLE001 - LLM 失败属于外部依赖
            raise HTTPException(502, f"步骤草稿生成失败：{e}。请检查 ATP 设置页的模型配置。") from e

        try:
            steps = validate_steps(parsed.get("steps") or [])
        except ValueError as e:
            raise HTTPException(502, f"模型返回的步骤不合法：{e}") from e
        bound, warnings = bind_steps_to_library(steps, elements)
        return {"steps": bound,
                "unbound_count": sum(1 for s in bound if (s.get("element") or {}).get("unbound")),
                "warnings": warnings}