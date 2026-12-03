"""报告中心名称与 HTML/PDF 产物访问回归。"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient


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


def _app():
    from backend.api.atp_routes.routes_reports import router

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return app


def test_report_name_repairs_mojibake_and_falls_back():
    from backend.aitestpilot.report_utils import report_name, repair_text

    mojibake = "Juice Shop " + "搜索".encode("utf-8").decode("latin1")
    assert repair_text("Juice Shop 搜索") == "Juice Shop 搜索"
    assert repair_text(mojibake) == "Juice Shop 搜索"
    assert report_name("abcdef123456789", "�乱码") == "执行任务 abcdef123456"


def test_report_list_uses_run_name_and_stable_artifact_urls(atp_session_factory):
    from backend.db.models_atp import Report, TestRun

    async def _seed():
        async with atp_session_factory() as session:
            session.add(TestRun(
                id="run-1", project_id="p1", name="Juice Shop 搜索验收",
                status="PASSED", summary_json=json.dumps({"pass_rate": 100}),
            ))
            session.add(Report(
                id="report-1", project_id="p1", run_id="run-1",
                summary="通过", metrics_json="{}",
                html_url="/artifacts/reports/report-1.html",
                pdf_url="/artifacts/reports/report-1.pdf",
            ))
            await session.commit()

    asyncio.run(_seed())

    async def _request():
        async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
            return await client.get("/api/atp/reports", params={"project_id": "p1"})

    response = asyncio.run(_request())
    assert response.status_code == 200
    item = response.json()[0]
    assert item["name"] == "Juice Shop 搜索验收"
    assert item["html_url"] == "/api/atp/reports/report-1/html"
    assert item["pdf_url"] == "/api/atp/reports/report-1/pdf"


def test_report_html_and_pdf_endpoints_return_inline_files(atp_session_factory, monkeypatch, tmp_path):
    from backend.api.atp_routes import routes_reports
    from backend.db.models_atp import Report

    monkeypatch.setattr(routes_reports, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(routes_reports, "FINAL_REPORT_DIR", tmp_path / "final-reports")
    routes_reports.REPORT_DIR.mkdir()
    routes_reports.FINAL_REPORT_DIR.mkdir()
    (routes_reports.REPORT_DIR / "report-1.html").write_text(
        "<!doctype html><meta charset=\"utf-8\"><h1>中文报告</h1>", encoding="utf-8"
    )
    (routes_reports.REPORT_DIR / "report-1.pdf").write_bytes(b"%PDF-1.4 test")

    async def _seed():
        async with atp_session_factory() as session:
            session.add(Report(
                id="report-1", project_id="p1", run_id="run-1",
                html_url="/artifacts/reports/report-1.html",
                pdf_url="/artifacts/reports/report-1.pdf",
            ))
            await session.commit()

    asyncio.run(_seed())

    async def _request():
        async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
            html = await client.get("/api/atp/reports/report-1/html")
            pdf = await client.get("/api/atp/reports/report-1/pdf")
            traversal = await client.get("/api/atp/reports/../report-1/html")
            return html, pdf, traversal

    html, pdf, traversal = asyncio.run(_request())
    assert html.status_code == 200
    assert html.headers["content-type"].startswith("text/html")
    assert "中文报告" in html.text
    assert "inline" in html.headers["content-disposition"]
    assert pdf.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF")
    assert traversal.status_code in (400, 404)
