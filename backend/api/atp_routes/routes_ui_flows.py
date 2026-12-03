"""录制会话与复杂步骤 API — /api/atp/ui-flows

录制直接产出**用例的执行步骤**：会话创建时绑定用例（新建或关联已有），
会话结束把步骤写进 ``test_cases.exec_steps_json`` 并置 READY。不再有独立的
「流程（UIFlow）」实体，也没有任何脚本编译端点。

端点：
  GET  /ui-flows/actions              41 项动作目录（侧栏插入复杂步骤用）
  POST /ui-flows/uploads              暂存上传文件/目录（文件类动作的参数来源）
  GET  /ui-flows/connectors           项目连接器可用性（DB/WebSDK/ESMS/滑块）
  POST /ui-flows/connectors/test      连接器探测
  POST /ui-flows/record-sessions      开始录制（绑定用例 + 启动独立 Chromium）
  GET  /ui-flows/record-sessions/{id} 录制快照（实时步骤/页面状态）
  POST /ui-flows/record-sessions/{id}/pause    暂停/继续
  PUT  /ui-flows/record-sessions/{id}/steps    编辑录制步骤
  POST /ui-flows/record-sessions/{id}/steps    追加复杂步骤（断言/API/DB/文件/验证码…）
  POST /ui-flows/record-sessions/{id}/stop     停止并写入用例执行步骤
  DELETE /ui-flows/record-sessions/{id}        丢弃会话
  POST /ui-flows/record-import        回退通道：粘贴 Playwright codegen 产物 → 用例执行步骤
"""
from __future__ import annotations

import json
import hashlib
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.datastructures import UploadFile

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()
UPLOAD_ROOT = Path(__file__).resolve().parents[3] / "outputs" / "aitestpilot" / "ui-uploads"


@router.post("/ui-flows/uploads")
async def stage_flow_files(req: Request):
    form = await req.form()
    project_id = str(form.get("project_id") or "").strip()
    files = form.getlist("files")
    is_directory = str(form.get("directory") or "").lower() == "true"
    if not project_id or not files or len(files) > 100 or not all(isinstance(item, UploadFile) for item in files):
        raise HTTPException(400, "请选择项目与 1–100 个文件")
    from uuid import uuid4

    target = UPLOAD_ROOT / hashlib.sha256(project_id.encode("utf-8")).hexdigest()[:16] / uuid4().hex
    target.mkdir(parents=True, exist_ok=True)
    staged: list[str] = []
    total_size = 0
    for item in files:
        content = await item.read(50 * 1024 * 1024 + 1)
        total_size += len(content)
        if len(content) > 50 * 1024 * 1024 or total_size > 200 * 1024 * 1024:
            raise HTTPException(413, "文件大小超限（单个 50MB，总计 200MB）")
        filename = re.sub(r"[^\w.\-]", "_", Path(item.filename or "upload").name)[:100] or "upload"
        path = target / (filename if is_directory and not (target / filename).exists()
                         else f"{uuid4().hex}_{filename}")
        path.write_bytes(content)
        staged.append(str(path))
    return {"paths": staged, "directory": str(target) if is_directory else "", "count": len(staged)}


@router.get("/ui-flows/actions")
async def list_flow_actions():
    from backend.aitestpilot.action_catalog import catalog_payload
    return catalog_payload()


@router.get("/ui-flows/connectors")
async def flow_connectors(project_id: str = Query(...)):
    from backend.aitestpilot.project_env import load_project_config
    from backend.aitestpilot.flow_runtime import PLUGINS
    async for db in get_db():
        config = await load_project_config(db, project_id)
        credentials = config.get("credentials") or {}
        return {"db": bool(credentials.get("ui_db_url")),
                "websdk": bool(credentials.get("websdk_prefix")),
                "plugins": {name: name in PLUGINS for name in (
                    "esms_sms_cn", "esms_email_cn", "esms_email_global",
                    "slider_captcha", "assert_email_contains_text")}}


