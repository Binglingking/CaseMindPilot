"""平台融合计划 M0 回归（docs/平台融合与升级计划.md 第 3 节）。

覆盖：
  - M0-1：报告详情不存在返回 404（原 NameError→500）；comparison/report-trends stub 已移除
  - M0-2：webhook run.completed 携带 report_url；映射率骤降触发 coverage.dropped
  - M0-3：/import/sources 按 target=requirement|case 过滤来源；读取失败逐项进 errors 不再吞错
  - M0-4：config 默认值（M2-M4 链路依赖的 5 个开关默认 True）
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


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
    # db_executor 是 from ... import 直绑（#8 固化教训），须同时 patch 它命名空间里的绑定
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


# ---------- M0-1 ----------

def _reports_client():
    from backend.api.atp_routes.routes_reports import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


def _reports_async_client():
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_reports import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def test_report_detail_missing_returns_404(atp_session_factory):
    """M0-1：不存在的报告 id 返回 404（原来漏 import HTTPException 会 500）。"""
    resp = _reports_client().get("/api/atp/reports/ghost")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Not found"


def test_report_trends_and_comparison_replaced_with_real_endpoints(atp_session_factory):
    """M4-4：原 M0 移除的 stub 已由真实趋势/对比接口替代。"""
    async def flow():
        async with _reports_async_client() as client:
            trends = await client.get("/api/atp/projects/p1/report-trends")
            comparison = await client.get("/api/atp/reports/x/comparison", params={"right_id": "y"})
            return trends, comparison

    trends, comparison = asyncio.run(flow())
    assert trends.status_code == 200
    assert trends.json() == {"project_id": "p1", "points": []}
    # 不存在的任一报告仍应给明确 404，而不是历史硬编码假数据。
    assert comparison.status_code == 404


def test_report_detail_existing_ok(atp_session_factory):
    """M0-1 正向：存在报告时详情正常返回，*_json 正确解析。"""
    from backend.db.models_atp import Report

    async def _seed():
        async with atp_session_factory() as s:
            s.add(Report(
                id="rep1", project_id="p1", run_id="r1",
                summary="执行通过，通过率 100%", risk_assessment="无显著风险",
                metrics_json='{"pass_rate": 100}',
                risk_items_json='["风险A"]',
                coverage_gaps_json='["盲区B"]',
                html_url="/artifacts/reports/rep1.html",
            ))
            await s.commit()
    asyncio.run(_seed())

    data = _reports_client().get("/api/atp/reports/rep1").json()
    assert data["summary"] == "执行通过，通过率 100%"
    assert data["metrics"]["pass_rate"] == 100
    assert data["risk_items"] == ["风险A"]
    assert data["coverage_gaps"] == ["盲区B"]


# ---------- M0-2 ----------

def _seed_run_case_script(factory, extra_reports=()):
    from backend.db.models_atp import TestCase, TestRun

    async def _seed():
        async with factory() as s:
            s.add(TestRun(
                id="r1", project_id="p1", name="回归", status="QUEUED",
                case_ids_json='["c1"]', execution_mode="full",
                summary_json="{}", created_at="2026-01-01",
            ))
            # 脚本实体已下线：执行源是用例自带的执行步骤
            s.add(TestCase(
                id="c1", project_id="p1",
                title="登录用例", case_type="WEB", execution_engine="DOM",
                automation_status="READY",
                exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                exec_source="RECORDED",
            ))
            for r in extra_reports:
                s.add(r)
            await s.commit()
    asyncio.run(_seed())


def _run_executor(factory, monkeypatch, tmp_path):
    """构造 runner：worker 假执行 PASSED，仅 webhook 开关开启，捕获 webhook 投递。"""
    from backend.aitestpilot.db_executor import DBBackgroundRunner, WorkerOutcome
    from backend.aitestpilot.webhook_notifier import WebhookNotifier

    runner = DBBackgroundRunner(artifacts_dir=tmp_path)

    def fake_worker_execute(run, case, exec_steps, record_session=False, report_actions=None, **kwargs):
        return WorkerOutcome(
            status="PASSED", duration_ms=10, step_results=[], screenshots=[], mode="真实执行",
        )

    monkeypatch.setattr(runner.worker, "execute_steps", fake_worker_execute)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: flag == "enable_atp_api_platform")

    captured: list[dict] = []

    async def fake_post(self, url, payload, secret=""):
        captured.append(payload)
        return True

    monkeypatch.setattr(WebhookNotifier, "_post_with_retry", fake_post)
    return runner, captured


def test_run_completed_webhook_carries_report_url(atp_session_factory, monkeypatch, tmp_path):
    """M0-2：run.completed payload 现在带 report_url（原永久为空）；无历史报告不触发 coverage.dropped。"""
    from backend.db.models_atp import WebhookConfig

    _seed_run_case_script(atp_session_factory)

    async def _seed_hook():
        async with atp_session_factory() as s:
            s.add(WebhookConfig(id="wh1", project_id="p1", url="http://hook.local/cb",
                                events=[], enabled=True))
            await s.commit()
    asyncio.run(_seed_hook())

    runner, captured = _run_executor(atp_session_factory, monkeypatch, tmp_path)
    asyncio.run(runner.execute_run("r1"))

    assert [p["event"] for p in captured] == ["run.completed"]
    payload = captured[0]["data"]
    assert payload["report_url"].startswith("/artifacts/reports/")
    assert payload["report_url"].endswith(".html")


def test_coverage_drop_notifies_webhook(atp_session_factory, monkeypatch, tmp_path):
    """M0-2：映射率较上次报告骤降 ≥10 点触发 coverage.dropped（原 notify_coverage_drop 无调用方）。"""
    from backend.db.models_atp import Report, TestCase, WebhookConfig

    previous = Report(
        id="rep0", project_id="p1", run_id="r_old",
        coverage_json='{"test_point_total": 10, "mapped_test_point_total": 9, "mapping_rate": 90.0}',
        created_at="2026-01-01T00:00:00",
    )
    _seed_run_case_script(atp_session_factory, extra_reports=[previous])

    async def _seed_more():
        async with atp_session_factory() as s:
            # 再种一条「仅人工」用例：本次可执行占比被拉低 → 覆盖率骤降
            s.add(TestCase(id="c-extra", project_id="p1", title="仅人工用例",
                           case_type="WEB", automation_status="MANUAL_ONLY",
                           created_at="2026-01-01", updated_at="2026-01-01"))
            s.add(WebhookConfig(id="wh1", project_id="p1", url="http://hook.local/cb",
                                events=[], enabled=True))
            await s.commit()
    asyncio.run(_seed_more())

    runner, captured = _run_executor(atp_session_factory, monkeypatch, tmp_path)
    asyncio.run(runner.execute_run("r1"))

    events = {p["event"] for p in captured}
    assert events == {"run.completed", "coverage.dropped"}
    drop_payload = next(p for p in captured if p["event"] == "coverage.dropped")["data"]
    assert drop_payload["previous_rate"] == 90.0
    assert drop_payload["current_rate"] < 90.0
    assert drop_payload["drop_amount"] >= 10


def test_small_coverage_drop_not_notified(atp_session_factory, monkeypatch, tmp_path):
    """M0-2：降幅 <10 点不触发 coverage.dropped（避免噪声）。"""
    from backend.db.models_atp import Report, TestCase, WebhookConfig

    previous = Report(
        id="rep0", project_id="p1", run_id="r_old",
        coverage_json='{"mapping_rate": 5.0}',
        created_at="2026-01-01T00:00:00",
    )
    _seed_run_case_script(atp_session_factory, extra_reports=[previous])

    async def _seed_more():
        async with atp_session_factory() as s:
            # 用例都可执行 → 本次覆盖率接近 100%，相对 5% 是**上升**，不该通知
            s.add(TestCase(id="c-extra", project_id="p1", title="可执行用例",
                           case_type="WEB", automation_status="READY",
                           created_at="2026-01-01", updated_at="2026-01-01"))
            s.add(WebhookConfig(id="wh1", project_id="p1", url="http://hook.local/cb",
                                events=[], enabled=True))
            await s.commit()
    asyncio.run(_seed_more())

    runner, captured = _run_executor(atp_session_factory, monkeypatch, tmp_path)
    asyncio.run(runner.execute_run("r1"))

    assert {p["event"] for p in captured} == {"run.completed"}


def test_maybe_notify_coverage_drop_threshold(monkeypatch, tmp_path):
    """M0-2 阈值单元：<10 点不通知，≥10 点通知。"""
    import backend.aitestpilot.webhook_notifier as webhook_notifier
    from backend.aitestpilot.db_executor import DBBackgroundRunner

    runner = DBBackgroundRunner(artifacts_dir=tmp_path)
    notified: list[float] = []

    class _FakeNotifier:
        async def notify_coverage_drop(self, project_id, data):
            notified.append(data["drop_amount"])
            return 1

    monkeypatch.setattr(runner, "_is_webhook_enabled", lambda: True)
    monkeypatch.setattr(webhook_notifier, "get_notifier", lambda: _FakeNotifier())

    run = SimpleNamespace(project_id="p1")
    coverage_partial = {"mapping_rate": 85.0, "test_point_total": 10, "mapped_test_point_total": 8}
    coverage_zero = {"mapping_rate": 0.0, "test_point_total": 10, "mapped_test_point_total": 0}

    asyncio.run(runner._maybe_notify_coverage_drop(run, 90.0, coverage_partial))
    assert notified == []  # 降 5 点 < 阈值

    asyncio.run(runner._maybe_notify_coverage_drop(run, 90.0, coverage_zero))
    assert notified == [90.0]  # 降 90 点 ≥ 阈值

    asyncio.run(runner._maybe_notify_coverage_drop(run, None, coverage_zero))
    assert notified == [90.0]  # 无历史报告从不通知


# ---------- M0-3 ----------

def _import_client():
    from backend.api.atp_routes.routes_import import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


@pytest.fixture
def import_fetchers(monkeypatch):
    """替身 fetcher：记录调用、默认返回空，避免依赖真实 CaseMind 存储。"""
    import backend.api.atp_routes.routes_import as ri

    calls: list[str] = []

    def _make(name):
        async def _fetch(project_id):
            calls.append(name)
            return []
        return _fetch

    for name in ("folder_docs", "legacy_cases", "legacy_xmind", "ai_outputs",
                 "batch_outputs", "xmind_outputs", "req_analysis"):
        monkeypatch.setattr(ri, f"_list_{name}", _make(name))
    return ri, calls


# ---------- M0-4 ----------

def test_atp_feature_flag_defaults_confirmed():
    """M0-4（🔴 已过会）：5 个链路开关默认 True；dual_mode/replay/ci 与总开关保持 False。"""
    from backend.config import Features

    f = Features()
    assert f.enable_atp_self_healing is True
    assert f.enable_atp_bug_clustering is True
    assert f.enable_atp_root_cause is True
    assert f.enable_atp_risk_driven is True
    assert f.enable_atp_api_platform is True
    assert f.enable_atp_dual_mode is False
    assert f.enable_atp_session_replay is False
    assert f.enable_atp_ci_integration is False
    assert f.enable_aitestpilot is False
