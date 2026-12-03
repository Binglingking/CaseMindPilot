"""重构后回归：用例执行步骤的读写与状态机（原 M2-4 脚本审核 UI 的后继）。

覆盖：
  - GET /cases/{id}/exec-steps：返回执行步骤 + 元素库下拉数据
  - PUT /cases/{id}/exec-steps：动作目录校验；RECORDED/MANUAL 直接 READY
  - AI 草稿（source=AI_DRAFT）落 PENDING_CONFIRM，必须人工确认才可执行
  - DELETE /cases/{id}/exec-steps：清空后回退为仅人工
  - 已下线的脚本端点不再存在（404）
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

WEB_STEPS = [
    {"action": "open", "value": "/login"},
    {"action": "click", "element": {"selector": "#submit"}},
]


@pytest.fixture
def atp_session_factory(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    eng = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _seed_case(factory, *, case_type: str = "FUNCTIONAL",
               steps: list | None = None, status: str = "MANUAL_ONLY") -> None:
    from backend.db.models_atp import TestCase

    async def _seed():
        async with factory() as s:
            s.add(TestCase(
                id="c1", project_id="p1", case_id="TC_1",
                title="登录用例", case_type=case_type,
                execution_engine="SMOKE" if case_type == "API" else "DOM",
                review_status="APPROVED", automation_status=status,
                exec_steps_json=json.dumps(steps, ensure_ascii=False) if steps else "",
                source="MANUAL", created_at="2026-01-01", updated_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed())


def _client():
    from backend.api.atp_routes.routes_cases import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


def _async_client():
    """同一测试内发多个请求必须走 httpx.AsyncClient + ASGITransport 同事件循环：
    TestClient 的 portal 循环会在请求结束后取消 StaticPool 单连接的 reset，
    第二个请求拿到全新空内存库（test_atp_m2_1.py 文档字符串同款陷阱）。"""
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_cases import router

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _run_scenario(factory, requests):
    """在同一事件循环里发请求并读库。

    StaticPool 是单连接：TestClient 的 portal 循环结束后连接会被 reset，
    后续请求只能看到空库（test_atp_m2_1.py 文档字符串同款陷阱），
    因此「发请求 + 校验落库」必须在同一个 asyncio.run 内完成。
    """
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_cases import router
    from backend.db.models_atp import TestCase

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")

    async def _go():
        results = []
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            for method, path, payload in requests:
                resp = await client.request(method, path, json=payload)
                results.append(resp)
            async with factory() as session:
                case = await session.get(TestCase, "c1")
                snapshot = None if case is None else {
                    "automation_status": case.automation_status,
                    "exec_source": case.exec_source,
                    "exec_steps_json": case.exec_steps_json or "",
                }
        return results, snapshot
    return asyncio.run(_go())


# ---------- GET ----------

def test_get_exec_steps_returns_steps_and_elements(atp_session_factory):
    _seed_case(atp_session_factory, steps=WEB_STEPS, status="READY")
    resp = _client().get("/api/atp/cases/c1/exec-steps")
    assert resp.status_code == 200
    body = resp.json()
    assert [s["action"] for s in body["steps"]] == ["open", "click"]
    assert body["automation_status"] == "READY"
    assert body["elements"] == []


def test_get_exec_steps_404(atp_session_factory):
    assert _client().get("/api/atp/cases/missing/exec-steps").status_code == 404


# ---------- PUT ----------

def test_put_rejects_unknown_action(atp_session_factory):
    _seed_case(atp_session_factory)
    resp = _client().put("/api/atp/cases/c1/exec-steps",
                         json={"steps": [{"action": "teleport"}]})
    assert resp.status_code == 400
    assert "非法" in resp.json()["detail"]


def test_put_rejects_element_action_without_element(atp_session_factory):
    _seed_case(atp_session_factory)
    resp = _client().put("/api/atp/cases/c1/exec-steps",
                         json={"steps": [{"action": "click"}]})
    assert resp.status_code == 400


def test_put_rejects_empty_steps(atp_session_factory):
    _seed_case(atp_session_factory)
    resp = _client().put("/api/atp/cases/c1/exec-steps", json={"steps": []})
    assert resp.status_code == 400


def test_put_recorded_marks_case_ready(atp_session_factory):
    """录制/手编产物视为已确认：直接 READY，不进 AI 待确认区。"""
    _seed_case(atp_session_factory)
    [resp], snapshot = _run_scenario(atp_session_factory, [
        ("PUT", "/api/atp/cases/c1/exec-steps", {"steps": WEB_STEPS, "source": "RECORDED"}),
    ])
    assert resp.status_code == 200
    assert resp.json()["automation_status"] == "READY"
    assert resp.json()["exec_source"] == "RECORDED"
    assert snapshot["exec_source"] == "RECORDED"
    assert json.loads(snapshot["exec_steps_json"])[1]["element"]["selector"] == "#submit"


def test_put_ai_draft_requires_confirmation(atp_session_factory):
    """AI 产物进待确认区，人工确认前不可执行（红线：AI 不产出可执行物）。"""
    _seed_case(atp_session_factory)
    [resp], snapshot = _run_scenario(atp_session_factory, [
        ("PUT", "/api/atp/cases/c1/exec-steps", {"steps": WEB_STEPS, "source": "AI_DRAFT"}),
    ])
    assert resp.status_code == 200
    assert resp.json()["automation_status"] == "PENDING_CONFIRM"
    assert snapshot["automation_status"] == "PENDING_CONFIRM"
    assert snapshot["exec_source"] == "AI_DRAFT"


def test_put_api_case_accepts_requests_spec(atp_session_factory):
    """API 用例的执行步骤是结构化请求；非法请求被拒。"""
    _seed_case(atp_session_factory, case_type="API")
    results, snapshot = _run_scenario(atp_session_factory, [
        ("PUT", "/api/atp/cases/c1/exec-steps", {
            "steps": {"requests": [{"method": "GET", "path": "/api/health",
                                    "expect": {"status": 200}}]},
            "source": "API_CONTRACT",
        }),
        ("PUT", "/api/atp/cases/c1/exec-steps",
         {"steps": {"requests": [{"method": "FLY", "path": "x"}]}}),
    ])
    assert results[0].status_code == 200
    assert results[1].status_code == 400
    assert snapshot["exec_source"] == "API_CONTRACT"


def test_put_rejects_unknown_source(atp_session_factory):
    _seed_case(atp_session_factory)
    resp = _client().put("/api/atp/cases/c1/exec-steps",
                         json={"steps": WEB_STEPS, "source": "MAGIC"})
    assert resp.status_code == 400


# ---------- 确认 / 清除 ----------

def test_confirm_draft_turns_ready(atp_session_factory):
    _seed_case(atp_session_factory, steps=WEB_STEPS, status="PENDING_CONFIRM")
    resp = _client().post("/api/atp/cases/c1/exec-steps/confirm")
    assert resp.status_code == 200
    assert resp.json()["automation_status"] == "READY"


def test_confirm_without_steps_rejected(atp_session_factory):
    _seed_case(atp_session_factory)
    assert _client().post("/api/atp/cases/c1/exec-steps/confirm").status_code == 400


def test_delete_steps_returns_case_to_manual_only(atp_session_factory):
    _seed_case(atp_session_factory, steps=WEB_STEPS, status="READY")
    [resp], snapshot = _run_scenario(atp_session_factory, [
        ("DELETE", "/api/atp/cases/c1/exec-steps", None),
    ])
    assert resp.status_code == 200
    assert resp.json()["automation_status"] == "MANUAL_ONLY"
    assert snapshot["exec_steps_json"] == ""


# ---------- 已下线的脚本端点 ----------

def test_removed_script_endpoints_are_gone(atp_session_factory):
    """脚本实体与审核端点随重构整体移除：路由不存在（404/405）。"""
    _seed_case(atp_session_factory)
    client = _client()
    assert client.get("/api/atp/scripts/s1").status_code in (404, 405)
    assert client.put("/api/atp/scripts/s1", json={"code": "x"}).status_code in (404, 405)
    assert client.post("/api/atp/scripts/s1/approve").status_code in (404, 405)
    assert client.post("/api/atp/cases/c1/scripts", json={"engine": "DOM"}).status_code in (404, 405)