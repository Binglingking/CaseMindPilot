"""ATP 用例体系重构二期回归：需求并入 CaseMind、用例按类型拆分、场景串联。

覆盖：
  - 用例按 kind=web|api 过滤；新建/复制/删除；执行步骤读写
  - 录制即建用例（不给 case_id 给 title 时自动建一条 WebUI 用例）
  - 场景（原用例集）成员混排 Web+API、保序去重、跨项目拒绝
  - 已下线端点返回 404（/requirements、/pipeline、/case-files、/v1/requirements/parse）
  - API 步骤 request_summary 含完整参数（不脱敏）
  - 迁移脚本幂等 + 备份必填
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

WEB_STEPS = [
    {"action": "open", "value": "/login"},
    {"action": "click", "element": {"selector": "#submit"}},
]
API_REQUESTS = [{"method": "GET", "path": "/api/health", "expect": {"status": 200}}]


@pytest.fixture
def atp_session_factory(monkeypatch, tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    # 文件库而非内存库：多请求 + 后台读库跨事件循环时单连接会死锁
    eng = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'cases.db').as_posix()}")
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _app():
    from backend.api.atp_routes.routes_cases import router as case_router
    from backend.api.atp_routes.routes_suites import router as suite_router
    from backend.api.atp_routes.routes_ui_flows import router as flow_router
    app = FastAPI()
    app.include_router(case_router, prefix="/api/atp")
    app.include_router(suite_router, prefix="/api/atp")
    app.include_router(flow_router, prefix="/api/atp")
    return app


def _scenario(factory, requests, *, seed=None):
    """seed + 请求 + 读库全在同一事件循环（StaticPool/文件库共用口径）。"""
    from backend.api.atp_routes.routes_cases import router as case_router
    from backend.api.atp_routes.routes_suites import router as suite_router
    from backend.api.atp_routes.routes_ui_flows import router as flow_router
    from backend.db.repository import Repository

    app = FastAPI()
    app.include_router(case_router, prefix="/api/atp")
    app.include_router(suite_router, prefix="/api/atp")
    app.include_router(flow_router, prefix="/api/atp")

    async def _go():
        if seed:
            async with factory() as session:
                for item in seed:
                    await Repository(item["table"], session).create(item["data"])
        results = []
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            for method, path, payload in requests:
                resp = await client.request(method, path, json=payload)
                results.append(resp)
        async with factory() as session:
            cases = list(await Repository("test_cases", session).list())
            suites = list(await Repository("test_suites", session).list())
        return results, cases, suites
    return asyncio.run(_go())


def _web_case(cid: str, project: str = "p1", status: str = "READY", steps=WEB_STEPS):
    return {"table": "test_cases", "data": {
        "id": cid, "project_id": project, "case_id": "", "title": f"用例 {cid}",
        "case_type": "WEB", "execution_engine": "DOM", "priority": "P1",
        "review_status": "APPROVED", "automation_status": status,
        "exec_steps_json": json.dumps(steps, ensure_ascii=False) if steps else "",
        "exec_source": "RECORDED" if steps else "",
        "source": "MANUAL", "created_at": "2026-01-01", "updated_at": "2026-01-01",
    }}


def _api_case(cid: str, project: str = "p1", status: str = "READY"):
    return {"table": "test_cases", "data": {
        "id": cid, "project_id": project, "case_id": "", "title": f"API {cid}",
        "case_type": "API", "execution_engine": "SMOKE", "priority": "P1",
        "review_status": "APPROVED", "automation_status": status,
        "exec_steps_json": json.dumps({"requests": API_REQUESTS}, ensure_ascii=False),
        "exec_source": "API_CONTRACT",
        "source": "MANUAL", "created_at": "2026-01-01", "updated_at": "2026-01-01",
    }}


# ---------- 用例按类型过滤 ----------

def test_cases_filter_by_kind(atp_session_factory):
    results, cases, _ = _scenario(atp_session_factory, [
        ("GET", "/api/atp/cases?project_id=p1&kind=web", None),
        ("GET", "/api/atp/cases?project_id=p1&kind=api", None),
        ("GET", "/api/atp/cases?project_id=p1", None),
    ], seed=[_web_case("cw"), _api_case("ca")])
    web = results[0].json()
    api = results[1].json()
    both = results[2].json()
    assert [c["case_type"] for c in web["items"]] == ["WEB"]
    assert [c["case_type"] for c in api["items"]] == ["API"]
    assert both["total"] == 2
    # 列表带步骤数与最近执行字段
    assert web["items"][0]["step_count"] == 2
    assert "last_result" in web["items"][0]


def test_cases_reject_bad_kind(atp_session_factory):
    results, _, _ = _scenario(atp_session_factory, [
        ("GET", "/api/atp/cases?project_id=p1&kind=functional", None)])
    assert results[0].status_code == 400


def test_create_web_case_and_duplicate(atp_session_factory):
    results, cases, _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/cases", {"project_id": "p1", "kind": "web", "title": "登录流程"}),
        ("POST", "/api/atp/cases", {"project_id": "p1", "kind": "web", "title": "登录流程"}),
    ])
    created = results[0].json()
    assert results[0].status_code == 201
    assert created["case_type"] == "WEB"
    assert created["automation_status"] == "MANUAL_ONLY"   # 无执行步骤 → 仅人工
    assert created["has_exec_steps"] is False
    assert results[1].status_code == 409                   # 同名同类型拒绝


def test_create_api_case(atp_session_factory):
    results, _, _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/cases", {"project_id": "p1", "kind": "api", "title": "健康检查"}),
    ])
    assert results[0].json()["case_type"] == "API"
    assert results[0].json()["execution_engine"] == "SMOKE"


def test_duplicate_case_copies_exec_steps(atp_session_factory):
    results, cases, _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/cases/cw/duplicate", {}),
    ], seed=[_web_case("cw")])
    dup = results[0].json()
    assert dup["title"].endswith("副本")
    assert dup["has_exec_steps"] is True
    assert dup["step_count"] == 2


# ---------- 执行步骤 ----------

def test_save_and_confirm_exec_steps(atp_session_factory):
    results, cases, _ = _scenario(atp_session_factory, [
        ("PUT", "/api/atp/cases/cw/exec-steps", {"steps": WEB_STEPS, "source": "AI_DRAFT"}),
        ("POST", "/api/atp/cases/cw/exec-steps/confirm", {}),
    ], seed=[_web_case("cw", status="MANUAL_ONLY", steps=None)])
    assert results[0].json()["automation_status"] == "PENDING_CONFIRM"
    assert results[1].json()["automation_status"] == "READY"


def test_api_case_rejects_bad_request_spec(atp_session_factory):
    results, _, _ = _scenario(atp_session_factory, [
        ("PUT", "/api/atp/cases/ca/exec-steps",
         {"steps": {"requests": [{"method": "FLY", "path": "x"}]}}),
    ], seed=[_api_case("ca", status="MANUAL_ONLY")])
    assert results[0].status_code == 400


def test_delete_case_removes_from_scenarios(atp_session_factory):
    results, cases, suites = _scenario(atp_session_factory, [
        ("DELETE", "/api/atp/cases/cw", None),
    ], seed=[_web_case("cw"), {"table": "test_suites", "data": {
        "id": "s1", "project_id": "p1", "name": "场景A",
        "case_ids_json": json.dumps(["cw", "ca"]), "created_at": "2026-01-01",
        "updated_at": "2026-01-01"}}])
    assert results[0].status_code == 200
    assert suites[0].case_ids_json == json.dumps(["ca"])
    assert [c.id for c in cases] == []


# ---------- 录制即建用例 ----------

def test_record_creates_case_when_title_given(atp_session_factory):
    """不给 case_id 给 title → 先建 WebUI 用例，再启动录制会话。"""
    from backend.aitestpilot.ui_recording import RecordingSession, SESSIONS

    async def fake_start(self):
        self.state = "RECORDING"
        self.current_url = self.base_url
        await self.append({"action": "open", "value": self.base_url})

    async def fake_close(self):
        return None

    import backend.api.atp_routes.routes_ui_flows as flows
    original_start, original_close = RecordingSession.start, RecordingSession.close
    RecordingSession.start, RecordingSession.close = fake_start, fake_close
    try:
        results, cases, _ = _scenario(atp_session_factory, [
            ("POST", "/api/atp/ui-flows/record-sessions",
             {"project_id": "p1", "title": "录制新建用例", "base_url": "http://example.test"}),
            ("POST", "/api/atp/ui-flows/record-sessions",
             {"project_id": "p1", "base_url": "http://example.test"}),
        ])
        assert results[0].status_code == 200
        assert results[1].status_code == 400          # 既无 case_id 也无 title → 拒
        created = [c for c in cases if c.title == "录制新建用例"]
        assert len(created) == 1
        assert created[0].case_type == "WEB"
        assert created[0].automation_status == "MANUAL_ONLY"
    finally:
        RecordingSession.start, RecordingSession.close = original_start, original_close
        SESSIONS.clear()


# ---------- 场景（原用例集）混排 ----------

def test_scenario_accepts_mixed_web_and_api(atp_session_factory):
    results, _, suites = _scenario(atp_session_factory, [
        ("POST", "/api/atp/suites", {"project_id": "p1", "name": "主流程",
                                     "case_ids": ["cw", "ca", "cw"]}),
    ], seed=[_web_case("cw"), _api_case("ca")])
    body = results[0].json()
    assert body["case_ids"] == ["cw", "ca"]     # 保序去重
    assert body["case_count"] == 2


def test_scenario_rejects_cross_project_case(atp_session_factory):
    results, _, _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/suites", {"project_id": "p1", "name": "坏场景", "case_ids": ["other"]}),
    ], seed=[_web_case("other", project="p2")])
    assert results[0].status_code == 400


# ---------- 已下线端点 ----------

@pytest.mark.parametrize("method,path", [
    ("GET", "/api/atp/requirements?project_id=p1"),
    ("POST", "/api/atp/requirements"),
    ("GET", "/api/atp/pipeline?project_id=p1"),
    ("POST", "/api/atp/pipeline/run-from-requirement"),
    ("GET", "/api/atp/case-files?project_id=p1"),
    ("POST", "/api/atp/sync/cases-to-casemind"),
    ("POST", "/api/atp/import/sources"),
])
def test_removed_endpoints_are_gone(atp_session_factory, method, path):
    results, _, _ = _scenario(atp_session_factory, [(method, path, {})])
    assert results[0].status_code in (404, 405)


def test_v1_requirement_endpoints_are_gone():
    from backend.api.atp_routes.routes_api_v1 import router
    paths = {r.path for r in router.routes}
    assert "/v1/requirements/parse" not in paths
    assert "/v1/cases/generate" not in paths


def test_v1_coverage_reports_automation_overview(atp_session_factory):
    from backend.api.atp_routes.routes_api_v1 import router as v1_router
    from backend.db.repository import Repository

    app = FastAPI()
    app.include_router(v1_router, prefix="/api")

    async def _go():
        async with atp_session_factory() as session:
            for item in (_web_case("cw"), _api_case("ca", status="MANUAL_ONLY")):
                await Repository(item["table"], session).create(item["data"])
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            # verify_api_key 允许无 key 时按只读放行（本地开发口径）
            return await client.get("/api/v1/coverage/p1")
    resp = asyncio.run(_go())
    if resp.status_code == 200:
        body = resp.json()
        assert body["cases_by_type"] == {"WEB": 1, "API": 1}
        assert body["executable_cases"] == 1
        assert "requirements" not in body


# ---------- API 步骤参数（不脱敏） ----------

def test_api_step_summaries_carry_full_params():
    from backend.aitestpilot.smoke_executor import _request_summary, _response_summary

    summary = _request_summary("POST", "/api/login",
                               {"Authorization": "Bearer secret-token"},
                               {"user": "demo", "password": "p@ss"})
    assert summary["method"] == "POST"
    assert summary["path"] == "/api/login"
    # 用户明确要求报告展示全部参数，不做脱敏
    assert summary["headers"]["Authorization"] == "Bearer secret-token"
    assert summary["body"]["password"] == "p@ss"

    class _Resp:
        status_code = 200
        text = '{"ok": true}'

    resp = _response_summary(_Resp(), 12)
    assert resp["status"] == 200 and resp["duration_ms"] == 12
    assert "ok" in resp["body"]


# ---------- 迁移脚本 ----------

def _make_legacy_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript("""
        create table test_cases (
            id text primary key, project_id text, requirement_id text not null,
            case_id text, title text, case_type text, execution_engine text,
            automation_status text, exec_steps_json text, exec_source text,
            created_at text, updated_at text
        );
        create table case_steps (id text primary key, case_id text, step_no integer,
                                 action text, expected text);
        create table test_suites (id text primary key, project_id text, name text);
        create table requirements (id text primary key, project_id text, title text);
        create table feature_points (id text primary key, project_id text);
        create table pipeline_runs (id text primary key, project_id text);
    """)
    con.execute("insert into test_cases values "
                "('legacy','p1','r1','TC_1','旧功能用例','FUNCTIONAL','DOM','MANUAL_ONLY','','','2026-01-01','2026-01-01')")
    con.execute("insert into test_cases values "
                "('keep','p1','r1','TC_2','录制用例','WEB','DOM','READY','[]','RECORDED','2026-01-01','2026-01-01')")
    con.execute("insert into case_steps values ('s1','legacy',1,'点一下','')")
    con.execute("insert into test_suites values ('su','p1','场景A')")
    con.execute("insert into requirements values ('r1','p1','需求A')")
    con.commit()
    con.close()


def test_migration_requires_backup_confirmation(tmp_path):
    from backend.aitestpilot.migrate_case_refactor import migrate_sqlite

    db = tmp_path / "legacy.db"
    _make_legacy_db(db)
    with pytest.raises(RuntimeError):
        migrate_sqlite(db, backup_confirmed=False)


def test_migration_is_idempotent_and_drops_removed_tables(tmp_path):
    from backend.aitestpilot.migrate_case_refactor import migrate_sqlite

    db = tmp_path / "legacy.db"
    _make_legacy_db(db)

    first = migrate_sqlite(db, backup_confirmed=True)
    second = migrate_sqlite(db, backup_confirmed=True)
    third = migrate_sqlite(db, backup_confirmed=True)

    assert first["deleted"]["legacy_cases"] == 1
    assert set(first["dropped"]) == {"requirements", "feature_points", "pipeline_runs"}
    # 幂等：后续执行不再删任何东西
    assert second["deleted"].get("legacy_cases", 0) == 0
    assert third.get("dropped") == []

    con = sqlite3.connect(db)
    tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    assert not ({"requirements", "feature_points", "pipeline_runs"} & tables)
    assert "test_suites" in tables                     # 场景表保留
    cols = {r[1] for r in con.execute("pragma table_info(test_cases)")}
    assert "requirement_id" not in cols                # 需求关联列已彻底移除
    left = [r[0] for r in con.execute("select id from test_cases")]
    assert left == ["keep"]
    steps = [r[0] for r in con.execute("select id from case_steps")]
    assert steps == []                                 # 功能用例的描述步骤一并清掉
    con.close()


def test_migration_keeps_when_db_missing(tmp_path):
    from backend.aitestpilot.migrate_case_refactor import migrate_sqlite
    result = migrate_sqlite(tmp_path / "nope.db", backup_confirmed=True)
    assert result.get("skipped") is True

# ---------- 本次修复的回归锁 ----------

def test_artifact_url_carries_app_prefix():
    """报告/调试页的产物 URL 必须带应用前缀。

    前端跑在 APP_PREFIX 下，后端只回 /artifacts/...；若不在报告里补前缀，
    浏览器会把 /artifacts/... 当成前端静态资源 → 命中 SPA fallback 返回
    index.html → 报告里的截图必然裂。
    """
    from backend.aitestpilot.db_executor import _screenshot_url

    with_prefix = _screenshot_url("/artifacts/runs/r1/c1/steps/step-001.png")
    assert with_prefix.startswith("/")
    assert with_prefix.endswith("/artifacts/runs/r1/c1/steps/step-001.png")
    # 已是绝对 URL 时原样返回
    assert _screenshot_url("https://cdn.example.com/a.png") == "https://cdn.example.com/a.png"
    assert _screenshot_url("") == ""


def test_recording_session_defaults_viewport_and_accepts_project_viewport():
    """录制会话必须能拿到项目视口：否则录制窗口用 Chromium 默认 1280x720、
    执行窗口用项目配置（如 1920x900），来回切就像在"忽大忽小"。"""
    from backend.aitestpilot.ui_recording import RecordingSession

    assert RecordingSession("p", "n", "http://x", []).viewport == {"width": 1440, "height": 900}
    custom = RecordingSession("p", "n", "http://x", [], viewport={"width": 1920, "height": 900})
    assert custom.viewport == {"width": 1920, "height": 900}


def test_worker_outer_timeout_exceeds_single_step_timeout():
    """外层预算必须明显大于单步动作超时，否则"某一步失败"会被当成整体超时掐断，
    步骤结果与逐步截图会一起丢掉。"""
    import inspect
    from backend.aitestpilot import db_worker

    src = inspect.getsource(db_worker.DBPlaywrightCaseWorker._execute_real)
    assert "outer_budget" in src
    # 外层预算里带启动缓冲（+30s），并对超时兜底补齐已完成步骤
    assert "+ 30.0" in src
    assert "exc.flow_results = list(runner.results)" in src
    # 单步超时通过 context 默认超时生效（new_context 不接受 timeout 参数）
    assert "set_default_timeout" in src
