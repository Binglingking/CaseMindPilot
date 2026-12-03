"""执行管理 API — /api/atp/runs"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from backend.db import get_db, Repository
from backend.aitestpilot.db_executor import get_runner
from ._helpers import _uid, _now, _run_to_dict

router = APIRouter()

# 修复清单#8：SSE 最长存活时间——run 卡在非终态时协程不能无限轮询
_SSE_MAX_SECONDS = 3600

# SSE 的退出状态：BLOCKED 也是终态（执行中断/异常写回），不退出会永久泄漏协程
_SSE_TERMINAL_STATUSES = ("PASSED", "FAILED", "CANCELED", "BLOCKED")


@router.get("/runs")
async def list_runs(project_id: str = Query(...), req: Request = None):
    async for db in get_db():
        repo = Repository("test_runs", db)
        rows = await repo.list(project_id=project_id)
        return [_run_to_dict(r) for r in rows]


@router.get("/runs/{run_id}")
async def get_run(run_id: str, req: Request):
    async for db in get_db():
        repo = Repository("test_runs", db)
        obj = await repo.get(run_id)
        if not obj:
            raise HTTPException(404, "Not found")
        return _run_to_dict(obj)


@router.post("/runs")
async def create_run(req: Request):
    """创建测试执行。

    请求体：
        {
            "project_id": "项目ID",
            "case_ids": ["用例ID列表"],
            "execution_mode": "smoke" | "full" | "auto",  // 默认 full
            "triggered_by": "manual" | "ci_pr" | "ci_push" | "scheduled" | "release",
            "name": "执行名称（可选）",
            "env": {"base_url": "...", "browser": "chromium"},
            "suite_id": "用例集ID（可选，归属执行记录）",
            "debug": true            // 调试运行：单用例 + 可见浏览器
        }
    """
    body = await req.json()
    execution_mode = body.get("execution_mode", "full")
    if execution_mode not in ("smoke", "full", "auto"):
        execution_mode = "full"

    case_ids = body.get("case_ids", [])
    env = dict(body.get("env") or {})
    suite_id = str(body.get("suite_id") or "")
    # 调试运行：强制单用例 + 可见浏览器 + 真实执行（不看项目 headless 配置）。
    # 复用既有 run 链路与 SSE 进度通道，不新建执行引擎。
    debug = bool(body.get("debug"))
    if debug:
        if len(case_ids) != 1:
            raise HTTPException(400, "调试运行一次只能跑一条用例")
        env["headless"] = False
        suite_id = ""

    async for db in get_db():
        repo = Repository("test_runs", db)
        obj = await repo.create({
            "id": _uid(), "project_id": body["project_id"],
            "name": body.get("name", "") or (f"调试 {_now()}" if debug else f"Run {_now()}"),
            "case_ids_json": json.dumps(case_ids),
            "env_json": json.dumps(env, ensure_ascii=False),
            "execution_mode": execution_mode,
            "triggered_by": body.get("triggered_by", "manual"),
            "suite_id": suite_id,
            "status": "QUEUED", "created_at": _now(),
        })
        # 真实后台执行
        get_runner().enqueue(obj.id)
        return _run_to_dict(obj)


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, req: Request):
    """SSE endpoint for real-time run progress."""
    async def event_stream():
        last_progress = ""
        deadline = time.monotonic() + _SSE_MAX_SECONDS
        while time.monotonic() < deadline:
            # 客户端断开后立即退出，不再空转轮询
            if await req.is_disconnected():
                return
            async for db in get_db():
                repo = Repository("test_runs", db)
                run = await repo.get(run_id)
                if not run:
                    yield f"data: {json.dumps({'error': 'not found'})}\n\n"
                    return
                progress = run.progress_json or "{}"
                if progress != last_progress:
                    last_progress = progress
                    yield f"data: {json.dumps({'run_id': run_id, 'status': run.status, 'progress': json.loads(progress)})}\n\n"
                if run.status in _SSE_TERMINAL_STATUSES:
                    yield f"data: {json.dumps({'run_id': run_id, 'status': run.status, 'finished': True})}\n\n"
                    return
            await asyncio.sleep(1)
        # 达到最大时长仍未终态：告知客户端去轮询 run 状态，并退出释放协程
        yield f"data: {json.dumps({'run_id': run_id, 'status': 'TIMEOUT', 'message': 'SSE 连接超时，请轮询 GET /api/atp/runs/{id} 获取最终状态'})}\n\n"
    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, req: Request):
    async for db in get_db():
        repo = Repository("test_runs", db)
        obj = await repo.update(run_id, {"status": "CANCELED", "cancel_requested": 1, "finished_at": _now()})
        # 同时通知后台执行器取消
        get_runner().cancel(run_id)
        return _run_to_dict(obj)


@router.get("/runs/{run_id}/results")
async def run_results(run_id: str, req: Request):
    async for db in get_db():
        repo = Repository("test_results", db)
        rows = await repo.list(run_id=run_id)
        return [{
            "id": r.id, "run_id": r.run_id, "case_id": r.case_id,
            "status": r.status, "duration_ms": r.duration_ms,
            "step_results": r.step_results if isinstance(r.step_results, list) else [],
            "screenshots": json.loads(r.screenshots_json or "[]"),
            "ai_diagnosis": json.loads(r.ai_diagnosis_json or "{}"),
            # 执行过程可视化：脚本实际执行的动作轨迹（结果详情页回看）
            "actions": json.loads(getattr(r, "visual_diff_json", "{}") or "{}").get("actions", []),
            "video_url": getattr(r, "video_url", "") or "",
            "has_replay": bool(getattr(r, "video_url", "") or getattr(r, "share_token", "")),
            "created_at": r.created_at,
        } for r in rows]


# ═══════════════════════════════════════════════════════════════════
# M5: 会话回放与问题复现 API
# ═══════════════════════════════════════════════════════════════════

@router.get("/runs/{run_id}/results/{result_id}/replay")
async def get_replay_data(run_id: str, result_id: str, req: Request = None):
    """获取回放数据。

    返回视频、DOM 快照、网络日志等完整回放数据。
    """
    async for db in get_db():
        repo = Repository("test_results", db)
        result = await repo.get(result_id)
        if not result or getattr(result, "run_id", "") != run_id:
            raise HTTPException(404, "Result not found")

        return {
            "result_id": result_id,
            "run_id": run_id,
            "case_id": getattr(result, "case_id", ""),
            "status": getattr(result, "status", ""),
            "video_url": getattr(result, "video_url", "") or "",
            "trace_url": json.loads(getattr(result, "visual_diff_json", "{}") or "{}").get("trace_url", ""),
            "dom_snapshots": json.loads(getattr(result, "dom_snapshots_json", "[]") or "[]"),
            "har_data": json.loads(getattr(result, "har_data_json", "{}") or "{}"),
            "console_logs": getattr(result, "console_logs", "") or "",
            "screenshots": json.loads(getattr(result, "screenshots_json", "[]") or "[]"),
            "ai_diagnosis": json.loads(getattr(result, "ai_diagnosis_json", "{}") or "{}"),
            "share_token": getattr(result, "share_token", "") or "",
            "available": bool(getattr(result, "video_url", "") or getattr(result, "dom_snapshots_json", "")),
        }


@router.get("/runs/{run_id}/results/{result_id}/replay/video")
async def download_replay_video(run_id: str, result_id: str, req: Request = None):
    """获取回放视频文件路径（重定向到静态文件）。"""
    async for db in get_db():
        repo = Repository("test_results", db)
        result = await repo.get(result_id)
        if not result or getattr(result, "run_id", "") != run_id:
            raise HTTPException(404, "Result not found")

        video_url = getattr(result, "video_url", "") or ""
        if not video_url:
            raise HTTPException(404, "No video recording available")

        return {"video_url": video_url, "result_id": result_id}


@router.get("/runs/{run_id}/results/{result_id}/replay/trace")
async def download_replay_trace(run_id: str, result_id: str, req: Request = None):
    """获取 Trace 文件路径。"""
    async for db in get_db():
        repo = Repository("test_results", db)
        result = await repo.get(result_id)
        if not result or getattr(result, "run_id", "") != run_id:
            raise HTTPException(404, "Result not found")

        trace_url = json.loads(getattr(result, "visual_diff_json", "{}") or "{}").get("trace_url", "")
        if not trace_url:
            raise HTTPException(404, "No trace available")

        return {"trace_url": trace_url, "result_id": result_id}


@router.post("/runs/{run_id}/results/{result_id}/replay/share")
async def share_replay(run_id: str, result_id: str, req: Request):
    """生成分享链接。

    返回一次性分享 token，可在浏览器中查看回放。
    """
    import secrets

    async for db in get_db():
        repo = Repository("test_results", db)
        result = await repo.get(result_id)
        if not result or getattr(result, "run_id", "") != run_id:
            raise HTTPException(404, "Result not found")

        # 如果没有 share_token，生成一个
        share_token = getattr(result, "share_token", "") or ""
        if not share_token:
            share_token = secrets.token_urlsafe(24)
            await repo.update(result_id, {"share_token": share_token})

        return {
            "result_id": result_id,
            "run_id": run_id,
            "share_token": share_token,
            "share_url": f"/api/atp/replay/{share_token}",
            "message": "分享链接已生成，可复制给开发人员查看回放。",
        }


@router.get("/replay/{share_token}")
async def view_shared_replay(share_token: str, req: Request = None):
    """通过分享 token 查看回放（无需认证）。

    返回完整的回放数据，供分享链接使用。
    """
    async for db in get_db():
        repo = Repository("test_results", db)
        # 查找匹配 share_token 的结果
        all_results = await repo.list()
        for r in all_results:
            if getattr(r, "share_token", "") == share_token:
                return {
                    "result_id": r.id,
                    "run_id": getattr(r, "run_id", ""),
                    "case_id": getattr(r, "case_id", ""),
                    "status": getattr(r, "status", ""),
                    "duration_ms": getattr(r, "duration_ms", 0),
                    "video_url": getattr(r, "video_url", "") or "",
                    "trace_url": json.loads(getattr(r, "visual_diff_json", "{}") or "{}").get("trace_url", ""),
                    "dom_snapshots": json.loads(getattr(r, "dom_snapshots_json", "[]") or "[]"),
                    "har_data": json.loads(getattr(r, "har_data_json", "{}") or "{}"),
                    "console_logs": getattr(r, "console_logs", "") or "",
                    "screenshots": json.loads(getattr(r, "screenshots_json", "[]") or "[]"),
                    "ai_diagnosis": json.loads(getattr(r, "ai_diagnosis_json", "{}") or "{}"),
                    "available": True,
                }

        raise HTTPException(404, "Share link not found or expired")