@router.post("/ui-flows/connectors/test")
async def test_flow_connector(req: Request):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from backend.aitestpilot.project_env import load_project_config
    from backend.aitestpilot.flow_runtime import PLUGINS

    body = await req.json()
    project_id = str(body.get("project_id") or "").strip()
    action = str(body.get("action") or "").strip()
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")
    if action not in {"execute_db", *PLUGINS.keys(), "esms_sms_cn", "esms_email_cn",
                      "esms_email_global", "slider_captcha", "assert_email_contains_text"}:
        raise HTTPException(400, "不支持的连接器动作")
    async for db in get_db():
        config = await load_project_config(db, project_id)
        if action != "execute_db":
            plugin = PLUGINS.get(action)
            if plugin is None:
                return {"action": action, "status": "BLOCKED", "message": "连接器未配置"}
            try:
                await plugin({"action": action, "probe": True}, config)
                return {"action": action, "status": "READY", "message": "连接器探测成功"}
            except Exception:
                return {"action": action, "status": "BLOCKED", "message": "连接器探测失败，请检查项目配置"}
        url = str((config.get("credentials") or {}).get("ui_db_url") or "")
        if not url:
            return {"action": action, "status": "BLOCKED", "message": "未配置项目级 ui_db_url"}
        engine = None
        try:
            engine = create_async_engine(url, connect_args={"timeout": 5} if url.startswith("sqlite") else {})
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            return {"action": action, "status": "READY", "message": "只读连接探测成功"}
        except Exception:
            return {"action": action, "status": "BLOCKED", "message": "数据库连接探测失败，请检查项目配置"}
        finally:
            if engine is not None:
                await engine.dispose()


async def _load_elements(repo_session, project_id: str) -> list[dict]:
    """项目级元素库（ACTIVE）：录制的接地来源与编排界面的元素下拉共用。"""
    rows = await Repository("ui_elements", repo_session).list(project_id=project_id)
    out: list[dict] = []
    for r in rows:
        if (getattr(r, "status", "ACTIVE") or "ACTIVE").upper() != "ACTIVE":
            continue
        try:
            candidates = json.loads(getattr(r, "candidates_json", "") or "[]")
        except Exception:
            candidates = []
        out.append({
            "id": r.id,
            "stable_key": getattr(r, "stable_key", "") or "",
            "name": getattr(r, "name", "") or "",
            "primary_selector": getattr(r, "primary_selector", "") or "",
            "page_url": getattr(r, "page_url", "") or "",
            "candidates": candidates if isinstance(candidates, list) else [],
        })
    return out


async def _load_case(db, case_id, project_id: str):
    """取用例并校验归属；录制必须绑定到真实用例上。"""
    case = await Repository("test_cases", db).get(case_id)
    if not case:
        raise HTTPException(404, f"用例不存在：{case_id}")
    if getattr(case, "project_id", "") != project_id:
        raise HTTPException(400, "用例不属于当前项目")
    if (getattr(case, "case_type", "") or "").upper() == "API":
        raise HTTPException(400, "API 用例不参与 UI 录制，请在接口文档页生成请求步骤")
    return case


