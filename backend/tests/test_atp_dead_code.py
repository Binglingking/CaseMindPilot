"""AITestPilot 修复清单 #14 回归：死代码清理。

覆盖：
  - 导入扫描：aitestpilot/ 全部模块可干净 import（「import 即 ImportError 的死文件」腐化哨兵）
  - 8 个死文件已删除（#14 具名 6 个 + 经确认的传递孤儿 schemas/reports）
  - models_atp：与 *_json 并存的冗余 JSON 裸列已删（零读者，*_json 是唯一存储）
  - 会话回放 flag 接线：enable_atp_session_replay 从 feature flag 传入 worker
    （此前设置页开关后端零消费、录制无条件进行）
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

ATP_DIR = Path(__file__).resolve().parents[1] / "aitestpilot"

DEAD_FILES = (
    "executor.py", "worker.py", "domain.py", "chat.py",
    "visual.py", "store.py", "schemas.py", "reports.py",
)


# ---------- 死文件与导入扫描 ----------

def test_dead_files_removed():
    for name in DEAD_FILES:
        assert not (ATP_DIR / name).exists(), f"死文件复活：{name}"


def test_aitestpilot_modules_import_cleanly():
    """全部模块 import 即成功——防止再次出现 import 即 ImportError 的死文件。"""
    mods = [f"backend.aitestpilot.{f.stem}" for f in sorted(ATP_DIR.glob("*.py"))]
    assert len(mods) >= 10  # 剩余 15 个活模块
    for mod in mods:
        importlib.import_module(mod)


# ---------- JSON 双胞胎裸列 ----------

def test_twin_json_columns_removed():
    """与 *_json 并存的冗余 JSON 裸列已删（无任何读取者，*_json 是唯一存储）。"""
    from backend.db.models_atp import (
        Report,
        TestCase,
        TestResult,
        TestRun,
        VisualBaseline,
    )
    gone = [
        (TestResult, "screenshots"), (TestResult, "visual_diff"), (TestResult, "ai_diagnosis"),
        (VisualBaseline, "mask_regions"),
        (Report, "coverage"), (Report, "metrics"), (Report, "risk_items"), (Report, "coverage_gaps"),
        (TestCase, "tags"),
        (TestRun, "case_ids"), (TestRun, "env"), (TestRun, "summary"), (TestRun, "progress"),
    ]
    for model, attr in gone:
        assert not hasattr(model, attr), f"{model.__tablename__}.{attr} 应已删除（*_json 是唯一存储）"
    # step_results 无 _json 孪生，是结果步骤的唯一存储，保留
    assert hasattr(TestResult, "step_results")


# ---------- 会话回放 flag 接线 ----------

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
    # db_executor 是 from ... import 直绑（#8 固化教训），须同时 patch 它命名空间里的绑定
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def test_worker_accepts_record_session(tmp_path):
    """Worker 契约：execute_steps/_execute_real 接受 record_session（默认 False 不录制）。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    exec_sig = inspect.signature(DBPlaywrightCaseWorker.execute_steps)
    assert "record_session" in exec_sig.parameters
    assert exec_sig.parameters["record_session"].default is False
    real_sig = inspect.signature(DBPlaywrightCaseWorker._execute_real)
    assert real_sig.parameters["record_session"].default is False


def test_worker_simulated_path_never_records(tmp_path):
    """没有执行步骤 → 显式 SKIPPED；无论 record_session 与否不产出回放数据。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto")
    run = SimpleNamespace(id="r1", env_json="{}")
    case = SimpleNamespace(id="c1", title="t", case_type="WEB")
    outcome = worker.execute_steps(run, case, [], record_session=True)
    assert outcome.status == "SKIPPED"
    assert outcome.recording is None
    assert outcome.video_url == "" and outcome.trace_url == ""


def test_session_replay_flag_wired_to_worker(atp_session_factory, monkeypatch, tmp_path):
    """executor 把 enable_atp_session_replay 开关值传给 worker（flag→worker 全链路），
    结果/报告写入只剩 *_json 列（裸列删除后 create 仍可用）。"""
    import json

    from sqlalchemy import select

    import backend.aitestpilot.db_executor as atp_db_executor
    from backend.aitestpilot.db_executor import DBBackgroundRunner, WorkerOutcome
    from backend.db.models_atp import Report, TestCase, TestResult, TestRun

    monkeypatch.setattr(atp_db_executor, "REPORT_DIR", tmp_path)

    async def _seed():
        async with atp_session_factory() as s:
            s.add(TestRun(
                id="r14", project_id="p1", name="t", status="QUEUED",
                case_ids_json='["c14"]', execution_mode="full",
                summary_json="{}", created_at="2026-01-01",
            ))
            # 脚本实体已下线：执行源是用例自带的执行步骤
            s.add(TestCase(
                id="c14", project_id="p1",
                title="用例A", case_type="WEB", execution_engine="DOM",
                automation_status="READY",
                exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                exec_source="RECORDED",
            ))
            await s.commit()
    asyncio.run(_seed())

    runner = DBBackgroundRunner(artifacts_dir=tmp_path)
    captured: dict = {}

    def fake_worker_execute(run, case, exec_steps, record_session=False, report_actions=None, **kwargs):
        captured["record_session"] = record_session
        return WorkerOutcome(
            status="PASSED", duration_ms=10, step_results=[], screenshots=[], mode="真实执行",
        )

    monkeypatch.setattr(runner.worker, "execute_steps", fake_worker_execute)

    def fake_is_enabled(flag_name: str) -> bool:
        captured.setdefault("flags", []).append(flag_name)
        # 只为回放开关返回 True，其余（webhook/自愈等）关闭，避免旁路
        return flag_name == "enable_atp_session_replay"

    monkeypatch.setattr(runner, "_is_enabled", fake_is_enabled)

    asyncio.run(runner.execute_run("r14"))

    assert captured["record_session"] is True
    assert "enable_atp_session_replay" in captured["flags"]

    async def _check():
        async with atp_session_factory() as s:
            results = list((await s.execute(select(TestResult))).scalars())
            runs = list((await s.execute(select(TestRun))).scalars())
            reports = list((await s.execute(select(Report))).scalars())
            return results, runs, reports
    results, runs, reports = asyncio.run(_check())

    assert len(results) == 1
    assert results[0].screenshots_json == "[]"  # *_json 是唯一存储
    assert runs[0].status == "PASSED"
    assert len(reports) == 1  # 报告行建出（裸列删除后 create 正常）
