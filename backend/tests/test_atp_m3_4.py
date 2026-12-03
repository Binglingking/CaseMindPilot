"""M3-4 回归：依赖编排、phase 和跨 Smoke 用例变量上下文。"""
from __future__ import annotations

import asyncio
import json

import pytest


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


def _seed_run(factory, cases, case_ids):
    from backend.db.models_atp import TestCase, TestRun

    async def seed():
        async with factory() as session:
            session.add(TestRun(
                id="r1", project_id="p1", name="M3 编排", status="QUEUED",
                case_ids_json=json.dumps(case_ids), execution_mode="smoke",
                env_json=json.dumps({"base_url": "http://svc"}), max_retries=0,
                summary_json="{}", created_at="2026-01-01",
            ))
            for item in cases:
                session.add(TestCase(
                    id=item["id"], project_id="p1",
                    title=item["id"], case_type="API", execution_engine="SMOKE",
                    phase=item.get("phase", "normal"),
                    depends_on_json=json.dumps(item.get("depends", [])),
                    # 执行步骤是唯一执行源：没有步骤的用例会被跳过而不是执行
                    exec_steps_json=json.dumps({"requests": [
                        {"method": "GET", "path": "/api/health",
                         "expect": {"status": 200}}]}, ensure_ascii=False),
                    automation_status="READY", review_status="APPROVED",
                ))
            await session.commit()
    asyncio.run(seed())


def _runner(factory, monkeypatch, tmp_path):
    import backend.aitestpilot.db_executor as executor

    runner = executor.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda _: False)

    async def no_report(*args, **kwargs):
        return None
    monkeypatch.setattr(runner, "_generate_report", no_report)
    return runner


def _result_statuses(factory):
    from sqlalchemy import select
    from backend.db.models_atp import TestResult

    async def fetch():
        async with factory() as session:
            rows = (await session.execute(select(TestResult))).scalars().all()
            return {row.case_id: row.status for row in rows}
    return asyncio.run(fetch())


def test_topological_order_respects_setup_dependency_and_teardown(atp_session_factory, monkeypatch, tmp_path):
    """乱序提交的 case_ids 要变成 setup -> 依赖链 -> teardown。"""
    cases = [
        {"id": "setup", "phase": "setup"},
        {"id": "login", "depends": ["setup"]},
        {"id": "order", "depends": ["login"]},
        {"id": "teardown", "phase": "teardown"},
    ]
    _seed_run(atp_session_factory, cases, ["teardown", "order", "login", "setup"])
    runner = _runner(atp_session_factory, monkeypatch, tmp_path)
    seen = []

    from backend.aitestpilot.db_worker import WorkerOutcome

    async def fake_smoke(run, test_case, exec_steps, variables=None):
        seen.append(test_case.id)
        return WorkerOutcome(status="PASSED", duration_ms=1, step_results=[], mode="smoke", variables=variables or {})
    monkeypatch.setattr(runner, "_execute_smoke", fake_smoke)

    asyncio.run(runner.execute_run("r1"))
    assert seen == ["setup", "login", "order", "teardown"]
    assert set(_result_statuses(atp_session_factory).values()) == {"PASSED"}


def test_failed_dependency_skips_downstream_and_setup_blocks_group(atp_session_factory, monkeypatch, tmp_path):
    cases = [
        {"id": "setup", "phase": "setup"},
        {"id": "normal", "depends": ["setup"]},
        {"id": "teardown", "phase": "teardown"},
    ]
    _seed_run(atp_session_factory, cases, ["normal", "teardown", "setup"])
    runner = _runner(atp_session_factory, monkeypatch, tmp_path)
    seen = []

    from backend.aitestpilot.db_worker import WorkerOutcome

    async def fake_smoke(run, test_case, exec_steps, variables=None):
        seen.append(test_case.id)
        return WorkerOutcome(
            status="FAILED" if test_case.id == "setup" else "PASSED",
            duration_ms=1, step_results=[], mode="smoke", error="setup failed",
            variables=variables or {},
        )
    monkeypatch.setattr(runner, "_execute_smoke", fake_smoke)

    async def no_diagnosis(*args, **kwargs):
        return {"category": "functional", "root_cause": ""}
    monkeypatch.setattr(runner, "_diagnose_failure", no_diagnosis)

    asyncio.run(runner.execute_run("r1"))
    statuses = _result_statuses(atp_session_factory)
    assert seen == ["setup"]
    assert statuses == {"setup": "FAILED", "normal": "SKIPPED", "teardown": "SKIPPED"}


def test_missing_dependency_is_recorded_as_skipped(atp_session_factory, monkeypatch, tmp_path):
    _seed_run(atp_session_factory, [{"id": "order", "depends": ["missing"]}], ["order"])
    runner = _runner(atp_session_factory, monkeypatch, tmp_path)

    from backend.aitestpilot.db_worker import WorkerOutcome

    async def should_not_run(*args, **kwargs):
        raise AssertionError("缺失依赖的用例不应执行")
    monkeypatch.setattr(runner, "_execute_smoke", should_not_run)

    asyncio.run(runner.execute_run("r1"))
    assert _result_statuses(atp_session_factory) == {"order": "SKIPPED"}


def test_cycle_is_recorded_as_skipped(atp_session_factory, monkeypatch, tmp_path):
    cases = [{"id": "a", "depends": ["b"]}, {"id": "b", "depends": ["a"]}]
    _seed_run(atp_session_factory, cases, ["a", "b"])
    runner = _runner(atp_session_factory, monkeypatch, tmp_path)

    async def should_not_run(*args, **kwargs):
        raise AssertionError("循环依赖的用例不应执行")
    monkeypatch.setattr(runner, "_execute_smoke", should_not_run)

    asyncio.run(runner.execute_run("r1"))
    assert _result_statuses(atp_session_factory) == {"a": "SKIPPED", "b": "SKIPPED"}


def test_smoke_variables_flow_across_cases_and_credentials_remain_runtime_only(atp_session_factory, monkeypatch, tmp_path):
    """第一条 Smoke 捕获 token，第二条能读到；凭证/变量不写入 run.env_json。"""
    cases = [{"id": "login"}, {"id": "business", "depends": ["login"]}]
    _seed_run(atp_session_factory, cases, ["business", "login"])
    runner = _runner(atp_session_factory, monkeypatch, tmp_path)
    seen = []

    from backend.aitestpilot.db_worker import WorkerOutcome

    async def fake_smoke(run, test_case, exec_steps, variables=None):
        seen.append((test_case.id, dict(variables or {})))
        if test_case.id == "login":
            variables["token"] = "captured-token"
        else:
            assert variables["token"] == "captured-token"
        return WorkerOutcome(status="PASSED", duration_ms=1, step_results=[], mode="smoke", variables=variables or {})
    monkeypatch.setattr(runner, "_execute_smoke", fake_smoke)

    asyncio.run(runner.execute_run("r1"))
    assert [item[0] for item in seen] == ["login", "business"]
    assert seen[1][1]["token"] == "captured-token"

    from backend.db.models_atp import TestRun
    async def run_env():
        async with atp_session_factory() as session:
            row = await session.get(TestRun, "r1")
            return json.loads(row.env_json)
    assert "token" not in asyncio.run(run_env())
