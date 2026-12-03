"""M3-3 回归：Smoke 变量替换、响应捕获、链式调用与鉴权。"""
from __future__ import annotations

import asyncio
import json

import httpx

from backend.aitestpilot.smoke_executor import SmokeModeExecutor, _resolve_json_path


def _run(steps, variables=None, handler=None):
    async def flow():
        transport = httpx.MockTransport(handler) if handler else None
        executor = SmokeModeExecutor(timeout_seconds=5)
        return await executor.execute(
            steps=steps,
            base_url="http://svc",
            variables=variables,
            transport=transport,
        )
    return asyncio.run(flow())


def test_capture_then_reuse_token_and_id_across_steps():
    """登录响应捕获 token/id，下一步路径/Header/Body 都能引用。"""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({
            "path": request.url.path,
            "headers": dict(request.headers),
            "body": json.loads(request.content.decode() or "{}"),
        })
        if request.url.path == "/login":
            return httpx.Response(200, json={"data": {"token": "t-123", "user": {"id": 7}}})
        if request.url.path == "/users/7/orders":
            assert request.headers["authorization"] == "Bearer t-123"
            assert json.loads(request.content.decode() or "{}") == {"owner": 7, "source": "smoke"}
            return httpx.Response(
                201,
                json={"id": "o-1", "state": "CREATED"},
                headers={"X-Request-Id": "req-1"},
            )
        return httpx.Response(404)

    variables = {"username": "demo", "password": "secret"}
    result = _run([
        {
            "method": "POST",
            "path": "/login",
            "body": {"username": "{{username}}", "password": "{{password}}"},
            "expect": {"status": 200, "json_path": "$.data.token"},
            "capture": {"token": "$.data.token", "user_id": "$.data.user.id"},
        },
        {
            "method": "POST",
            "path": "/users/{{user_id}}/orders",
            "headers": {"Authorization": "Bearer {{token}}"},
            "body": {"owner": "{{user_id}}", "source": "smoke"},
            "expect": {
                "status": 201,
                "regex": '"state"\\s*:\\s*"CREATED"',
                "headers": {"X-Request-Id": "req-1"},
                "max_duration_ms": 5000,
            },
            "capture": {"order_id": "$.id"},
        },
    ], variables=variables, handler=handler)

    assert result.status == "PASSED"
    assert result.variables["token"] == "t-123"
    assert result.variables["user_id"] == 7
    assert result.variables["order_id"] == "o-1"
    assert variables["order_id"] == "o-1"  # 原地更新 = run 级上下文
    assert result.step_results[0]["captured"] == ["token", "user_id"]
    assert result.step_results[1]["captured"] == ["order_id"]
    assert seen[0]["body"] == {"username": "demo", "password": "secret"}


def test_nested_variables_and_full_placeholder_preserve_type():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        assert body == {"id": 42, "profile": {"role": "admin"}}
        return httpx.Response(200, json={"ok": True})

    result = _run([
        {
            "method": "POST",
            "path": "/items/{{credentials.item_id}}",
            "body": {"id": "{{credentials.item_id}}", "profile": "{{profile}}"},
            "expect": {"status": 200},
        },
    ], variables={"credentials": {"item_id": 42}, "profile": {"role": "admin"}}, handler=handler)
    assert result.status == "PASSED"


def test_missing_variable_is_explicit_skip_not_literal_request():
    called = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request)
        return httpx.Response(200)

    result = _run([
        {"method": "GET", "path": "/users/{{missing_id}}", "expect": {"status": 200}},
    ], variables={}, handler=handler)
    assert result.status == "SKIPPED"
    assert called == []
    assert "变量未定义" in result.step_results[0]["detail"]


def test_extended_assertions_support_negative_status_text_json_and_time():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"state": "OK", "secret": "hidden"}, headers={"X-Mode": "test"})

    result = _run([
        {
            "method": "GET",
            "path": "/health",
            "expect": {
                "status": 200,
                "not_status": 500,
                "contains": "OK",
                "not_contains": "forbidden",
                "regex": '"state"\\s*:\\s*"OK"',
                "headers": {"X-Mode": "test"},
                "json_path": "$.state",
                "not_equals": "FAILED",
                "max_duration_ms": 5000,
            },
        },
    ], handler=handler)
    assert result.status == "PASSED"


def test_capture_ignores_missing_json_path_without_breaking_request():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    context = {}
    result = _run([
        {"method": "GET", "path": "/ok", "expect": {"status": 200}, "capture": {"missing": "$.none"}},
    ], variables=context, handler=handler)
    assert result.status == "PASSED"
    assert "missing" not in context
    assert result.step_results[0]["captured"] == []


def test_json_path_accepts_dollar_prefix():
    payload = {"data": {"items": [{"id": "x"}]}}
    assert _resolve_json_path(payload, "$.data.items.0.id") == "x"
