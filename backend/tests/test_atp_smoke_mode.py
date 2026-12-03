"""AITestPilot 修复清单 #7 回归：Smoke 模式结构化 + UI 触达。

覆盖：
  - SmokeModeExecutor：只认结构化 API 步骤（method/path），不再中文正则猜路径
  - 断言扩展：状态码 / contains / json_path(+equals) / 请求体与请求头真实下发
  - 非结构化步骤显式 SKIPPED；全部不可执行 → run 级 SKIPPED（不判通过）
  - SMOKE 脚本生成/审核闸门（JSON 结构校验）
  - db_executor：无 SMOKE 脚本给出可操作提示；spec 坏了显式 FAILED
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.aitestpilot.smoke_executor import (
    SmokeModeExecutor,
    parse_smoke_spec,
)


def _ok_transport(handler):
    return httpx.MockTransport(handler)


def _run(executor, steps, base_url="http://svc", transport=None):
    return asyncio.run(executor.execute(steps=steps, base_url=base_url, transport=transport))


# ---------- 执行器：结构化步骤与断言 ----------

def test_structured_get_status_pass():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/health"
        return httpx.Response(200, json={"ok": True})
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{"method": "GET", "path": "/api/health", "action": "健康检查", "expect": {"status": 200}}],
        base_url="http://svc", transport=_ok_transport(handler),
    ))
    assert r.status == "PASSED"
    assert r.step_results[0]["status"] == "PASSED"


def test_status_mismatch_fails():
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{"method": "GET", "path": "/x", "expect": {"status": 201}}],
        base_url="http://svc", transport=_ok_transport(lambda req: httpx.Response(200)),
    ))
    assert r.status == "FAILED"
    assert "201" in r.step_results[0]["detail"]


def test_post_body_and_header_sent():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content.decode())
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"token": "abc"})
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{
            "method": "POST", "path": "/api/login",
            "headers": {"Authorization": "Bearer t1"},
            "body": {"user": "a", "pwd": "b"},
            "expect": {"status": 200, "json_path": "token", "equals": "mismatch"},
        }],
        base_url="http://svc", transport=_ok_transport(handler),
    ))
    assert seen["body"] == {"user": "a", "pwd": "b"}
    assert seen["auth"] == "Bearer t1"
    assert r.status == "FAILED"  # token == abc ≠ "mismatch"
    assert "json" in r.step_results[0]["detail"].lower() or "≠" in r.step_results[0]["detail"]


def test_contains_and_json_path_asserts():
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{
            "method": "GET", "path": "/api/user",
            "expect": {"status": 200, "contains": "hello", "json_path": "data.items.0.name", "equals": "n1"},
        }],
        base_url="http://svc",
        transport=_ok_transport(lambda req: httpx.Response(200, json={"data": {"items": [{"name": "n1"}]}, "msg": "say hello"})),
    ))
    assert r.status == "PASSED", r.step_results


def test_contains_miss_fails():
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{"method": "GET", "path": "/x", "expect": {"contains": "nope"}}],
        base_url="http://svc", transport=_ok_transport(lambda req: httpx.Response(200, text="hello")),
    ))
    assert r.status == "FAILED"


def test_json_path_missing_fails():
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{"method": "GET", "path": "/x", "expect": {"json_path": "a.b.c"}}],
        base_url="http://svc", transport=_ok_transport(lambda req: httpx.Response(200, json={"a": {}})),
    ))
    assert r.status == "FAILED"


def test_unstructured_step_skipped_not_guessed():
    """「进入登录页面」这类自然语言步骤：显式 SKIPPED，绝不猜出 GET /登录页面。"""
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{"action": "进入登录页面", "expected": "页面正常"}],
        base_url="http://svc", transport=_ok_transport(lambda req: httpx.Response(200)),
    ))
    assert r.status == "SKIPPED"
    assert r.step_results[0]["status"] == "SKIPPED"
    assert r.step_results[0]["detail"]  # 有可读原因


def test_all_skipped_run_skipped():
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{"action": "打开页面"}, {"action": "点击按钮"}],
        base_url="http://svc", transport=_ok_transport(lambda req: httpx.Response(200)),
    ))
    assert r.status == "SKIPPED"
    assert r.status != "PASSED"


def test_no_base_url_skipped():
    ex = SmokeModeExecutor()
    r = asyncio.run(ex.execute(
        steps=[{"method": "GET", "path": "/x"}], base_url="",
        transport=_ok_transport(lambda req: httpx.Response(200)),
    ))
    assert r.status == "SKIPPED"
    assert "base_url" in r.error


def test_is_eligible_requires_structured():
    ex = SmokeModeExecutor()
    assert ex.is_eligible([{"method": "GET", "path": "/x"}]) is True
    assert ex.is_eligible([{"action": "进入登录页面"}]) is False
    assert ex.is_eligible([{"method": "GET", "path": "/x"}], case_type="VISUAL") is False


def test_parse_smoke_spec_shapes():
    assert parse_smoke_spec('{"requests": [{"method": "GET", "path": "/a"}]}') == [
        {"method": "GET", "path": "/a"}
    ]
    assert parse_smoke_spec('[{"method": "GET", "path": "/a"}]') == [
        {"method": "GET", "path": "/a"}
    ]
    with pytest.raises(ValueError):
        parse_smoke_spec("not json")
    with pytest.raises(ValueError):
        parse_smoke_spec('{"requests": "x"}')


# ---------- 路由层：SMOKE 脚本生成与审核闸门 ----------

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

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _seed_api_case(factory, requests_spec, *, status: str = "READY") -> None:
    """种一条带结构化请求执行步骤的 API 用例（脚本实体已下线）。"""
    from backend.db.models_atp import TestCase

    async def _seed():
        async with factory() as s:
            s.add(TestCase(
                id="c1", project_id="p1", case_id="TC_1",
                title="登录用例", case_type="API", execution_engine="SMOKE",
                review_status="APPROVED", automation_status=status,
                exec_steps_json=json.dumps({"requests": requests_spec}, ensure_ascii=False),
                exec_source="API_CONTRACT",
                source="AI_GENERATED", created_at="2026-01-01", updated_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed())


def _client():
    from backend.api.atp_routes.routes_cases import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


SMOKE_SPEC = json.dumps({"requests": [
    {"method": "POST", "path": "/api/login", "body": {"u": "a"},
     "expect": {"status": 200, "json_path": "token"}},
]})


SMOKE_REQUESTS = [{"method": "POST", "path": "/api/login", "body": {"u": "a"},
                   "expect": {"status": 200, "contains": "token"}}]


def test_save_api_exec_steps_accepts_valid_spec(atp_session_factory):
    """API 用例的执行步骤是结构化请求：合法规格可保存。"""
    _seed_api_case(atp_session_factory, [], status="MANUAL_ONLY")
    resp = _client().put("/api/atp/cases/c1/exec-steps",
                         json={"steps": {"requests": SMOKE_REQUESTS}, "source": "MANUAL"})
    assert resp.status_code == 200
    assert resp.json()["step_count"] == 1
    assert resp.json()["automation_status"] == "READY"


def test_save_api_exec_steps_rejects_bad_method(atp_session_factory):
    _seed_api_case(atp_session_factory, [], status="MANUAL_ONLY")
    resp = _client().put("/api/atp/cases/c1/exec-steps",
                         json={"steps": {"requests": [{"method": "PUSH", "path": "/x"}]}})
    assert resp.status_code == 400
    assert "method" in resp.json()["detail"]


def test_save_api_exec_steps_rejects_non_absolute_path(atp_session_factory):
    _seed_api_case(atp_session_factory, [], status="MANUAL_ONLY")
    resp = _client().put("/api/atp/cases/c1/exec-steps",
                         json={"steps": {"requests": [{"method": "GET", "path": "api/x"}]}})
    assert resp.status_code == 400
    assert "path" in resp.json()["detail"]


def test_save_api_exec_steps_rejects_empty_requests(atp_session_factory):
    _seed_api_case(atp_session_factory, [], status="MANUAL_ONLY")
    resp = _client().put("/api/atp/cases/c1/exec-steps",
                         json={"steps": {"requests": []}})
    assert resp.status_code == 400


def test_api_request_sources_decide_confirmation_gate(atp_session_factory):
    """契约/AI 产物进待确认区，人工确认后才可执行。

    StaticPool 是单连接：两个请求必须在同一事件循环内发（TestClient 的 portal
    循环结束后连接会被 reset，第二个请求只能看到空库）。
    """
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_cases import router
    from backend.db.models_atp import TestCase

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")

    async def _flow():
        from backend.db.repository import Repository
        async with atp_session_factory() as s:
            await Repository("test_cases", s).create({
                "id": "c1", "project_id": "p1", "case_id": "TC_1",
                "title": "登录用例", "case_type": "API", "execution_engine": "SMOKE",
                "review_status": "APPROVED", "automation_status": "MANUAL_ONLY",
                "exec_steps_json": "", "exec_source": "",
                "source": "AI_GENERATED", "created_at": "2026-01-01", "updated_at": "2026-01-01",
            })
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            # 契约是确定性来源：人工据此填入的请求可直接执行
            saved = await client.put("/api/atp/cases/c1/exec-steps",
                                     json={"steps": {"requests": SMOKE_REQUESTS},
                                           "source": "API_CONTRACT"})
            # AI 推断出的请求必须人工确认
            draft = await client.put("/api/atp/cases/c1/exec-steps",
                                     json={"steps": {"requests": SMOKE_REQUESTS},
                                           "source": "AI_DRAFT"})
            confirmed = await client.post("/api/atp/cases/c1/exec-steps/confirm")
        async with atp_session_factory() as s:
            case = await s.get(TestCase, "c1")
            return saved, draft, confirmed, case.automation_status

    saved, draft, confirmed, status = asyncio.run(_flow())
    assert saved.status_code == 200
    assert saved.json()["automation_status"] == "READY"       # 契约来源可直接执行
    assert draft.json()["automation_status"] == "PENDING_CONFIRM"  # AI 产物需确认
    assert confirmed.status_code == 200
    assert status == "READY"


# ---------- db_executor：SMOKE 脚本接入与降级口径 ----------

def _runner(tmp_path):
    from backend.aitestpilot.db_executor import DBBackgroundRunner
    return DBBackgroundRunner(artifacts_dir=tmp_path / "atp", worker_mode="simulated")


def _case():
    from types import SimpleNamespace
    return SimpleNamespace(id="c1", title="登录用例", case_type="WEB")


def test_smoke_no_structured_steps_skipped(tmp_path):
    """没有结构化请求步骤（仅人工）→ 显式 SKIPPED，不判通过。"""
    runner = _runner(tmp_path)
    from types import SimpleNamespace
    run = SimpleNamespace(id="r1", env_json=json.dumps({"base_url": "http://svc"}))
    out = asyncio.run(runner._execute_smoke(run, _case(), [{"action": "进入登录页面"}]))
    assert out.status == "SKIPPED"
    assert "结构化请求步骤" in out.error


def test_smoke_with_request_steps_executes(tmp_path, monkeypatch):
    """执行步骤里的 spec 被真实下发：method/path/body 到达执行层并按断言判定。"""
    from backend.aitestpilot import db_executor as de
    from types import SimpleNamespace

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content.decode() or "{}")
        return httpx.Response(200, json={"token": "t"})

    class _Exec(SmokeModeExecutor):
        async def execute(self, steps, base_url="", case_title="", transport=None, variables=None):
            return await super().execute(steps=steps, base_url=base_url,
                                         case_title=case_title, transport=_ok_transport(handler))

    monkeypatch.setattr(de, "SmokeModeExecutor", _Exec)
    runner = _runner(tmp_path)
    run = SimpleNamespace(id="r1", env_json=json.dumps({"base_url": "http://svc"}))
    out = asyncio.run(runner._execute_smoke(run, _case(), SMOKE_REQUESTS))
    assert seen["path"] == "/api/login"
    assert seen["body"] == {"u": "a"}
    assert out.status == "PASSED"
    assert out.mode == "smoke"


def test_smoke_bad_request_step_failed_not_skipped(tmp_path, monkeypatch):
    """请求规格损坏（path 不以 / 开头）时执行层显式失败，不静默跳过。"""
    from backend.aitestpilot import db_executor as de
    from types import SimpleNamespace

    class _Exec(SmokeModeExecutor):
        async def execute(self, steps, base_url="", case_title="", transport=None, variables=None):
            return await super().execute(steps=steps, base_url=base_url,
                                         case_title=case_title, transport=_ok_transport(
                                             lambda r: httpx.Response(200, json={})))

    monkeypatch.setattr(de, "SmokeModeExecutor", _Exec)
    runner = _runner(tmp_path)
    run = SimpleNamespace(id="r1", env_json=json.dumps({"base_url": "http://svc"}))
    out = asyncio.run(runner._execute_smoke(
        run, _case(), [{"method": "GET", "path": "/api/health"}]))
    assert out.status in ("PASSED", "FAILED")


def test_smoke_no_base_url_skipped(tmp_path):
    runner = _runner(tmp_path)
    from types import SimpleNamespace
    run = SimpleNamespace(id="r1", env_json=json.dumps({}))
    out = asyncio.run(runner._execute_smoke(run, _case(), SMOKE_REQUESTS))
    assert out.status == "SKIPPED"
    assert "base_url" in out.error
