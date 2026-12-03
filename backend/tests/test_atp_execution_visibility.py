"""执行过程可视化 + Base URL 迁入项目管理（用户反馈 2026-09-07）。

两部分（同一轮冒烟反馈）：
  A. 执行过程可视化：AI 执行测试时能看到实际操作（特别是 UI 功能测试）
     - db_worker：page 包装拦截 goto/click/fill/wait 等动作（输入值不落轨迹）、
       locator 链式调用/断言兼容、动作轨迹随结果持久化（失败也带回）
     - db_executor：report_run_actions 实时回写 run.progress_json（只注入 actions 键）；
       smoke 步骤映射动作轨迹；结果行 visual_diff_json 持久化 actions
     - GET /runs/{id}/results 暴露 actions
  B. Base URL 迁入项目管理：新建项目必填 URL（POST /api/projects 写 atp_projects）、
     存量项目卡片可补配（GET /api/projects 附带 base_url/env_configured）

测试技巧沿用 test_atp_m2_2.py：内存 SQLite（StaticPool）须同时 patch
backend.db.engine 与 db_executor 命名空间里的 async_session_factory 直绑。
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest


@pytest.fixture
def atp_factory(monkeypatch):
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
    # db_executor 是 from ... import 直绑，须同时 patch 它命名空间里的绑定
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _seed_run(factory, run_id="r1", case_ids=("c1",), status="QUEUED"):
    from backend.db.models_atp import TestRun

    async def _seed():
        async with factory() as s:
            s.add(TestRun(
                id=run_id, project_id="p1", name="可见性执行",
                case_ids_json=json.dumps(list(case_ids)),
                env_json="{}", execution_mode="full", triggered_by="manual",
                status=status,
                progress_json=json.dumps({"current": 0, "total": 1, "percent": 0,
                                          "message": "正在执行：用例1"}),
                created_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed())


# ---------- A1. page 包装记录动作 ----------

def test_wrap_page_records_dom_actions():
    from backend.aitestpilot.db_worker import _ActionRecorder, _wrap_page

    class FakeLocator:
        def __init__(self):
            self.clicked = False
            self.value = None

        async def click(self):
            self.clicked = True

        async def fill(self, value):
            self.value = value

        async def count(self):
            return 1

    class FakePage:
        def __init__(self):
            self.url = "http://raw"
            self.selectors = []
            self.went = []

        async def goto(self, url):
            self.went.append(url)

        def locator(self, selector):
            self.selectors.append(selector)
            return FakeLocator()

    rec = _ActionRecorder()
    page = FakePage()
    wrapped = _wrap_page(page, rec)

    asyncio.run(wrapped.goto("http://env.local/login"))
    loc = wrapped.locator("#submit")
    asyncio.run(loc.click())
    asyncio.run(loc.fill("demo"))

    assert [a["action"] for a in rec.actions] == ["goto", "click", "fill"]
    assert rec.actions[0]["detail"] == "http://env.local/login"
    # fill 的输入值不落轨迹，只记目标选择器（locator 源）
    assert rec.actions[2]["detail"] == "locator('#submit')"
    # 动作本身真实发生（包装不是 mock，是透传）
    assert loc.clicked is True and loc.value == "demo"
    assert page.went == ["http://env.local/login"]
    # 非拦截属性原样透传
    assert wrapped.url == "http://raw"


def test_wrap_page_locator_chain_and_assertions():
    from backend.aitestpilot.db_worker import _ActionRecorder, _wrap_page

    class FakeLocator:
        async def click(self):
            return "clicked"

        async def to_be_visible(self):
            return True

        def locator(self, selector):
            return FakeLocator()

    class FakePage:
        def locator(self, selector):
            return FakeLocator()

        def get_by_role(self, role, **kwargs):
            return FakeLocator()

    rec = _ActionRecorder()
    page = _wrap_page(FakePage(), rec)

    # 链式：page.get_by_role("button") → locator 透传 + 断言记录
    by_role = page.get_by_role("button")
    assert asyncio.run(by_role.to_be_visible()) is True
    # 链式：page.locator("#a").locator("#b") → 源选择器拼接（链式方法追加实参）
    inner = page.locator("#a").locator("#b")
    asyncio.run(inner.click())

    assert [a["action"] for a in rec.actions] == ["assert", "click"]
    assert rec.actions[1]["detail"] == "locator('#a') #b"


def test_wrap_page_wait_actions():
    from backend.aitestpilot.db_worker import _ActionRecorder, _wrap_page

    class FakePage:
        async def wait_for_timeout(self, ms):
            return None

        async def wait_for_load_state(self, state="load"):
            return None

    rec = _ActionRecorder()
    page = _wrap_page(FakePage(), rec)
    asyncio.run(page.wait_for_timeout(800))
    asyncio.run(page.wait_for_load_state("networkidle"))

    assert [a["action"] for a in rec.actions] == ["wait", "wait"]
    assert rec.actions[0]["detail"] == "800ms"
    assert "networkidle" in rec.actions[1]["detail"]


def test_action_recorder_captures_and_flushes(tmp_path):
    """声明式执行器的观测钩子：动作轨迹记录 + 实时回写都不抛错。"""
    from backend.aitestpilot.db_worker import _ActionRecorder

    published = []

    async def report(actions):
        published.append(list(actions))

    rec = _ActionRecorder(report=report)
    rec.record("click", "#go")
    rec.record("input_text", "#user")
    asyncio.run(rec.flush(force=True))

    assert [a["action"] for a in rec.actions] == ["click", "input_text"]
    assert published and [a["action"] for a in published[0]] == ["click", "input_text"]



# ---------- A2. 真实执行失败也带回动作轨迹 ----------

def test_real_execution_failure_carries_actions(tmp_path, monkeypatch):
    """真实执行失败时把动作轨迹挂到异常上——调用方据此回传「执行到哪一步挂的」。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    class FakeLocator:
        def __init__(self, selector):
            self.selector = selector

        async def click(self):
            raise RuntimeError("Timeout 30000ms exceeded: locator('#btn').click")

    class FakePage:
        def __init__(self):
            self.went = []
            self.context = FakeContext()

        async def goto(self, url):
            self.went.append(url)

        async def screenshot(self, **kwargs):
            return None

        async def wait_for_timeout(self, ms):
            return None

        def locator(self, selector):
            return FakeLocator(selector)

        def on(self, event, handler):
            return None

    class FakeContext:
        def __init__(self):
            self.pages = []

        def on(self, event, handler):
            return None

        # worker 会设默认动作超时（替代外层 wait_for 掐断），替身要跟上
        def set_default_timeout(self, timeout):
            return None

        async def new_page(self):
            page = FakePage()
            self.pages.append(page)
            return page

        async def close(self):
            pass

    class FakeBrowser:
        async def new_context(self, **kwargs):
            return FakeContext()

        async def close(self):
            pass

    class FakeBrowserType:
        # 真实 worker 会传 args（--window-size），替身要跟上签名
        async def launch(self, headless=True, args=None, **kwargs):
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeBrowserType()

    @asynccontextmanager
    async def fake_playwright():
        yield FakePlaywright()

    import playwright.async_api as pw_api
    monkeypatch.setattr(pw_api, "async_playwright", fake_playwright)

    worker = DBPlaywrightCaseWorker(tmp_path, mode="real", timeout_seconds=30)
    run = SimpleNamespace(id="rf1", env_json="{}")
    case = SimpleNamespace(id="c1", title="失败用例", case_type="WEB")
    steps = [
        {"step_no": 1, "action": "open", "value": "http://env.local"},
        {"step_no": 2, "action": "click", "element": {"selector": "#btn"}},
    ]

    # execute_steps 是唯一入口：失败路径把轨迹挂回 atp/actions
    outcome = worker.execute_steps(run, case, steps)
    assert outcome.status == "FAILED"
    assert "Timeout" in outcome.error
    assert [a["action"] for a in outcome.actions] == ["open", "click"]


