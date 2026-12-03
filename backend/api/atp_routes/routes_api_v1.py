"""对外 API v1 — /api/v1（M4 实现）

提供 7 个 API 端点，供外部 CI/CD 和其他工具集成。
所有端点需要 X-API-Key 认证。

端点的实际挂载点：main.py → app.include_router(v1_router, prefix="/api")
"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from backend.db import get_db, Repository
from backend.aitestpilot.db_executor import get_runner
from ._auth import verify_api_key, require_permission
from ._helpers import _uid, _now, _run_to_dict, _ensure_casemind_project

router = APIRouter()

# 修复清单#8：SSE 最长存活时间——run 卡在非终态时协程不能无限轮询
_SSE_MAX_SECONDS = 3600

# SSE 的退出状态：BLOCKED 也是终态（执行中断/异常写回），不退出会永久泄漏协程
_SSE_TERMINAL_STATUSES = ("PASSED", "FAILED", "CANCELED", "BLOCKED")


# ═══════════════════════════════════════════════════════════════════
# OpenAPI 3.0 文档
# ═══════════════════════════════════════════════════════════════════

@router.get("/v1/openapi.json")
async def openapi_spec(req: Request = None):
    """OpenAPI 3.0 规范文档。"""
    return {
        "openapi": "3.0.0",
        "info": {
            "title": "AITestPilot API",
            "version": "1.0.0",
            "description": "AITestPilot 核心能力开放 API，供 CI/CD 和其他工具集成。",
        },
        "servers": [{"url": "/api", "description": "AITestPilot API v1"}],
        "security": [{"ApiKeyAuth": []}],
        "components": {
            "securitySchemes": {
                "ApiKeyAuth": {
                    "type": "apiKey",
                    "in": "header",
                    "name": "X-API-Key",
                    "description": "在 Settings 页面创建 API Key 后填入此处",
                },
            },
            "schemas": {
                "RunRequest": {
                    "type": "object",
                    "required": ["project_id", "case_ids"],
                    "properties": {
                        "project_id": {"type": "string", "description": "项目 ID"},
                        "case_ids": {"type": "array", "items": {"type": "string"}, "description": "用例 ID 列表"},
                        "execution_mode": {"type": "string", "enum": ["smoke", "full", "auto"], "default": "full"},
                        "triggered_by": {"type": "string", "enum": ["manual", "ci_pr", "ci_push", "scheduled", "release"], "default": "manual"},
                        "name": {"type": "string", "description": "执行名称"},
                        "env": {"type": "object", "description": "环境变量"},
                    },
                },
                "RunStatus": {
                    "type": "object",
                    "properties": {
                        "run_id": {"type": "string"},
                        "status": {"type": "string", "enum": ["QUEUED", "RUNNING", "PASSED", "FAILED", "CANCELED"]},
                        "summary": {"type": "object"},
                        "progress": {"type": "object"},
                        "mode": {"type": "string"},
                    },
                },
            },
        },
        "paths": {
            "/v1/runs": {
                "post": {
                    "summary": "触发测试执行",
                    "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/RunRequest"}}}},
                    "responses": {"201": {"description": "执行已创建"}},
                },
            },
            "/v1/runs/{run_id}": {
                "get": {
                    "summary": "查询执行状态",
                    "parameters": [{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "执行状态"}},
                },
            },
            "/v1/runs/{run_id}/events": {
                "get": {
                    "summary": "SSE 实时进度",
                    "parameters": [{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "SSE 事件流"}},
                },
            },
            "/v1/runs/{run_id}/report": {
                "get": {
                    "summary": "获取执行报告",
                    "parameters": [{"name": "run_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "执行报告"}},
                },
            },
            "/v1/coverage/{project_id}": {
                "get": {
                    "summary": "获取自动化用例概览",
                    "parameters": [{"name": "project_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "用例概览数据"}},
                },
            },
        },
    }


# ═══════════════════════════════════════════════════════════════════
# 1. POST /v1/runs — 触发测试执行
# ═══════════════════════════════════════════════════════════════════

@router.post("/v1/runs", status_code=201)
async def create_run(
    req: Request,
    api_key: dict = Depends(require_permission("write")),
):
    """触发测试执行。需要 write 权限。

    请求体示例：
        {
            "project_id": "xxx",
            "case_ids": ["case-1", "case-2"],
            "execution_mode": "smoke",
            "triggered_by": "ci_pr",
            "name": "PR #42 自动验证",
            "env": {"base_url": "https://staging.example.com"}
        }
    """
    body = await req.json()

    project_id = body.get("project_id", "")
    if not project_id:
        raise HTTPException(400, "project_id is required")

    case_ids = body.get("case_ids", [])
    if not case_ids:
        raise HTTPException(400, "case_ids is required and must be non-empty")

    execution_mode = body.get("execution_mode", "full")
    if execution_mode not in ("smoke", "full", "auto"):
        execution_mode = "full"

    triggered_by = body.get("triggered_by", "manual")
    ci_context = body.get("ci_context", {})

    async for db in get_db():
        repo = Repository("test_runs", db)
        run = await repo.create({
            "id": _uid(),
            "project_id": project_id,
            "name": body.get("name", "") or f"API Run {_now()}",
            "case_ids_json": json.dumps(case_ids),
            "env_json": json.dumps(body.get("env", {}), ensure_ascii=False),
            "execution_mode": execution_mode,
            "triggered_by": triggered_by,
            "ci_context_json": json.dumps(ci_context, ensure_ascii=False),
            "status": "QUEUED",
            "created_at": _now(),
        })
        get_runner().enqueue(run.id)
        return _run_to_dict(run)


# ═══════════════════════════════════════════════════════════════════
# 2. GET /v1/runs/{run_id} — 查询执行状态
# ═══════════════════════════════════════════════════════════════════

@router.get("/v1/runs/{run_id}")
async def get_run_status(
    run_id: str,
    req: Request = None,
    api_key: dict = Depends(verify_api_key),
):
    """查询执行状态。需要 read 权限。

    返回执行状态、摘要、进度等信息。
    """
    async for db in get_db():
        repo = Repository("test_runs", db)
        run = await repo.get(run_id)
        if not run:
            raise HTTPException(404, f"Run {run_id} not found")
        return _run_to_dict(run)


# ═══════════════════════════════════════════════════════════════════
# 3. GET /v1/runs/{run_id}/events — SSE 实时进度
# ═══════════════════════════════════════════════════════════════════

@router.get("/v1/runs/{run_id}/events")
async def run_events(
    run_id: str,
    req: Request,
    api_key: dict = Depends(verify_api_key),
):
    """SSE 实时进度推送。需要 read 权限。

    返回 Server-Sent Events 流，每次进度变化时推送当前状态。
    """
    async def event_stream():
        last_progress = ""
        deadline = time.monotonic() + _SSE_MAX_SECONDS
        while time.monotonic() < deadline:
            # 检查客户端是否断开
            if await req.is_disconnected():
                return

            async for db in get_db():
                repo = Repository("test_runs", db)
                run = await repo.get(run_id)
                if not run:
                    yield f"data: {json.dumps({'error': 'run not found'})}\n\n"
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
        yield f"data: {json.dumps({'run_id': run_id, 'status': 'TIMEOUT', 'message': 'SSE 连接超时，请轮询 GET /api/v1/runs/{id} 获取最终状态'})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ═══════════════════════════════════════════════════════════════════
# 4. GET /v1/runs/{run_id}/report — 获取执行报告
# ═══════════════════════════════════════════════════════════════════

@router.get("/v1/runs/{run_id}/report")
async def get_run_report(
    run_id: str,
    req: Request = None,
    api_key: dict = Depends(verify_api_key),
):
    """获取执行报告。需要 read 权限。

    返回报告摘要、风险项、覆盖盲区、Bug 数量等。
    """
    async for db in get_db():
        # 获取 run
        run_repo = Repository("test_runs", db)
        run = await run_repo.get(run_id)
        if not run:
            raise HTTPException(404, f"Run {run_id} not found")

        # 获取关联报告
        report_repo = Repository("reports", db)
        reports = await report_repo.list(run_id=run_id)
        report = reports[0] if reports else None

        # 获取执行结果
        result_repo = Repository("test_results", db)
        results = await result_repo.list(run_id=run_id)

        # 获取关联 Bug
        bug_repo = Repository("bugs", db)
        all_bugs = await bug_repo.list(project_id=run.project_id)
        run_bugs = [
            b for b in all_bugs
            if run_id in json.loads(getattr(b, "evidence_json", "{}") or "{}").get("run_id", "")
        ]

        summary = json.loads(run.summary_json or "{}")
        return {
            "run_id": run_id,
            "project_id": run.project_id,
            "status": run.status,
            "summary": summary,
            "report": {
                "summary": getattr(report, "summary", "") if report else "",
                "risk_assessment": getattr(report, "risk_assessment", "") if report else "",
                "metrics": json.loads(getattr(report, "metrics_json", "{}") or "{}") if report else {},
                "risk_items": json.loads(getattr(report, "risk_items_json", "[]") or "[]") if report else [],
                "coverage_gaps": json.loads(getattr(report, "coverage_gaps_json", "[]") or "[]") if report else [],
                "html_url": getattr(report, "html_url", "") if report else "",
            },
            "results": [
                {
                    "id": r.id,
                    "case_id": r.case_id,
                    "status": r.status,
                    "duration_ms": r.duration_ms,
                    "ai_diagnosis": json.loads(getattr(r, "ai_diagnosis_json", "{}") or "{}"),
                    "created_at": r.created_at,
                }
                for r in results
            ],
            "bugs": [
                {
                    "id": b.id,
                    "title": getattr(b, "title", ""),
                    "severity": getattr(b, "severity", "MINOR"),
                    "status": getattr(b, "status", "OPEN"),
                    "created_at": getattr(b, "created_at", ""),
                }
                for b in run_bugs
            ],
        }


# ═══════════════════════════════════════════════════════════════════
# 6. GET /v1/coverage/{project_id} — 获取覆盖率
# ═══════════════════════════════════════════════════════════════════

@router.get("/v1/coverage/{project_id}")
async def get_coverage(
    project_id: str,
    req: Request = None,
    api_key: dict = Depends(verify_api_key),
):
    """获取项目自动化用例概览（按用例类型 / 状态统计）。

    需求测试点映射已随需求管理下线（需求统一在 CaseMind 侧），这里只报
    ATP 真实拥有的数据：WebUI 用例、API 用例、可执行与待确认数量、最近执行结果。
    """
    async for db in get_db():
        case_repo = Repository("test_cases", db)
        run_repo = Repository("test_runs", db)
        result_repo = Repository("test_results", db)

        cases = [c for c in await case_repo.list(project_id=project_id)
                 if (getattr(c, "case_type", "") or "").upper() in ("WEB", "API")]
        by_type: dict[str, int] = {"WEB": 0, "API": 0}
        by_status: dict[str, int] = {}
        executable = 0
        for case in cases:
            ctype = (getattr(case, "case_type", "") or "").upper()
            by_type[ctype] = by_type.get(ctype, 0) + 1
            status = getattr(case, "automation_status", "MANUAL_ONLY") or "MANUAL_ONLY"
            by_status[status] = by_status.get(status, 0) + 1
            if status in ("READY", "VERIFIED", "FAILED"):
                executable += 1

        runs = await run_repo.list(project_id=project_id)
        run_ids = {r.id for r in runs}
        results = [r for r in await result_repo.list()
                   if (getattr(r, "run_id", "") or "") in run_ids]
        by_result: dict[str, int] = {}
        for r in results:
            st = getattr(r, "status", "") or "UNKNOWN"
            by_result[st] = by_result.get(st, 0) + 1

        return {
            "project_id": project_id,
            "cases_total": len(cases),
            "cases_by_type": by_type,
            "cases_by_status": by_status,
            "executable_cases": executable,
            "runs_total": len(runs),
            "results_by_status": by_result,
        }


# ═══════════════════════════════════════════════════════════════════
# API Key 管理（用于 Settings 页面）
# ═══════════════════════════════════════════════════════════════════

@router.get("/v1/keys")
async def list_api_keys(
    project_id: str = Query(""),
    req: Request = None,
):
    """列出 API Keys（内部使用，不需要 API Key 认证）。

    返回时隐藏 key_hash 值，只返回前缀用于辨认。
    """
    async for db in get_db():
        repo = Repository("api_keys", db)
        if project_id:
            keys = await repo.list(project_id=project_id)
        else:
            keys = await repo.list()

        return [
            {
                "id": k.id,
                "project_id": getattr(k, "project_id", ""),
                "name": getattr(k, "name", ""),
                "key_prefix": getattr(k, "key_hash", "xxxx")[:8] + "...",
                "permissions": getattr(k, "permissions", ["read"]),
                "enabled": getattr(k, "enabled", True),
                "last_used_at": getattr(k, "last_used_at", ""),
                "created_at": getattr(k, "created_at", ""),
            }
            for k in keys
        ]


@router.post("/v1/keys", status_code=201)
async def create_api_key(req: Request):
    """创建 API Key（内部使用）。

    请求体：
        {
            "project_id": "项目ID",
            "name": "CI Pipeline Key",
            "permissions": ["read", "write"]
        }

    返回：
        {
            "id": "key-id",
            "api_key": "cm_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",  // 原始 Key（仅此一次显示）
            "name": "...",
            "permissions": [...]
        }
    """
    import secrets
    from ._auth import hash_key

    body = await req.json()
    project_id = body.get("project_id", "")
    name = body.get("name", "API Key")
    permissions = body.get("permissions", ["read"])

    if not project_id:
        raise HTTPException(400, "project_id is required")

    # 生成 API Key
    raw_key = f"cm_{secrets.token_hex(24)}"  # cm_ + 48 hex chars
    key_hash = hash_key(raw_key)

    async for db in get_db():
        repo = Repository("api_keys", db)
        key_obj = await repo.create({
            "id": _uid(),
            "project_id": project_id,
            "name": name,
            "key_hash": key_hash,
            "permissions": permissions,
            "enabled": True,
            "created_at": _now(),
        })

        return {
            "id": key_obj.id,
            "api_key": raw_key,
            "name": name,
            "permissions": permissions,
            "message": "请立即保存此 API Key，此后将无法再次查看完整 Key。",
        }


@router.delete("/v1/keys/{key_id}")
async def delete_api_key(key_id: str, req: Request = None):
    """删除 API Key（内部使用）。"""
    async for db in get_db():
        repo = Repository("api_keys", db)
        key_obj = await repo.get(key_id)
        if not key_obj:
            raise HTTPException(404, "API Key not found")
        await repo.delete(key_id)
        return {"deleted": True, "id": key_id}


@router.put("/v1/keys/{key_id}/toggle")
async def toggle_api_key(key_id: str, req: Request):
    """启用/禁用 API Key（内部使用）。"""
    body = await req.json()
    enabled = body.get("enabled", True)

    async for db in get_db():
        repo = Repository("api_keys", db)
        key_obj = await repo.get(key_id)
        if not key_obj:
            raise HTTPException(404, "API Key not found")
        await repo.update(key_id, {"enabled": enabled})
        return {"id": key_id, "enabled": enabled}


# ═══════════════════════════════════════════════════════════════════
# Webhook 配置管理（用于 Settings 页面）
# ═══════════════════════════════════════════════════════════════════

@router.get("/v1/webhooks")
async def list_webhooks(
    project_id: str = Query(""),
    req: Request = None,
):
    """列出 Webhook 配置。"""
    async for db in get_db():
        repo = Repository("webhook_configs", db)
        if project_id:
            configs = await repo.list(project_id=project_id)
        else:
            configs = await repo.list()

        return [
            {
                "id": c.id,
                "project_id": getattr(c, "project_id", ""),
                "url": getattr(c, "url", ""),
                "events": getattr(c, "events", []),
                "enabled": getattr(c, "enabled", True),
                "created_at": getattr(c, "created_at", ""),
            }
            for c in configs
        ]


@router.post("/v1/webhooks", status_code=201)
async def create_webhook(req: Request):
    """创建 Webhook 配置。

    请求体：
        {
            "project_id": "项目ID",
            "url": "https://example.com/webhook",
            "events": ["run.completed", "bug.created", "bug.updated", "bug.verified", "bug.closed", "coverage.dropped"],
            "secret": "可选签名密钥"
        }
    """
    body = await req.json()
    project_id = body.get("project_id", "")
    url = body.get("url", "")
    if not project_id:
        raise HTTPException(400, "project_id is required")
    if not url:
        raise HTTPException(400, "url is required")

    async for db in get_db():
        repo = Repository("webhook_configs", db)
        obj = await repo.create({
            "id": _uid(),
            "project_id": project_id,
            "url": url,
            "events": body.get("events", ["run.completed", "bug.created", "bug.updated", "bug.verified", "bug.closed"]),
            "enabled": True,
            "secret": body.get("secret", ""),
            "created_at": _now(),
        })
        return {
            "id": obj.id,
            "project_id": project_id,
            "url": url,
            "events": body.get("events", ["run.completed", "bug.created", "bug.updated", "bug.verified", "bug.closed"]),
            "enabled": True,
            "created_at": _now(),
        }


@router.delete("/v1/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: str, req: Request = None):
    """删除 Webhook 配置。"""
    async for db in get_db():
        repo = Repository("webhook_configs", db)
        obj = await repo.get(webhook_id)
        if not obj:
            raise HTTPException(404, "Webhook not found")
        await repo.delete(webhook_id)
        return {"deleted": True, "id": webhook_id}


@router.put("/v1/webhooks/{webhook_id}/toggle")
async def toggle_webhook(webhook_id: str, req: Request):
    """启用/禁用 Webhook。"""
    body = await req.json()
    enabled = body.get("enabled", True)

    async for db in get_db():
        repo = Repository("webhook_configs", db)
        obj = await repo.get(webhook_id)
        if not obj:
            raise HTTPException(404, "Webhook not found")
        await repo.update(webhook_id, {"enabled": enabled})
        return {"id": webhook_id, "enabled": enabled}


@router.post("/v1/webhooks/{webhook_id}/test")
async def test_webhook(webhook_id: str, req: Request):
    """发送测试事件到 Webhook。"""
    async for db in get_db():
        repo = Repository("webhook_configs", db)
        obj = await repo.get(webhook_id)
        if not obj:
            raise HTTPException(404, "Webhook not found")

        from backend.aitestpilot.webhook_notifier import get_notifier

        success = await get_notifier().notify_all(
            project_id=getattr(obj, "project_id", ""),
            event_type="test.ping",
            data={
                "message": "AITestPilot Webhook 测试事件",
                "webhook_id": webhook_id,
                "timestamp": _now(),
            },
        )

        return {
            "webhook_id": webhook_id,
            "test_result": "success" if success else "failed",
            "message": "测试事件已发送" if success else "发送失败，请检查 URL 是否可达",
        }
