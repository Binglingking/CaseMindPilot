"""AITestPilot 修复清单 #8 回归：run 持久化（启动清理）+ SSE 退出条件。

覆盖：
  - cleanup_interrupted_runs：启动时把遗留 QUEUED/RUNNING 标记 BLOCKED，终态 run 不动
  - SSE：BLOCKED 作为终态会发 finished 事件并退出（此前不在退出集合 → 协程泄漏）
  - SSE：达到最大时长发 TIMEOUT 事件并退出（此前 while True 无退出条件）
  - SSE：run 不存在发 error 事件并退出
"""
from __future__ import annotations

import asyncio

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
    # db_executor 是 from ... import 直绑，patch 引擎模块属性不会改变它命名空间里的引用
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)
    # _auth.py（v1 API Key 验证）同样直绑
    import backend.api.atp_routes._auth as atp_auth
    monkeypatch.setattr(atp_auth, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _seed_run(factory, run_id: str, status: str) -> None:
    from backend.db.models_atp import TestRun

    async def _seed():
        async with factory() as s:
            s.add(TestRun(
                id=run_id, project_id="p1", name="r",
                status=status, created_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed())


# ---------- 启动清理 ----------

def test_cleanup_marks_queued_and_running_blocked(atp_session_factory):
    from backend.aitestpilot.db_executor import cleanup_interrupted_runs

    _seed_run(atp_session_factory, "r-queued", "QUEUED")
    _seed_run(atp_session_factory, "r-running", "RUNNING")
    _seed_run(atp_session_factory, "r-passed", "PASSED")

    interrupted = asyncio.run(cleanup_interrupted_runs())
    assert set(interrupted) == {"r-queued", "r-running"}

    from backend.db.models_atp import TestRun

    async def _check():
        rows = {}
        async with atp_session_factory() as s:
            from sqlalchemy import select
            for r in (await s.execute(select(TestRun))).scalars():
                rows[r.id] = r
        return rows
    rows = asyncio.run(_check())
    assert rows["r-queued"].status == "BLOCKED"
    assert rows["r-running"].status == "BLOCKED"
    assert rows["r-passed"].status == "PASSED"  # 终态不动
    for rid in ("r-queued", "r-running"):
        import json as _json
        progress = _json.loads(rows[rid].progress_json or "{}")
        assert "服务重启" in progress.get("message", "")
        assert rows[rid].finished_at  # 中断时间落库


def test_cleanup_is_idempotent(atp_session_factory):
    from backend.aitestpilot.db_executor import cleanup_interrupted_runs

    _seed_run(atp_session_factory, "r1", "QUEUED")
    assert asyncio.run(cleanup_interrupted_runs()) == ["r1"]
    # 第二次：已无 QUEUED/RUNNING，返回空且不改动
    assert asyncio.run(cleanup_interrupted_runs()) == []


# ---------- SSE 退出条件 ----------

def _runs_client():
    from backend.api.atp_routes.routes_runs import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


def test_sse_blocked_run_finishes(atp_session_factory):
    """run 被（启动清理）标记 BLOCKED 后，SSE 应发 finished 事件并退出——此前永远不退出。"""
    _seed_run(atp_session_factory, "rb", "BLOCKED")
    with _runs_client().stream("GET", "/api/atp/runs/rb/events") as resp:
        lines = [l for l in resp.iter_lines()]
    events = [l for l in lines if l.startswith("data: ")]
    assert any(json_of_finished("rb", "BLOCKED") in e for e in events)


def json_of_finished(run_id: str, status: str) -> str:
    import json
    return json.dumps({"run_id": run_id, "status": status, "finished": True})


def test_sse_progress_and_finished(atp_session_factory):
    """非空 progress 先发进度事件，随后发终态 finished 事件并退出。"""
    import json as _json
    from backend.db.models_atp import TestRun

    async def _seed():
        async with atp_session_factory() as s:
            s.add(TestRun(
                id="rp", project_id="p1", name="r", status="FAILED",
                progress_json=_json.dumps(
                    {"current": 1, "total": 2, "percent": 50, "message": "x"}),
                created_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed())

    with _runs_client().stream("GET", "/api/atp/runs/rp/events") as resp:
        lines = [l for l in resp.iter_lines()]
    events = [l for l in lines if l.startswith("data: ")]
    assert any('"percent": 50' in e for e in events)
    assert any(json_of_finished("rp", "FAILED") in e for e in events)


def test_sse_timeout_event_and_exit(atp_session_factory, monkeypatch):
    """达到最大时长仍未终态 → 发 TIMEOUT 事件并退出（修复清单#8：泄漏协程）。"""
    import backend.api.atp_routes.routes_runs as rr
    monkeypatch.setattr(rr, "_SSE_MAX_SECONDS", -1)  # deadline 已过 → 立即退出

    _seed_run(atp_session_factory, "rt", "RUNNING")  # 永不变终态
    with _runs_client().stream("GET", "/api/atp/runs/rt/events") as resp:
        lines = [l for l in resp.iter_lines()]
    events = [l for l in lines if l.startswith("data: ")]
    assert any('"status": "TIMEOUT"' in e for e in events)


def test_sse_run_not_found_exits(atp_session_factory):
    with _runs_client().stream("GET", "/api/atp/runs/ghost/events") as resp:
        lines = [l for l in resp.iter_lines()]
    events = [l for l in lines if l.startswith("data: ")]
    assert any('"error": "not found"' in e for e in events)


def test_sse_v1_blocked_finishes(atp_session_factory):
    """/api/v1 的 SSE 同样以 BLOCKED 为终态退出（修复清单#8 两处端点都要修）。"""
    from backend.db.models_atp import APIKey, TestRun
    from backend.api.atp_routes._auth import hash_key

    async def _seed():
        async with atp_session_factory() as s:
            s.add(TestRun(id="rv", project_id="p1", name="r", status="BLOCKED", created_at="2026-01-01"))
            s.add(APIKey(
                id="k-id", project_id="p1", key_hash=hash_key("k1"),
                permissions=["read"], enabled=True, created_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed())

    from backend.api.atp_routes.routes_api_v1 import router
    app = FastAPI()
    app.include_router(router, prefix="/api")
    with TestClient(app).stream(
        "GET", "/api/v1/runs/rv/events", headers={"X-API-Key": "k1"},
    ) as resp:
        lines = [l for l in resp.iter_lines()]
    events = [l for l in lines if l.startswith("data: ")]
    assert any(json_of_finished("rv", "BLOCKED") in e for e in events)