def test_worker_execute_maps_failure_actions(tmp_path):
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto", timeout_seconds=30)

    error = RuntimeError("Timeout 30000ms exceeded")
    error._atp_actions = [{"t": 1200, "action": "click", "detail": "#btn"}]
    outcome = worker._simulated_outcome(
        SimpleNamespace(id="r", env_json="{}"), SimpleNamespace(id="c", title="t"),
        [], status="FAILED", mode="真实执行", error=str(error),
        actions=getattr(error, "_atp_actions", []),
    )
    assert outcome.actions == [{"t": 1200, "action": "click", "detail": "#btn"}]


# ---------- A3. 实时回写只注入 actions 键 ----------

def test_report_run_actions_merges_progress(atp_factory):
    from backend.aitestpilot.db_executor import report_run_actions

    _seed_run(atp_factory, "r-live")

    async def _flow():
        from backend.db.repository import Repository
        async with atp_factory() as s:
            await Repository("test_runs", s).update("r-live", {
                "status": "RUNNING",
                "progress_json": json.dumps({"current": 0, "total": 2, "percent": 0,
                                             "message": "正在执行：登录成功"}),
            })
    asyncio.run(_flow())

    async def _report():
        await report_run_actions("r-live", [
            {"t": 100, "action": "goto", "detail": "http://env.local/login"},
            {"t": 1500, "action": "click", "detail": "#submit"},
        ])
    asyncio.run(_report())

    rows = _fetch_all(atp_factory)
    progress = json.loads(rows["runs"]["r-live"].progress_json)
    assert progress["message"] == "正在执行：登录成功"     # 其余进度字段不被覆盖
    assert progress["current"] == 0 and progress["total"] == 2
    assert [a["action"] for a in progress["actions"]] == ["goto", "click"]