@router.post("/ui-flows/record-sessions")
async def start_record_session(req: Request):
    """开始录制：绑定用例 → 启动独立 Chromium → 实时回传步骤。"""
    from datetime import datetime, timezone
    from backend.aitestpilot.project_env import load_project_config
    from backend.aitestpilot.ui_recording import RecordingSession, SESSIONS

    body = await req.json()
    project_id = str(body.get("project_id") or "").strip()
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")
    case_id = str(body.get("case_id") or "").strip()
    # 录制即建用例：没给 case_id 但给了 title 时先建一条 WebUI 用例，
    # 录制结束步骤直接写进这条新用例（前端「录制」按钮走的就是这条路径）。
    new_case_title = str(body.get("title") or "").strip()
    if not case_id and not new_case_title:
        raise HTTPException(400, "请提供用例名称或选择已有用例（录制产物直接写进该用例）")

    for session_id, existing in list(SESSIONS.items()):
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(existing.created_at)).total_seconds()
        if existing.state in {"SAVED", "DELETED", "ERROR"} or age > 7200:
            await existing.close()
            SESSIONS.pop(session_id, None)
        elif existing.project_id == project_id and existing.state in {"STARTING", "RECORDING", "PAUSED"}:
            raise HTTPException(409, "该项目已有录制会话，请先停止或丢弃旧会话")

    async for db in get_db():
        case_repo = Repository("test_cases", db)
        if not case_id:
            # 建一条空的 WebUI 用例；真正变「可执行」要等录制结束写完执行步骤
            created = await case_repo.create({
                "id": _uid(), "project_id": project_id,
                "case_id": "", "title": new_case_title[:512],
                "case_type": "WEB", "execution_engine": "DOM",
                "priority": str(body.get("priority") or "P1"),
                "preconditions": "", "tags_json": "[]",
                "review_status": "APPROVED",
                "automation_status": "MANUAL_ONLY",
                "exec_steps_json": "", "exec_source": "",
                "source": "RECORDED",
                "created_at": _now(), "updated_at": _now(),
            })
            case_id = created.id
        case = await _load_case(db, case_id, project_id)
        config = await load_project_config(db, project_id)
        base_url = str(body.get("base_url") or config.get("base_url") or "").strip()
        if not base_url.startswith(("http://", "https://")):
            raise HTTPException(400, "请提供完整的 http(s) 项目地址")
        # 录制视口跟随项目测试环境配置：否则录制窗口（Chromium 默认 1280x720）
        # 与执行窗口（项目配置如 1920x900）尺寸不一致，来回切就像在"忽大忽小"。
        session = RecordingSession(
            project_id, getattr(case, "title", "") or "录制用例",
            base_url, await _load_elements(db, project_id),
            viewport=config.get("viewport") if isinstance(config.get("viewport"), dict) else None,
        )
        session.case_id = case_id
        # 默认续录：把已有执行步骤带入会话，可在录制侧栏继续追加/删改；
        # reset=true（前端「重录」）时清空重来，避免步骤不断累积。
        if body.get("reset"):
            session.warnings.append("已清空该用例原有执行步骤，重新录制")
        else:
            from backend.aitestpilot.exec_steps import load_exec_steps
            previous, _err = load_exec_steps(case)
            if previous:
                session.steps = [dict(step) for step in previous]
                session.warnings.append("已载入该用例已有的执行步骤，可继续录制或在侧栏增删")
        try:
            await session.start()
        except NotImplementedError as error:
            raise HTTPException(
                503,
                "当前后端事件循环不支持启动浏览器进程（Windows 需要 ProactorEventLoop）。"
                "请用项目根目录的 start.bat / run.py 启动服务后重试；"
                "若手工启动 uvicorn，请去掉 --reload 或改用 "
                "--loop backend.uvicorn_loop:proactor_loop_factory。",
            ) from error
        except Exception as error:
            from backend.aitestpilot.ui_recording import playwright_install_hint
            raise HTTPException(
                503,
                f"录制浏览器启动失败：{type(error).__name__}: {str(error)[:200]}。"
                f"{playwright_install_hint()}",
            ) from error
        SESSIONS[session.id] = session
        return session.snapshot()


def _record_session(session_id: str, project_id: str):
    from backend.aitestpilot.ui_recording import SESSIONS
    session = SESSIONS.get(session_id)
    if not session or not project_id or session.project_id != project_id:
        raise HTTPException(404, "录制会话不存在或不属于当前项目")
    return session


@router.get("/ui-flows/record-sessions/{session_id}")
async def get_record_session(session_id: str, project_id: str = Query(...)):
    return _record_session(session_id, project_id).snapshot()


@router.post("/ui-flows/record-sessions/{session_id}/pause")
async def pause_record_session(session_id: str, req: Request):
    body = await req.json()
    session = _record_session(session_id, str(body.get("project_id") or ""))
    if session.state not in {"RECORDING", "PAUSED"}:
        raise HTTPException(409, "录制会话已结束")
    session.state = "RECORDING" if session.state == "PAUSED" else "PAUSED"
    return session.snapshot()


@router.put("/ui-flows/record-sessions/{session_id}/steps")
async def edit_record_steps(session_id: str, req: Request):
    """整表替换录制步骤（侧栏排序/删除后再保存）。"""
    from backend.aitestpilot.flow_recipe import validate_steps
    body = await req.json()
    session = _record_session(session_id, str(body.get("project_id") or ""))
    if session.state not in {"RECORDING", "PAUSED"}:
        raise HTTPException(409, "录制会话已结束")
    try:
        steps = validate_steps(body.get("steps")) if body.get("steps") else []
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    async with session.lock:
        session.steps = [{**step, "step_no": index} for index, step in enumerate(steps, 1)]
    return session.snapshot()


@router.post("/ui-flows/record-sessions/{session_id}/steps")
async def append_record_step(session_id: str, req: Request):
    """追加一步：录制过程中插入断言/API/DB/文件/验证码等复杂步骤。

    复杂步骤不做「自动猜测」——参数由用户在侧栏显式填写，这里只做动作目录校验。
    """
    body = await req.json()
    session = _record_session(session_id, str(body.get("project_id") or ""))
    if session.state not in {"RECORDING", "PAUSED"}:
        raise HTTPException(409, "录制会话已结束")
    try:
        await session.append(body.get("step") or {}, captured=False)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    return session.snapshot()


