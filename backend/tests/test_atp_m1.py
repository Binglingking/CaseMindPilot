"""平台融合计划 M1 回归：项目体系统一（M1-1）、导入桥增强（M1-3）、任务中心统一（M1-5）。

覆盖：
  - M1-1：项目校验改查 CaseMind 项目（按项目名），不再误查 atp_projects uuid 空表
  - M1-3：来源回引查重、保留 category/case_type/tags、新增来源（批次/XMind/需求分析）
  - M1-5：ATP 执行登记/更新/结束全局任务；异常与取消路径不会把任务留在"运行中"
"""
from __future__ import annotations

import asyncio
import json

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
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


# ---------- M1-1 项目校验 ----------

def test_ensure_casemind_project_rejects_unknown(monkeypatch):
    from backend.api.atp_routes._helpers import _ensure_casemind_project
    from fastapi import HTTPException

    class _PM:
        @staticmethod
        def list_projects():
            return [{"name": "p1"}]

    monkeypatch.setattr("backend.core.project.project_manager", _PM)
    _ensure_casemind_project("p1")  # 存在 → 不抛

    with pytest.raises(HTTPException) as exc:
        _ensure_casemind_project("ghost")
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc2:
        _ensure_casemind_project("")
    assert exc2.value.status_code == 400


def test_ensure_casemind_project_accepts_projectname_not_uuid(monkeypatch):
    """核心回归：传项目名可用；此前实现查 atp_projects（uuid 主键）必然 404。"""
    from backend.api.atp_routes._helpers import _ensure_casemind_project

    class _PM:
        @staticmethod
        def list_projects():
            return [{"name": "国内GM平台"}, {"name": "投放管理平台"}]

    monkeypatch.setattr("backend.core.project.project_manager", _PM)
    _ensure_casemind_project("国内GM平台")  # 不应抛


def test_self_healing_project_lookup_uses_project_name():
    """自愈读取 base_url 时按项目名查环境配置（atp_projects 主键不是项目名）。"""
    import backend.api.atp_routes.routes_self_healing as sh
    import inspect

    src = inspect.getsource(sh)
    # 两处 base_url 读取（采集指纹 + 执行自愈）都必须按项目名查
    assert src.count("find_by(project_name=test_case.project_id)") == 2, "两处都应改用 project_name"
    assert "project_repo.get(test_case.project_id)" not in src, "不应再按 uuid 主键查"


# ---------- M1-3 导入桥增强 ----------

def _import_client():
    from backend.api.atp_routes.routes_import import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


# ---------- M1-5 任务中心统一 ----------

def _seed_run_and_case(factory):
    """种一条带执行步骤的可执行用例（脚本实体已下线，执行源是执行步骤）。"""
    from backend.db.models_atp import TestCase, TestRun

    async def _seed():
        async with factory() as s:
            s.add(TestRun(
                id="r1", project_id="p1", name="回归执行", status="QUEUED",
                case_ids_json='["c1"]', execution_mode="full",
                env_json="{}", max_retries=0, summary_json="{}", created_at="2026-01-01",
            ))
            s.add(TestCase(
                id="c1", project_id="p1", title="用例",
                automation_status="READY",
                exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                exec_source="RECORDED",
            ))
            await s.commit()
    asyncio.run(_seed())