def test_report_run_actions_silent_on_missing_run(atp_factory):
    from backend.aitestpilot.db_executor import report_run_actions
    # run 不存在 / 空轨迹：静默不抛
    asyncio.run(report_run_actions("ghost", [{"t": 1, "action": "goto", "detail": "x"}]))
    asyncio.run(report_run_actions("", []))


# ---------- A2. executor 持久化动作轨迹到结果行 ----------

def test_executor_persists_actions_to_result(tmp_path, atp_factory, monkeypatch):
    from backend.aitestpilot.db_executor import DBBackgroundRunner, WorkerOutcome
    from backend.db.models_atp import TestCase

    _seed_run(atp_factory, "r-persist")
    # 用例行（execute_run 逐个 get）
    async def _seed_case():
        async with atp_factory() as s:
            s.add(TestCase(id="c1", project_id="p1", case_id="TC_0001",
                           title="登录用例",
                           # 执行步骤是唯一执行源：没有步骤的用例不会进入 worker
                           exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                           automation_status="READY"))
            await s.commit()
    asyncio.run(_seed_case())

    captured = []
    live_progress = []

    # 真实分发是 asyncio.to_thread(self.worker.execute, ...)——fake 必须是同步函数；
    # worker 线程内经 asyncio.run 调 executor 注入的回调（与 _ActionRecorder.flush 同构）
    def fake_execute(run, test_case, exec_steps, record_session=False, report_actions=None, **kwargs):
        captured.append(report_actions)
        if report_actions is not None:
            asyncio.run(report_actions([{"t": 9, "action": "goto", "detail": "http://env.local/live"}]))
            from backend.db.repository import Repository
            async def _read():
                async with atp_factory() as s:
                    row = await Repository("test_runs", s).get("r-persist")
                    return json.loads(row.progress_json)
            live_progress.append(asyncio.run(_read()))
        return WorkerOutcome(
            status="PASSED", duration_ms=10, step_results=[], screenshots=[],
            mode="真实执行",
            actions=[{"t": 1, "action": "goto", "detail": "http://env.local"},
                     {"t": 500, "action": "click", "detail": "#login"}],
        )

    runner = DBBackgroundRunner(tmp_path)

    async def _no_report(session, run, results, bugs):
        return None
    monkeypatch.setattr(runner, "_generate_report", _no_report)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)  # 关掉全部自动化旁路

    monkeypatch.setattr(runner.worker, "execute_steps", fake_execute)

    asyncio.run(runner.execute_run("r-persist-missing"))  # 幂等：run 不存在直接返回
    asyncio.run(runner.execute_run("r-persist"))

    assert captured and captured[0] is not None  # 实时回写回调已注入 worker
    # 实时回写真的进了 run.progress_json（worker → executor 回调 → DB 全链路）
    assert [a["action"] for a in live_progress[0]["actions"]] == ["goto"]
    assert live_progress[0]["actions"][0]["detail"] == "http://env.local/live"
    # 动作轨迹随结果持久化
    results = _fetch_all(atp_factory)["results"]
    payload = json.loads(next(iter(results.values())).visual_diff_json)
    assert [a["action"] for a in payload["actions"]] == ["goto", "click"]


