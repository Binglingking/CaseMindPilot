"""M4-4 回归：跨运行终版报告、签署、趋势与对比。"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI


@pytest.fixture
def atp_session_factory(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    import backend.aitestpilot.db_executor as executor
    monkeypatch.setattr(executor, "async_session_factory", factory)

    async def create_all():
        async with engine.begin() as connection:
            await connection.run_sync(ATPBase.metadata.create_all)
    asyncio.run(create_all())
    return factory


@pytest.fixture(autouse=True)
def final_artifacts(monkeypatch, tmp_path):
    import backend.api.atp_routes.routes_reports as routes
    monkeypatch.setattr(routes, "FINAL_REPORT_DIR", tmp_path)
    from backend.services import task_registry
    task_registry._tasks.clear()
    yield tmp_path
    task_registry._tasks.clear()


def _client():
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_reports import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _seed(factory):
    from backend.db.models_atp import Bug, Report, TestRun

    async def seed():
        async with factory() as session:
            session.add(TestRun(id="r1", project_id="p1", name="第一轮", status="FAILED", summary_json=json.dumps({"total": 10, "passed": 7, "failed": 3, "skipped": 0, "pass_rate": 70}), created_at="2026-09-20T10:00:00Z"))
            session.add(TestRun(id="r2", project_id="p1", name="第二轮", status="PASSED", summary_json=json.dumps({"total": 12, "passed": 11, "failed": 1, "skipped": 0, "pass_rate": 91.67}), created_at="2026-09-21T10:00:00Z"))
            session.add(Report(id="rep1", project_id="p1", run_id="r1", summary="r1", metrics_json=json.dumps({"pass_rate": 70, "failed_count": 3, "bug_count": 2, "mapping_rate": 60, "skipped_count": 0}), coverage_json=json.dumps({"mapping_rate": 60, "mapped_test_point_total": 6, "test_point_total": 10}), created_at="2026-09-20T10:01:00Z"))
            session.add(Report(id="rep2", project_id="p1", run_id="r2", summary="r2", metrics_json=json.dumps({"pass_rate": 91.67, "failed_count": 1, "bug_count": 2, "mapping_rate": 80, "skipped_count": 0}), coverage_json=json.dumps({"mapping_rate": 80, "mapped_test_point_total": 8, "test_point_total": 10}), created_at="2026-09-21T10:01:00Z"))
            session.add(Bug(id="b1", project_id="p1", title="未关闭", status="OPEN"))
            session.add(Bug(id="b2", project_id="p1", title="已关闭", status="CLOSED"))
            await session.commit()
    asyncio.run(seed())


def test_generate_final_report_aggregates_runs_and_writes_html(atp_session_factory, final_artifacts):
    _seed(atp_session_factory)

    async def flow():
        async with _client() as client:
            return await client.get("/api/atp/projects/p1/final-report", params={"version": "v1.0"})
    response = asyncio.run(flow())
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == "v1.0"
    assert data["metrics"]["run_count"] == 2
    assert data["metrics"]["total"] == 22
    assert data["metrics"]["passed"] == 18
    assert data["bug_summary"]["status_distribution"] == {"OPEN": 1, "CLOSED": 1}
    assert data["coverage"]["mapping_rate"] == 80
    assert data["conclusion"] == "UNSIGNED"
    assert (final_artifacts / f"{data['id']}.html").exists()
    html = (final_artifacts / f"{data['id']}.html").read_text(encoding="utf-8")
    assert "终版测试报告" in html
    assert "Bug 生命周期" in html


def test_final_report_sign_off_and_list(atp_session_factory):
    _seed(atp_session_factory)

    async def flow():
        async with _client() as client:
            created = await client.get("/api/atp/projects/p1/final-report")
            report_id = created.json()["id"]
            signed = await client.post(f"/api/atp/final-reports/{report_id}/sign-off", json={"conclusion": "CONDITIONAL", "note": "保留一个已知风险", "signed_by": "qa"})
            listed = await client.get("/api/atp/final-reports", params={"project_id": "p1"})
            detail = await client.get(f"/api/atp/final-reports/{report_id}")
            return signed, listed, detail
    signed, listed, detail = asyncio.run(flow())
    assert signed.status_code == 200
    assert signed.json()["conclusion"] == "CONDITIONAL"
    assert signed.json()["signed_by"] == "qa"
    assert len(listed.json()) == 1
    assert detail.json()["signoff_note"] == "保留一个已知风险"


def test_final_report_rejects_no_completed_runs(atp_session_factory):
    async def flow():
        async with _client() as client:
            return await client.get("/api/atp/projects/empty/final-report")
    response = asyncio.run(flow())
    assert response.status_code == 400


def test_trends_and_comparison(atp_session_factory):
    _seed(atp_session_factory)

    async def flow():
        async with _client() as client:
            trends = await client.get("/api/atp/projects/p1/report-trends")
            comparison = await client.get("/api/atp/reports/rep1/comparison", params={"right_id": "rep2"})
            return trends, comparison
    trends, comparison = asyncio.run(flow())
    assert trends.status_code == 200
    assert [point["run_id"] for point in trends.json()["points"]] == ["r1", "r2"]
    assert comparison.status_code == 200
    assert comparison.json()["delta"]["pass_rate"] == pytest.approx(21.67)
    assert comparison.json()["delta"]["failed_count"] == -2


def test_final_report_signoff_validation(atp_session_factory):
    _seed(atp_session_factory)

    async def flow():
        async with _client() as client:
            created = await client.get("/api/atp/projects/p1/final-report")
            return await client.post(f"/api/atp/final-reports/{created.json()['id']}/sign-off", json={"conclusion": "MAYBE"})
    assert asyncio.run(flow()).status_code == 400
