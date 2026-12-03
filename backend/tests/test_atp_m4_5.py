"""M4-5 回归：回归推荐一键执行与 Bug 生命周期 webhook。"""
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


def _regression_client():
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_regression import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _bug_client():
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_bugs import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def test_regression_execute_creates_queued_run(atp_session_factory, monkeypatch):
    from backend.db.models_atp import TestCase, TestRun
    import backend.api.atp_routes.routes_regression as routes

    async def seed():
        async with atp_session_factory() as session:
            session.add(TestCase(id="c1", project_id="p1", title="回归一", case_id="TC_1"))
            session.add(TestCase(id="c2", project_id="p1", title="回归二", case_id="TC_2"))
            await session.commit()
    asyncio.run(seed())

    enqueued = []
    class Runner:
        def enqueue(self, run_id): enqueued.append(run_id)
    monkeypatch.setattr(routes, "get_runner", lambda: Runner())

    async def flow():
        async with _regression_client() as client:
            return await client.post("/api/atp/regression/execute", json={"project_id": "p1", "case_ids": ["c1", "c2"]})
    response = asyncio.run(flow())
    assert response.status_code == 200
    data = response.json()
    assert enqueued == [data["id"]]

    async def inspect():
        async with atp_session_factory() as session:
            return await session.get(TestRun, data["id"])
    run = asyncio.run(inspect())
    assert run.triggered_by == "regression"
    assert run.trigger_type == "REGRESSION"
    assert json.loads(run.case_ids_json) == ["c1", "c2"]
    assert json.loads(run.env_json) == {}


def test_regression_execute_rejects_missing_or_invalid_cases(atp_session_factory):
    async def flow():
        async with _regression_client() as client:
            empty = await client.post("/api/atp/regression/execute", json={"project_id": "p1", "case_ids": []})
            missing = await client.post("/api/atp/regression/execute", json={"project_id": "p1", "case_ids": ["ghost"]})
            return empty, missing
    empty, missing = asyncio.run(flow())
    assert empty.status_code == 400
    assert missing.status_code == 400


def test_bug_status_update_sends_lifecycle_events(atp_session_factory, monkeypatch):
    from backend.db.models_atp import Bug
    import backend.api.atp_routes.routes_bugs as routes

    async def seed():
        async with atp_session_factory() as session:
            session.add(Bug(id="b1", project_id="p1", title="缺陷", status="OPEN"))
            await session.commit()
    asyncio.run(seed())

    events = []
    class Flags:
        def model_dump(self): return {"enable_aitestpilot": True, "enable_atp_api_platform": True}
    class Notifier:
        async def notify_bug_lifecycle(self, project_id, bug, event):
            events.append((project_id, bug.status, event))
    monkeypatch.setattr("backend.services.feature_store.load_features", lambda: Flags())
    monkeypatch.setattr("backend.aitestpilot.webhook_notifier.get_notifier", lambda: Notifier())

    async def flow():
        async with _bug_client() as client:
            first = await client.patch("/api/atp/bugs/b1", json={"status": "FIXED"})
            second = await client.patch("/api/atp/bugs/b1", json={"status": "VERIFIED"})
            third = await client.patch("/api/atp/bugs/b1", json={"status": "CLOSED"})
            return first, second, third
    responses = asyncio.run(flow())
    assert all(response.status_code == 200 for response in responses)
    assert events == [
        ("p1", "FIXED", "bug.updated"),
        ("p1", "VERIFIED", "bug.updated"),
        ("p1", "VERIFIED", "bug.verified"),
        ("p1", "CLOSED", "bug.updated"),
        ("p1", "CLOSED", "bug.closed"),
    ]


def test_webhook_notifier_builds_bug_closed_payload(monkeypatch):
    from backend.aitestpilot.webhook_notifier import WebhookNotifier

    captured = []
    async def send(project_id, event_type, payload):
        captured.append((project_id, event_type, payload))
        return 1
    notifier = WebhookNotifier()
    monkeypatch.setattr(notifier, "_send_to_matching", send)
    bug = type("Bug", (), {"id": "b1", "title": "x", "status": "CLOSED", "assignee": "qa", "verified_run_id": "r1", "updated_at": "now"})()
    assert asyncio.run(notifier.notify_bug_lifecycle("p1", bug, "bug.closed")) == 1
    assert captured[0][1] == "bug.closed"
    assert captured[0][2]["data"]["verified_run_id"] == "r1"