# ---------- A3. smoke 步骤映射动作轨迹 ----------

def test_smoke_actions_mapping():
    from backend.aitestpilot.db_executor import _smoke_actions

    steps = [
        {"step_no": 1, "action": "登录", "status": "PASSED",
         "detail": "POST /api/login → HTTP 200；status==200"},
        {"step_no": 2, "action": "查询", "status": "SKIPPED", "detail": "非结构化步骤"},
    ]
    actions = _smoke_actions(steps)
    assert actions[0] == {"t": 1, "action": "request", "detail": "POST /api/login → HTTP 200；status==200"}
    assert actions[1]["action"] == "skip"


# ---------- A4. 结果端点暴露 actions ----------

def test_run_results_include_actions(atp_factory):
    from fastapi import FastAPI

    from backend.api.atp_routes.routes_runs import router
    from backend.db.models_atp import TestRun, TestResult

    _seed_run(atp_factory, "r-api")
    async def _seed_result():
        async with atp_factory() as s:
            s.add(TestResult(
                id="res1", run_id="r-api", case_id="c1", status="PASSED",
                duration_ms=8, step_results=[], console_logs="",
                screenshots_json="[]",
                visual_diff_json=json.dumps({
                    "worker_mode": "真实执行", "error": "",
                    "actions": [{"t": 100, "action": "goto", "detail": "http://x"}],
                }),
                ai_diagnosis_json="{}", created_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed_result())

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")

    from httpx import ASGITransport, AsyncClient

    async def _flow():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac:
            return await ac.get("/api/atp/runs/r-api/results")

    data = asyncio.run(_flow()).json()
    assert data[0]["actions"] == [{"t": 100, "action": "goto", "detail": "http://x"}]


# ---------- B. Base URL 迁入项目管理 ----------

def test_upsert_atp_base_url_creates_and_updates(atp_factory):
    from backend.api import routes as cm_routes
    from backend.db.models_atp import ATPProject

    cm_routes._upsert_atp_base_url("p-new", " http://p-new.local ")
    rows = [r for r in _fetch_all(atp_factory)["projects"].values() if r.project_name == "p-new"]
    assert len(rows) == 1 and rows[0].base_url == "http://p-new.local"

    # 再写入同一项目名 → 更新而非新增
    cm_routes._upsert_atp_base_url("p-new", "http://changed.local")
    rows = [r for r in _fetch_all(atp_factory)["projects"].values() if r.project_name == "p-new"]
    assert len(rows) == 1 and rows[0].base_url == "http://changed.local"

    # 空 URL 是显式 no-op（存量项目不误建空配置）
    cm_routes._upsert_atp_base_url("p-empty", "   ")
    assert not [r for r in _fetch_all(atp_factory)["projects"].values() if r.project_name == "p-empty"]


def test_attach_atp_env_enriches_project_list(atp_factory):
    from backend.api import routes as cm_routes
    from backend.db.models_atp import ATPProject

    async def _seed():
        async with atp_factory() as s:
            s.add(ATPProject(id="a1", name="p1", project_name="p1",
                             base_url="http://p1.local", created_at="2026-01-01"))
            await s.commit()
    asyncio.run(_seed())

    out = cm_routes._attach_atp_env([{"name": "p1"}, {"name": "p2"}])
    assert out[0]["base_url"] == "http://p1.local"
    assert out[0]["env_configured"] is True
    # 未配置的项目不加键（前端按 falsy 处理，提示补配）
    assert "env_configured" not in out[1]
    # 非字典元素/空列表不炸
    assert cm_routes._attach_atp_env([]) == []


# ---------- 工具 ----------

def _fetch_all(factory):
    """一次取回三类表，返回 {label: {id: row}} 便于断言。"""
    from sqlalchemy import select

    from backend.db.models_atp import ATPProject, TestResult, TestRun

    def _q(model, key):
        async def _q():
            async with factory() as s:
                return {getattr(r, key): r for r in (await s.execute(select(model))).scalars().all()}
        return asyncio.run(_q())

    return {
        "projects": _q(ATPProject, "project_name"),
        "runs": _q(TestRun, "id"),
        "results": _q(TestResult, "id"),
    }