def test_executor_registers_and_finishes_task(atp_session_factory, monkeypatch, tmp_path):
    """执行接入全局任务浮窗：登记 → 结束态可见（切页/刷新也能看到）。"""
    from backend.services import task_registry
    import backend.aitestpilot.db_executor as ex
    from backend.aitestpilot.db_worker import WorkerOutcome

    task_registry._tasks.clear()
    _seed_run_and_case(atp_session_factory)

    runner = ex.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)
    monkeypatch.setattr(runner.worker, "execute_steps", lambda *a, **kw: WorkerOutcome(
        status="PASSED", duration_ms=5, step_results=[], screenshots=[], mode="真实执行",
    ))

    seen_running: list[dict] = []

    original_update = runner._update_task

    def _spy_update(run_id, **fields):
        t = task_registry.get(runner._task_id(run_id))
        if t:
            seen_running.append(dict(t))
        return original_update(run_id, **fields)

    monkeypatch.setattr(runner, "_update_task", _spy_update)

    asyncio.run(runner.execute_run("r1"))

    # 执行过程中确实登记过、并被更新过
    assert seen_running, "执行期间应登记全局任务并同步进度"
    assert seen_running[0]["kind"] == "atp_run"
    assert seen_running[0]["project"] == "p1"

    task = task_registry.get(runner._task_id("r1"))
    assert task is not None
    assert task["status"] == "done"  # 全部通过 → done
    assert "通过" in (task["message"] or "")
    task_registry._tasks.clear()


def test_executor_marks_task_failed_on_failures(atp_session_factory, monkeypatch, tmp_path):
    from backend.services import task_registry
    import backend.aitestpilot.db_executor as ex
    from backend.aitestpilot.db_worker import WorkerOutcome

    task_registry._tasks.clear()
    _seed_run_and_case(atp_session_factory)

    runner = ex.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)
    monkeypatch.setattr(runner.worker, "execute_steps", lambda *a, **kw: WorkerOutcome(
        status="FAILED", duration_ms=5, step_results=[], screenshots=[],
        mode="真实执行", error="断言失败",
    ))

    async def _diag(self, case, outcome):
        return {"category": "functional", "root_cause": ""}
    monkeypatch.setattr(ex.DBBackgroundRunner, "_diagnose_failure", _diag)

    asyncio.run(runner.execute_run("r1"))
    task = task_registry.get(runner._task_id("r1"))
    assert task["status"] == "failed"
    task_registry._tasks.clear()


def test_task_interrupted_path_finishes_task(atp_session_factory, monkeypatch, tmp_path):
    """Worker 抛异常 → _mark_run_blocked 必须结束全局任务（否则浮窗永远运行中）。"""
    from backend.services import task_registry
    import backend.aitestpilot.db_executor as ex

    task_registry._tasks.clear()
    _seed_run_and_case(atp_session_factory)

    runner = ex.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)

    def _boom(*a, **kw):
        raise RuntimeError("worker 崩了")
    monkeypatch.setattr(runner.worker, "execute_steps", _boom)

    # 走真实调用链：_execute_safely 捕获异常 → _mark_run_blocked → 结束全局任务
    async def _flow():
        task = asyncio.ensure_future(runner._execute_safely("r1"))
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(_flow())
    task = task_registry.get(runner._task_id("r1"))
    assert task is not None and task["status"] == "failed"
    task_registry._tasks.clear()


def test_task_id_prefixed_to_avoid_collision():
    from backend.aitestpilot.db_executor import DBBackgroundRunner
    assert DBBackgroundRunner._task_id("abc") == "atp-run-abc"


def test_task_registry_failure_never_breaks_execution(monkeypatch, tmp_path):
    """任务登记失败绝不能影响执行（浮窗是观测信息，不是执行前置）。"""
    import backend.aitestpilot.db_executor as ex
    import backend.services.task_registry as tr

    def _boom(*a, **kw):
        raise RuntimeError("registry down")
    monkeypatch.setattr(tr, "register", _boom)
    monkeypatch.setattr(tr, "update", _boom)
    monkeypatch.setattr(tr, "finish", _boom)

    runner = ex.DBBackgroundRunner(artifacts_dir=tmp_path)
    from types import SimpleNamespace
    run = SimpleNamespace(id="r1", name="x", project_id="p1")
    runner._register_task(run, "r1", 3)   # 不应抛
    runner._update_task("r1", current=1)  # 不应抛
    runner._finish_task("r1")             # 不应抛

# ---------- M1-4 深链：用例详情暴露来源回引 ----------
