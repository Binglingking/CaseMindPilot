"""M4-2 回归：Bug 复验 run 创建与自动关闭/重开。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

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


def _client():
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_bugs import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _seed(factory, *, status="FIXED", related=None):
    from backend.db.models_atp import Bug, TestCase
    related = related if related is not None else ["c1", "c2"]

    async def seed():
        async with factory() as session:
            for case_id in related:
                session.add(TestCase(id=case_id, project_id="p1", title=case_id, case_id=f"TC_{case_id}", automation_status="READY"))
            session.add(Bug(
                id="b1", project_id="p1", title="下单失败", status=status,
                related_case_ids_json=json.dumps(related),
                evidence_json=json.dumps({"run_id": "failed-run", "screenshots": ["/old.png"]}),
                created_at="2026-09-21T00:00:00Z",
            ))
            await session.commit()
    asyncio.run(seed())


def test_verify_endpoint_creates_linked_run_and_timeline(atp_session_factory, monkeypatch):
    _seed(atp_session_factory)
    import backend.api.atp_routes.routes_bugs as routes

    enqueued = []
    class Runner:
        def enqueue(self, run_id):
            enqueued.append(run_id)
    monkeypatch.setattr(routes, "get_runner", lambda: Runner())

    async def flow():
        async with _client() as client:
            return await client.post("/api/atp/bugs/b1/verify")
    response = asyncio.run(flow())
    assert response.status_code == 200
    data = response.json()
    assert data["case_ids"] == ["c1", "c2"]
    assert enqueued == [data["run_id"]]

    from backend.db.models_atp import BugComment, TestRun
    async def inspect():
        async with atp_session_factory() as session:
            run = await session.get(TestRun, data["run_id"])
            comments = (await session.execute(__import__("sqlalchemy").select(BugComment))).scalars().all()
            return run, comments
    run, comments = asyncio.run(inspect())
    assert run.triggered_by == "bug_verify"
    assert run.parent_run_id == "failed-run"
    assert run.max_retries == 0
    assert comments[0].action == "VERIFY_STARTED"
    assert data["run_id"] in comments[0].content


def test_verify_rejects_bug_without_related_cases(atp_session_factory):
    _seed(atp_session_factory, related=[])
    async def flow():
        async with _client() as client:
            return await client.post("/api/atp/bugs/b1/verify")
    response = asyncio.run(flow())
    assert response.status_code == 400
    assert "关联用例" in response.json()["detail"]


def _verification_run(run_id="verify-run"):
    return SimpleNamespace(id=run_id, project_id="p1", triggered_by="bug_verify")


def test_reconcile_passed_verification_closes_bug(atp_session_factory, tmp_path):
    _seed(atp_session_factory)
    from backend.aitestpilot.db_executor import DBBackgroundRunner
    from backend.db.models_atp import Bug, BugComment

    async def marker():
        from backend.db import Repository
        async with atp_session_factory() as session:
            await Repository("bug_comments", session).create({
                "id": "mark", "bug_id": "b1", "project_id": "p1", "author": "系统",
                "content": "已发起复验运行：verify-run", "action": "VERIFY_STARTED", "created_at": "2026-09-21T00:00:00Z",
            })
            runner = DBBackgroundRunner(artifacts_dir=tmp_path)
            await runner._reconcile_bug_verification(session, _verification_run(), [
                SimpleNamespace(case_id="c1", status="PASSED"),
                SimpleNamespace(case_id="c2", status="PASSED"),
            ])
            bug = await session.get(Bug, "b1")
            comments = (await session.execute(__import__("sqlalchemy").select(BugComment))).scalars().all()
            return bug, comments
    bug, comments = asyncio.run(marker())
    assert bug.status == "CLOSED"
    assert bug.verified_run_id == "verify-run"
    evidence = json.loads(bug.evidence_json)
    assert evidence["last_verification"]["case_statuses"] == {"c1": "PASSED", "c2": "PASSED"}
    assert any(comment.action == "VERIFY_PASSED" for comment in comments)


def test_reconcile_failed_verification_reopens_bug(atp_session_factory, tmp_path):
    _seed(atp_session_factory, status="FIXED")
    from backend.aitestpilot.db_executor import DBBackgroundRunner
    from backend.db.models_atp import Bug, BugComment

    async def verify():
        from backend.db import Repository
        async with atp_session_factory() as session:
            await Repository("bug_comments", session).create({
                "id": "mark", "bug_id": "b1", "project_id": "p1", "author": "系统",
                "content": "已发起复验运行：verify-run", "action": "VERIFY_STARTED", "created_at": "2026-09-21T00:00:00Z",
            })
            runner = DBBackgroundRunner(artifacts_dir=tmp_path)
            await runner._reconcile_bug_verification(session, _verification_run(), [
                SimpleNamespace(case_id="c1", status="PASSED"),
                SimpleNamespace(case_id="c2", status="FAILED"),
            ])
            bug = await session.get(Bug, "b1")
            comments = (await session.execute(__import__("sqlalchemy").select(BugComment))).scalars().all()
            return bug, comments
    bug, comments = asyncio.run(verify())
    assert bug.status == "REOPENED"
    assert bug.verified_run_id == ""
    assert any(comment.action == "VERIFY_FAILED" for comment in comments)


def test_non_verification_run_does_not_touch_bug(atp_session_factory, tmp_path):
    _seed(atp_session_factory)
    from backend.aitestpilot.db_executor import DBBackgroundRunner
    from backend.db.models_atp import Bug

    async def verify():
        async with atp_session_factory() as session:
            runner = DBBackgroundRunner(artifacts_dir=tmp_path)
            await runner._reconcile_bug_verification(session, SimpleNamespace(id="normal", project_id="p1", triggered_by="manual"), [])
            return await session.get(Bug, "b1")
    assert asyncio.run(verify()).status == "FIXED"