@router.post("/ui-flows/record-sessions/{session_id}/stop")
async def stop_record_session(session_id: str, req: Request):
    """停止录制：把步骤写入绑定用例的执行步骤（READY），并关闭浏览器。"""
    from backend.aitestpilot.flow_recipe import bind_steps_to_library, validate_steps
    from backend.aitestpilot.ui_recording import stable_key_for
    body = await req.json()
    session = _record_session(session_id, str(body.get("project_id") or ""))
    if session.state not in {"RECORDING", "PAUSED"}:
        raise HTTPException(409, "录制会话已结束")
    async with session.lock:
        if not session.steps:
            raise HTTPException(400, "录制步骤为空，不能保存")
        try:
            steps = validate_steps(session.steps)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        session.state = "STOPPING"
    await session.close()
    async for db in get_db():
        element_repo = Repository("ui_elements", db)
        active = await _load_elements(db, session.project_id)
        existing_keys = {item["stable_key"] for item in active}
        # 只登记「实际触碰且唯一定位」的元素（录制红线：不凭空编造元素）
        for (page_url, selector), target in session.verified_targets.items():
            if any(selector == item.get("primary_selector") and page_url == item.get("page_url") for item in active):
                continue
            stable_key = stable_key_for(page_url, selector)
            if stable_key in existing_keys:
                continue
            item = await element_repo.create({
                "id": _uid(), "project_id": session.project_id,
                "page_url": page_url[:1024], "name": str(target.get("name") or selector)[:256],
                "stable_key": stable_key, "primary_selector": selector[:512],
                "candidates_json": json.dumps(target.get("candidates") or [], ensure_ascii=False),
                "source": "RECORDED", "status": "ACTIVE", "created_at": _now(), "updated_at": _now(),
            })
            active.append({"id": item.id, "stable_key": stable_key, "name": item.name,
                           "primary_selector": selector, "page_url": page_url,
                           "candidates": target.get("candidates") or []})
            existing_keys.add(stable_key)
        steps, warnings = bind_steps_to_library(steps, active)

        case_repo = Repository("test_cases", db)
        case = await case_repo.get(session.case_id)
        if not case:
            raise HTTPException(404, "绑定用例已不存在，录制结果未保存")
        updated = await case_repo.update(session.case_id, {
            "exec_steps_json": json.dumps(steps, ensure_ascii=False),
            "exec_source": "RECORDED",
            # 录制产物视为已确认：直接 READY，不进 AI 待确认区
            "automation_status": "READY",
            "updated_at": _now(),
        })
        session.state = "SAVED"
        return {
            "case_id": session.case_id,
            "case_title": getattr(updated, "title", "") or getattr(case, "title", ""),
            "automation_status": "READY",
            "step_count": len(steps),
            "warnings": warnings,
            "unbound_count": sum(bool((step.get("element") or {}).get("unbound")) for step in steps),
        }


@router.delete("/ui-flows/record-sessions/{session_id}")
async def delete_record_session(session_id: str, project_id: str = Query(...)):
    from backend.aitestpilot.ui_recording import SESSIONS
    session = _record_session(session_id, project_id)
    session.state = "DELETED"
    await session.close()
    SESSIONS.pop(session_id, None)
    return {"deleted": True}


@router.post("/ui-flows/record-import")
async def import_recorded_code(req: Request):
    """回退通道：把 Playwright codegen 粘贴产物解析为步骤，直接写入用例。"""
    try:
        body = await req.json()
    except Exception:
        body = {}
    project_id = str(body.get("project_id") or "").strip()
    case_id = str(body.get("case_id") or "").strip()
    code = str(body.get("code") or "")
    if not project_id or not case_id:
        raise HTTPException(400, "请选择项目与用例")
    if not code.strip():
        raise HTTPException(400, "录制代码不能为空")

    from backend.aitestpilot.flow_recipe import bind_steps_to_library, steps_from_codegen

    steps = steps_from_codegen(code)
    if not steps:
        raise HTTPException(400, "未能从录制代码中解析出任何可执行步骤（请确认是 Playwright codegen 产物）。")

    async for db in get_db():
        case = await _load_case(db, case_id, project_id)
        elements = await _load_elements(db, project_id)
        bound_steps, warnings = bind_steps_to_library(steps, elements)
        await Repository("test_cases", db).update(case_id, {
            "exec_steps_json": json.dumps(bound_steps, ensure_ascii=False),
            "exec_source": "RECORDED",
            "automation_status": "READY",
            "updated_at": _now(),
        })
        return {
            "case_id": case_id,
            "case_title": getattr(case, "title", ""),
            "step_count": len(bound_steps),
            "unbound_count": sum(1 for s in bound_steps if (s.get("element") or {}).get("unbound")),
            "warnings": warnings,
        }
