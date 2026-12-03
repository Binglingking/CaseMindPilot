"""M4-3 回归：报告生成顺序与数据驱动内容。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest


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


def _seed_report_data(factory):
    from backend.db.models_atp import Bug, BugCluster, TestRun

    async def seed():
        async with factory() as session:
            session.add(TestRun(
                id="r1", project_id="p1", name="报告验收", status="FAILED",
                case_ids_json='["c1", "c2"]', env_json="{}",
                summary_json=json.dumps({
                    "total": 2, "passed": 1, "failed": 1, "skipped": 0, "pass_rate": 50,
                    "root_cause": {"category": "code_bug", "confidence": 0.87, "fix_suggestion": "检查订单创建事务"},
                }),
                created_at="2026-09-21T00:00:00Z",
            ))
            session.add(Bug(id="b-open", project_id="p1", title="订单失败", status="OPEN", description="500"))
            session.add(Bug(id="b-closed", project_id="p1", title="旧缺陷", status="CLOSED", description="已解决"))
            session.add(BugCluster(
                id="cl1", project_id="p1", cluster_key="order", bug_ids_json='["b-open", "b-closed"]',
                root_cause_summary="订单服务异常", severity="MAJOR", status="OPEN",
            ))
            await session.commit()
    asyncio.run(seed())


def test_generate_report_contains_status_cluster_and_root_cause(atp_session_factory, monkeypatch, tmp_path):
    _seed_report_data(atp_session_factory)
    import backend.aitestpilot.db_executor as executor
    from backend.db.models_atp import Report, TestRun

    monkeypatch.setattr(executor, "REPORT_DIR", tmp_path)
    runner = executor.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_render_pdf", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "_maybe_notify_coverage_drop", lambda *args, **kwargs: asyncio.sleep(0))

    async def make():
        async with atp_session_factory() as session:
            run = await session.get(TestRun, "r1")
            report = await runner._generate_report(session, run, [
                SimpleNamespace(case_id="c1", status="FAILED", duration_ms=10, ai_diagnosis_json=json.dumps({"root_cause": "订单接口 500"})),
                SimpleNamespace(case_id="c2", status="PASSED", duration_ms=5, ai_diagnosis_json="{}"),
            ], [])
            saved = await session.get(Report, report.id)
            return saved
    report = asyncio.run(make())
    metrics = json.loads(report.metrics_json)
    assert metrics["bug_status_distribution"] == {"OPEN": 1, "CLOSED": 1}
    assert metrics["cluster_count"] == 1
    assert metrics["root_cause_category"] == "code_bug"
    html = (tmp_path / f"{report.id}.html").read_text(encoding="utf-8")
    assert "Bug 状态分布" in html
    assert "Bug 聚类摘要" in html
    assert "根因分析" in html
    assert "订单服务异常" in html
    assert "code_bug" in html


def test_execution_runs_cluster_root_before_report(atp_session_factory, monkeypatch, tmp_path):
    """M4-3 核心顺序：聚类 -> 根因 -> 报告，而非旧版先报告。"""
    from backend.db.models_atp import TestCase, TestRun
    import backend.aitestpilot.db_executor as executor
    from backend.aitestpilot.db_worker import WorkerOutcome

    async def seed():
        async with atp_session_factory() as session:
            session.add(TestRun(id="r1", project_id="p1", name="顺序", status="QUEUED", case_ids_json='["c1"]', env_json="{}", execution_mode="smoke", max_retries=0, summary_json="{}", created_at="2026-09-21T00:00:00Z"))
            session.add(TestCase(
                id="c1", project_id="p1", title="失败用例",
                case_id="TC_1", case_type="API", execution_engine="SMOKE",
                # 执行步骤是唯一执行源：没有步骤的用例会被跳过而不是执行
                exec_steps_json=json.dumps({"requests": [
                    {"method": "GET", "path": "/api/health",
                     "expect": {"status": 200}}]}, ensure_ascii=False),
                automation_status="READY"))
            await session.commit()
    asyncio.run(seed())

    order = []
    runner = executor.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: flag in {"enable_atp_bug_clustering", "enable_atp_root_cause"})

    async def fail_smoke(*args, **kwargs):
        return WorkerOutcome(status="FAILED", duration_ms=1, step_results=[], mode="smoke", error="boom")
    async def diagnosis(*args, **kwargs):
        return {"category": "BUG", "root_cause": "boom", "confidence": 0.9}
    async def cluster(*args, **kwargs):
        order.append("cluster")
    async def root(*args, **kwargs):
        order.append("root")
    async def report(*args, **kwargs):
        order.append("report")
        return None
    monkeypatch.setattr(runner, "_execute_smoke", fail_smoke)
    monkeypatch.setattr(runner, "_diagnose_failure", diagnosis)
    monkeypatch.setattr(runner, "_auto_cluster_bugs", cluster)
    monkeypatch.setattr(runner, "_auto_analyze_root_cause", root)
    monkeypatch.setattr(runner, "_generate_report", report)

    asyncio.run(runner.execute_run("r1"))
    assert order == ["cluster", "root", "report"]


def test_pdf_receives_report_context_without_breaking_existing_signature(atp_session_factory, tmp_path):
    """PDF 无中文字体时可降级，传入上下文不影响旧调用路径。"""
    import backend.aitestpilot.db_executor as executor
    runner = executor.DBBackgroundRunner(artifacts_dir=tmp_path)
    run = SimpleNamespace(name="x", summary_json=json.dumps({"total": 0, "passed": 0, "failed": 0, "skipped": 0, "pass_rate": 0}))
    result = runner._render_pdf(run, [], [], {}, {"bug_status_distribution": {"OPEN": 1}, "clusters": [], "root_cause": {}})
    assert result is None or isinstance(result, bytes)
