"""平台融合计划 M2-3 回归：共享登录会话（仅 DOM 侧）。

覆盖：
  - 执行器：凭证只交给登录用例；storage_state 路径与登录用例标记正确传递
  - 凭证安全边界：credentials/login_case_id 绝不落 run.env_json
  - 作用域降级：run 开始清理旧登录态；登录用例不在本次 case_ids 时不注入
  - Worker：execute 接受新参数；CREDENTIALS 进入脚本命名空间（仅登录用例）
"""
from __future__ import annotations

import asyncio
import inspect
import json

import pytest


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


def _seed(factory, *, login_case_id="c-login", case_ids=("c-login", "c-biz"),
          credentials='{"username": "demo", "password": "secret"}'):
    from backend.db.models_atp import ATPProject, TestCase, TestRun

    async def _seed():
        async with factory() as s:
            s.add(ATPProject(
                id="env1", name="p1", project_name="p1", base_url="http://env.local",
                login_case_id=login_case_id, credentials_json=credentials,
            ))
            s.add(TestRun(
                id="r1", project_id="p1", name="共享会话", status="QUEUED",
                case_ids_json=json.dumps(list(case_ids)), execution_mode="full",
                env_json="{}", max_retries=0, summary_json="{}", created_at="2026-01-01",
            ))
            for cid in case_ids:
                # 脚本实体已下线：执行源是用例自带的执行步骤
                s.add(TestCase(
                    id=cid, project_id="p1", title=f"用例 {cid}",
                    case_type="WEB", execution_engine="DOM",
                    automation_status="READY",
                    exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                    exec_source="RECORDED",
                ))
            await s.commit()
    asyncio.run(_seed())


def _runner(factory, monkeypatch, tmp_path, captured):
    """执行器 + 捕获每次 worker.execute 的关键字参数。"""
    from backend.aitestpilot.db_executor import DBBackgroundRunner, WorkerOutcome

    runner = DBBackgroundRunner(artifacts_dir=tmp_path)

    def fake_execute(run, case, exec_steps, record_session=False,
                     report_actions=None, **kwargs):
        captured.append({"case_id": getattr(case, "id", ""), **kwargs})
        return WorkerOutcome(
            status="PASSED", duration_ms=10, step_results=[], screenshots=[],
            mode="真实执行",
        )

    monkeypatch.setattr(runner.worker, "execute_steps", fake_execute)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)
    return runner


def _fetch_run(factory):
    from backend.db.models_atp import TestRun

    async def _get():
        async with factory() as s:
            run = await s.get(TestRun, "r1")
            s.expunge(run)
            return run
    return asyncio.run(_get())


def test_executor_marks_login_case_and_passes_credentials(atp_session_factory, monkeypatch, tmp_path):
    """登录用例拿到凭证与登录标记；业务用例复用登录态但不拿凭证。"""
    _seed(atp_session_factory)
    captured: list[dict] = []
    runner = _runner(atp_session_factory, monkeypatch, tmp_path, captured)

    asyncio.run(runner.execute_run("r1"))

    by_case = {c["case_id"]: c for c in captured}
    assert set(by_case) == {"c-login", "c-biz"}
    login = by_case["c-login"]
    assert login["is_login_case"] is True
    assert login["credentials"] == {"username": "demo", "password": "secret"}
    assert login["storage_state_path"].endswith("storage_state.json")

    biz = by_case["c-biz"]
    assert biz["is_login_case"] is False
    assert biz["credentials"] is None
    # 复用同一个 run 级登录态文件
    assert biz["storage_state_path"] == login["storage_state_path"]


def test_credentials_never_land_in_run_env(atp_session_factory, monkeypatch, tmp_path):
    """凭证/登录用例是运行时数据：run.env_json 里不能出现。"""
    _seed(atp_session_factory)
    runner = _runner(atp_session_factory, monkeypatch, tmp_path, [])
    asyncio.run(runner.execute_run("r1"))

    env = json.loads(_fetch_run(atp_session_factory).env_json)
    assert "credentials" not in env
    assert "login_case_id" not in env
    assert env["base_url"] == "http://env.local"


def test_login_case_absent_degrades_without_credentials(atp_session_factory, monkeypatch, tmp_path):
    """登录用例不在本次 case_ids 时：不注入凭证、不标记登录用例（并发 warn）。"""
    _seed(atp_session_factory, case_ids=("c-biz",))
    captured: list[dict] = []
    runner = _runner(atp_session_factory, monkeypatch, tmp_path, captured)

    asyncio.run(runner.execute_run("r1"))

    assert len(captured) == 1
    assert captured[0]["case_id"] == "c-biz"
    assert captured[0]["is_login_case"] is False
    assert captured[0]["credentials"] is None


def test_prepare_storage_state_clears_previous_run(tmp_path, monkeypatch):
    """run 开始时清理上一轮残留登录态——共享会话不跨 run 复用。"""
    import backend.aitestpilot.db_executor as ex

    monkeypatch.setattr(ex, "ARTIFACTS_DIR", tmp_path)
    stale = ex._storage_state_path("r1")
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text('{"cookies": [{"name": "old"}]}', encoding="utf-8")

    path = ex._prepare_storage_state("r1")
    assert path == stale
    assert not stale.exists()


def test_no_login_case_configured_no_path_written(atp_session_factory, monkeypatch, tmp_path):
    """项目未配登录用例：不共享会话（但路径参数照常传入，Worker 侧不读）。"""
    _seed(atp_session_factory, login_case_id="", case_ids=("c-biz",))
    captured: list[dict] = []
    runner = _runner(atp_session_factory, monkeypatch, tmp_path, captured)

    asyncio.run(runner.execute_run("r1"))

    assert captured[0]["is_login_case"] is False
    assert captured[0]["credentials"] is None


# ---------- Worker 侧 ----------

def test_worker_execute_steps_signature_accepts_session_params():
    """执行入口只认用例执行步骤，且保留 M2-3 的登录态/凭证形参。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    params = inspect.signature(DBPlaywrightCaseWorker.execute_steps).parameters
    for name in ("exec_steps", "credentials", "storage_state_path", "is_login_case"):
        assert name in params, f"execute_steps 缺少形参 {name}"
    real = inspect.signature(DBPlaywrightCaseWorker._execute_real).parameters
    for name in ("credentials", "storage_state_path", "is_login_case"):
        assert name in real, f"_execute_real 缺少 M2-3 形参 {name}"
    # 脚本执行入口已随重构移除
    assert not hasattr(DBPlaywrightCaseWorker, "execute")
    assert not hasattr(DBPlaywrightCaseWorker, "_run_script_function")



def test_credentials_reach_flow_runtime_config_only(tmp_path):
    """凭证只经运行时 config 进入声明式执行器，绝不落任何持久化。

    脚本实体已下线：凭证不再通过脚本命名空间注入，而由 flow_runtime 的
    config.credentials 提供（执行步骤用 {{credentials.xxx}} 取值）。
    """
    import inspect as _inspect
    from backend.aitestpilot import db_worker as worker_mod
    from backend.aitestpilot import flow_runtime

    src = _inspect.getsource(worker_mod.DBPlaywrightCaseWorker._execute_real)
    assert '"credentials": dict(credentials or {})' in src
    runner_params = _inspect.signature(flow_runtime.FlowRunner.__init__).parameters
    assert "config" in runner_params
