"""M4-1 回归：Bug 生命周期、详情、状态机与处理记录。"""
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

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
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


def _seed_bug(factory, *, status="OPEN"):
    from backend.db.models_atp import Bug

    async def seed():
        async with factory() as session:
            session.add(Bug(
                id="b1", project_id="p1", title="登录失败", description="按钮点击超时",
                severity="MAJOR", bug_type="FUNCTIONAL", status=status,
                related_case_ids_json=json.dumps(["c1"]),
                evidence_json=json.dumps({"run_id": "r1", "screenshots": ["/artifacts/x.png"]}),
                created_at="2026-09-21T00:00:00Z",
            ))
            await session.commit()
    asyncio.run(seed())


def test_list_and_detail_expose_lifecycle_fields(atp_session_factory):
    _seed_bug(atp_session_factory)

    async def flow():
        async with _client() as client:
            listed = await client.get("/api/atp/bugs", params={"project_id": "p1"})
            detail = await client.get("/api/atp/bugs/b1")
            return listed, detail

    listed, detail = asyncio.run(flow())
    assert listed.status_code == 200
    item = listed.json()[0]
    assert item["status"] == "OPEN"
    assert item["assignee"] == ""
    assert item["verified_run_id"] == ""
    assert detail.status_code == 200
    body = detail.json()
    assert body["related_case_ids"] == ["c1"]
    assert body["evidence"]["screenshots"] == ["/artifacts/x.png"]
    assert body["comments"] == []


def test_happy_lifecycle_writes_timeline(atp_session_factory):
    _seed_bug(atp_session_factory)

    async def flow():
        async with _client() as client:
            fixed = await client.patch("/api/atp/bugs/b1", json={
                "status": "FIXED", "assignee": "alice", "author": "alice", "note": "修复登录按钮定位",
            })
            verified = await client.patch("/api/atp/bugs/b1", json={"status": "VERIFIED", "author": "qa"})
            closed = await client.patch("/api/atp/bugs/b1", json={"status": "CLOSED", "author": "qa"})
            detail = await client.get("/api/atp/bugs/b1")
            return fixed, verified, closed, detail

    fixed, verified, closed, detail = asyncio.run(flow())
    assert fixed.status_code == 200
    assert fixed.json()["assignee"] == "alice"
    assert fixed.json()["resolved_at"]
    assert verified.status_code == 200
    assert closed.status_code == 200
    assert closed.json()["status"] == "CLOSED"
    comments = detail.json()["comments"]
    assert len(comments) == 3
    assert comments[0]["content"] == "修复登录按钮定位"
    assert [item["action"] for item in comments] == ["STATUS", "STATUS", "STATUS"]


def test_invalid_transition_rejected(atp_session_factory):
    _seed_bug(atp_session_factory)

    async def flow():
        async with _client() as client:
            return await client.patch("/api/atp/bugs/b1", json={"status": "CLOSED"})

    response = asyncio.run(flow())
    assert response.status_code == 400
    assert "非法状态流转" in response.json()["detail"]


def test_any_status_can_reopen_and_clears_resolution(atp_session_factory):
    _seed_bug(atp_session_factory, status="CLOSED")

    async def flow():
        async with _client() as client:
            return await client.patch("/api/atp/bugs/b1", json={"status": "REOPENED", "note": "复验仍失败"})

    response = asyncio.run(flow())
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "REOPENED"
    assert body["resolved_at"] == ""
    assert body["verified_run_id"] == ""


def test_comment_and_assignee_update(atp_session_factory):
    _seed_bug(atp_session_factory)

    async def flow():
        async with _client() as client:
            assignee = await client.patch("/api/atp/bugs/b1", json={"assignee": "bob"})
            comment = await client.post("/api/atp/bugs/b1/comments", json={"author": "bob", "content": "等待服务端修复"})
            detail = await client.get("/api/atp/bugs/b1")
            return assignee, comment, detail

    assignee, comment, detail = asyncio.run(flow())
    assert assignee.status_code == 200
    assert assignee.json()["assignee"] == "bob"
    assert comment.status_code == 200
    assert comment.json()["action"] == "COMMENT"
    assert detail.json()["comments"][0]["content"] == "等待服务端修复"


def test_missing_bug_returns_404(atp_session_factory):
    async def flow():
        async with _client() as client:
            return await client.get("/api/atp/bugs/missing")
    assert asyncio.run(flow()).status_code == 404
