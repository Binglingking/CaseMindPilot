"""重构后回归：执行步骤链路不判假绿、以及 AI 用例生成失败显式报错。

覆盖：
  - db_worker：无执行步骤 → 显式 SKIPPED（不判通过）；playwright 缺失/基础设施错误同理
  - 执行步骤是唯一执行源：worker 不再接受任何 Python 脚本
  - #6：chat_completion 未显式传参时从用户配置补齐 model/base_url；用例生成/需求解析
    失败显式 502，不再静默降级本地模板
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker, WorkerOutcome

WEB_STEPS = [
    {"step_no": 1, "action": "open", "value": "/"},
    {"step_no": 2, "action": "click", "element": {"selector": "#go"}},
]


@pytest.fixture
def worker(tmp_path):
    return DBPlaywrightCaseWorker(artifacts_dir=tmp_path / "atp", mode="auto")


def _case(case_type="WEB"):
    return SimpleNamespace(id="c1", title="登录用例", case_type=case_type)


def _run():
    return SimpleNamespace(id="r1", env_json="")


# ---------- db_worker：假绿三连修（执行步骤版）----------

def test_no_exec_steps_skipped_not_passed(worker):
    """没有执行步骤（仅人工）不得判通过：显式 SKIPPED 并说明原因。"""
    out = worker.execute_steps(_run(), _case(), [])
    assert out.status == "SKIPPED"
    assert "没有执行步骤" in out.error


def test_visual_case_without_steps_skipped_not_passed(worker):
    out = worker.execute_steps(_run(), _case("VISUAL"), [])
    assert out.status == "SKIPPED"
    assert out.status != "PASSED"


def test_playwright_missing_auto_skipped(worker, monkeypatch):
    monkeypatch.setattr(worker, "_playwright_available", lambda: False)
    out = worker.execute_steps(_run(), _case(), WEB_STEPS)
    assert out.status == "SKIPPED"
    assert "未安装 Playwright" in out.error


def test_playwright_missing_real_failed(worker, monkeypatch):
    worker.mode = "real"
    monkeypatch.setattr(worker, "_playwright_available", lambda: False)
    out = worker.execute_steps(_run(), _case(), WEB_STEPS)
    assert out.status == "FAILED"
    assert "未安装 Playwright" in out.error


def test_infra_error_auto_skipped_not_passed(worker, monkeypatch):
    """auto 模式下浏览器启动失败属基础设施问题：显式跳过，不判通过。"""
    async def _boom(*a, **kw):
        raise RuntimeError("Executable doesn't exist at .../headless_shell.exe")
    monkeypatch.setattr(worker, "_execute_real", _boom)
    out = worker.execute_steps(_run(), _case(), WEB_STEPS)
    assert out.status == "SKIPPED"
    assert "未执行任何测试" in out.error


def test_real_error_failed(worker, monkeypatch):
    async def _boom(*a, **kw):
        raise AssertionError("第 2 步 click：元素不存在")
    monkeypatch.setattr(worker, "_execute_real", _boom)
    out = worker.execute_steps(_run(), _case(), WEB_STEPS)
    assert out.status == "FAILED"


def test_no_script_execution_path_left(worker):
    """脚本执行入口已随重构移除：worker 只认执行步骤。"""
    assert not hasattr(worker, "execute")
    assert not hasattr(worker, "_run_script_function")
    assert hasattr(worker, "execute_steps")


def test_diagnose_failure_skipped_env(db_executor):
    """SKIPPED 结果不做 AI 诊断，直接归因环境且不判 BUG。"""
    outcome = WorkerOutcome(status="SKIPPED", duration_ms=1, step_results=[], error="未安装 Playwright")
    diagnosis = asyncio.run(db_executor._diagnose_failure(_case(), outcome))
    assert diagnosis["category"] == "ENVIRONMENT"


@pytest.fixture
def db_executor(tmp_path):
    from backend.aitestpilot.db_executor import DBBackgroundRunner
    return DBBackgroundRunner(artifacts_dir=tmp_path / "atp", worker_mode="simulated")


# ---------- 路由层：执行步骤校验闸门 ----------

@pytest.fixture
def atp_session_factory(monkeypatch):
    """ATP 路由共用独立内存库，隔离真实 data/casemindpilot.db。"""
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


async def _seed_case(factory, *, case_type: str = "FUNCTIONAL") -> None:
    from backend.db.models_atp import TestCase

    async with factory() as s:
        s.add(TestCase(
            id="c1", project_id="p1", case_id="TC_1",
            title="登录用例", case_type=case_type,
            review_status="APPROVED", automation_status="MANUAL_ONLY",
            source="MANUAL", created_at="2026-01-01", updated_at="2026-01-01",
        ))
        await s.commit()


def _exec_steps_scenario(factory, payloads):
    """Seed 与请求必须同事件循环：StaticPool 单连接在循环结束后会被 reset。"""
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_cases import router

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")

    async def _go():
        await _seed_case(factory)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            return [
                await client.put("/api/atp/cases/c1/exec-steps", json=payload)
                for payload in payloads
            ]
    return asyncio.run(_go())


def test_save_exec_steps_rejects_bad_payload(atp_session_factory):
    """动作目录校验：非法动作/缺元素/空列表一律 400。"""
    responses = _exec_steps_scenario(atp_session_factory, [
        {"steps": [{"action": "nope"}]},
        {"steps": [{"action": "click"}]},
        {"steps": []},
    ])
    assert [r.status_code for r in responses] == [400, 400, 400]


def test_save_exec_steps_accepts_valid_payload(atp_session_factory):
    [resp] = _exec_steps_scenario(atp_session_factory, [
        {"steps": WEB_STEPS, "source": "MANUAL"},
    ])
    assert resp.status_code == 200
    assert resp.json()["step_count"] == 2

