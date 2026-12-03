"""平台融合计划 M2-5 回归：自愈链路接通（用真实动作轨迹采集指纹）。

覆盖：
  - 轨迹表达式解析（locator / get_by_* / 链式后缀）
  - 从定位表达式构建指纹：主选择器 = 脚本原始表达式（自愈匹配契约核心）
  - 候选选择器可被 page.locator() 消费（自愈 Layer 1 回退依赖）
  - 采集写回：仅成功且非空时写入，不清空既有指纹
  - 端到端契约：_find_fingerprint 能用报错里提取的表达式命中采集结果
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest


# ---------- 轨迹解析 ----------

@pytest.mark.parametrize("raw,expect", [
    ("locator('#submit')", ("locator", "'#submit'", "")),
    ("get_by_placeholder('acc')", ("get_by_placeholder", "'acc'", "")),
    ("locator('#a') #b", ("locator", "'#a'", "#b")),
    ("get_by_role('button').first", ("get_by_role", "'button'", ".first")),
    ('locator("#x").first', ("locator", '"#x"', ".first")),
    ("goto", ("", "", "")),
    ("http://env.local/login", ("", "", "")),
    ("", ("", "", "")),
])
def test_parse_trace_target(raw, expect):
    from backend.aitestpilot.selector_fingerprint import parse_trace_target
    assert parse_trace_target(raw) == expect


# ---------- 假 Page：只支持 locator() 与元素属性读取 ----------

class _FakeElement:
    def __init__(self, attrs, text="", tag="input"):
        self._attrs = attrs
        self._text = text
        self._tag = tag

    async def count(self):
        return 1

    async def evaluate(self, script):
        return self._tag

    async def get_attribute(self, name):
        return self._attrs.get(name, "")

    async def text_content(self):
        return self._text

    @property
    def first(self):
        return self


class _FakeLocator:
    def __init__(self, element=None):
        self._element = element

    async def count(self):
        return 1 if self._element else 0

    @property
    def first(self):
        return self

    async def evaluate(self, script):
        # 元素不存在时（选择器已失效）由 build 抛错路径处理
        if not self._element:
            raise RuntimeError("element not found")
        return await self._element.evaluate(script)

    async def get_attribute(self, name):
        return await self._element.get_attribute(name)

    async def text_content(self):
        return await self._element.text_content()


class _FakePage:
    def __init__(self, elements: dict):
        self._elements = elements
        self.url = "http://env.local/login"

    async def title(self):
        return "登录"

    def locator(self, selector):
        return _FakeLocator(self._elements.get(selector))

    def get_by_placeholder(self, text):
        return _FakeLocator(self._elements.get(f"ph:{text}"))


# ---------- 从定位表达式构建指纹 ----------

def test_build_from_locator_target_keeps_original_selector():
    """匹配契约：primary_selector 必须是脚本原始定位表达式。"""
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder

    page = _FakePage({"ph:请输入账号": _FakeElement({"data-testid": "account-input"})})
    fp = asyncio.run(SelectorFingerprintBuilder().build_from_locator_target(
        page, "get_by_placeholder('请输入账号')",
    ))
    assert fp is not None
    assert fp.primary_selector == "get_by_placeholder('请输入账号')"
    strategies = {c.strategy for c in fp.candidates}
    assert "data_testid" in strategies


def test_build_from_locator_target_candidates_are_locator_consumable():
    """候选选择器必须能被 page.locator() 消费（自愈 Layer 1 用 locator 回退）。"""
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder

    page = _FakePage({"ph:请输入账号": _FakeElement({"data-testid": "acc"}, text="账号")})
    fp = asyncio.run(SelectorFingerprintBuilder().build_from_locator_target(
        page, "get_by_placeholder('请输入账号')",
    ))
    for candidate in fp.candidates:
        assert isinstance(candidate.selector, str) and candidate.selector
        # 不抛异常即视为可消费
        asyncio.run(page.locator(candidate.selector).count())


def test_build_from_locator_target_missing_element_returns_none():
    """元素已不在 DOM（前序步骤关掉的弹窗）：返回 None，不报错。"""
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder

    fp = asyncio.run(SelectorFingerprintBuilder().build_from_locator_target(
        _FakePage({}), "locator('#gone')",
    ))
    assert fp is None


def test_build_from_locator_target_unparseable_returns_none():
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder
    assert asyncio.run(SelectorFingerprintBuilder().build_from_locator_target(
        _FakePage({}), "about:blank",
    )) is None


def test_build_from_element_primary_still_prefers_candidate():
    """原路径语义不变：主选择器仍取候选表首选（不因 M2-5 改动而回归）。

    注意候选表会把「当前选择器」插到首位（既有行为），因此 primary 即当前选择器；
    关键是不变成 M2-5 的「保留原始表达式」模式（那条路径由 prefer_selector=False 承担）。
    """
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder

    page = _FakePage({"#btn": _FakeElement({"data-testid": "submit-btn"})})
    fp = asyncio.run(SelectorFingerprintBuilder().build_from_element(page, "#btn"))
    assert fp.primary_selector == fp.candidates[0].selector
    assert any(c.selector == '[data-testid="submit-btn"]' for c in fp.candidates)


# ---------- Worker 采集 ----------

def test_worker_collect_fingerprints_from_actions(tmp_path):
    """轨迹里的定位表达式 → 指纹 JSON；非定位 detail 被过滤。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto")
    page = _FakePage({"ph:请输入账号": _FakeElement({"data-testid": "acc"})})
    actions = [
        {"t": 10, "action": "goto", "detail": "http://env.local/login"},
        {"t": 20, "action": "fill", "detail": "get_by_placeholder('请输入账号')"},
        {"t": 30, "action": "click", "detail": "locator('#missing')"},
    ]
    raw = asyncio.run(worker._collect_fingerprints(page, actions))
    assert raw, "应采到至少一条指纹"
    fingerprints = json.loads(raw)
    assert len(fingerprints) == 1
    assert fingerprints[0]["primary_selector"] == "get_by_placeholder('请输入账号')"


def test_worker_collect_fingerprints_empty_when_no_targets(tmp_path):
    """无定位表达式的轨迹：返回空串（调用方据此不覆盖既有指纹）。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto")
    raw = asyncio.run(worker._collect_fingerprints(
        _FakePage({}), [{"t": 1, "action": "goto", "detail": "http://x/y"}],
    ))
    assert raw == ""


def test_worker_collect_fingerprints_never_raises(tmp_path):
    """采集尽力而为：坏 page / 坏 actions 也不能抛。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto")

    class _Boom:
        def locator(self, selector):
            raise RuntimeError("boom")

    assert asyncio.run(worker._collect_fingerprints(_Boom(), [
        {"t": 1, "action": "click", "detail": "locator('#x')"},
    ])) == ""
    assert asyncio.run(worker._collect_fingerprints(None, None)) == ""
    assert asyncio.run(worker._collect_fingerprints(_FakePage({}), [])) == ""


def test_worker_outcome_has_fingerprint_field():
    from backend.aitestpilot.db_worker import WorkerOutcome
    outcome = WorkerOutcome(status="PASSED", duration_ms=1, step_results=[])
    assert outcome.selector_fingerprints_json == ""


# ---------- 采集写回与既有指纹保护 ----------

def test_fingerprints_persisted_only_on_pass_and_non_empty(tmp_path, monkeypatch):
    """执行成功且采到指纹 → 写入 test_cases；空指纹不覆盖既有数据。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase, TestCase, TestRun
    import backend.aitestpilot.db_executor as ex
    from backend.aitestpilot.db_worker import WorkerOutcome

    eng = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    monkeypatch.setattr(ex, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())

    existing = '[{"step_index": 1, "primary_selector": "old", "candidates": []}]'

    async def _seed():
        async with factory() as s:
            s.add(TestRun(
                id="r1", project_id="p1", name="采集", status="QUEUED",
                case_ids_json='["c1"]', execution_mode="full",
                env_json="{}", max_retries=0, summary_json="{}", created_at="2026-01-01",
            ))
            s.add(TestCase(
                id="c1", project_id="p1", title="用例",
                automation_status="READY",
                exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                exec_source="RECORDED",
                selector_fingerprints_json=existing,
            ))
            await s.commit()
    asyncio.run(_seed())

    runner = ex.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)

    def _fake_execute(run, case, exec_steps, record_session=False,
                      report_actions=None, **kwargs):
        return WorkerOutcome(
            status="PASSED", duration_ms=5, step_results=[], screenshots=[],
            mode="真实执行",
            selector_fingerprints_json='[{"step_index": 1, "primary_selector": "locator(\'#new\')", "candidates": []}]',
        )

    monkeypatch.setattr(runner.worker, "execute_steps", _fake_execute)
    asyncio.run(runner.execute_run("r1"))

    async def _get():
        async with factory() as s:
            case = await s.get(TestCase, "c1")
            s.expunge(case)
            return case
    case = asyncio.run(_get())
    # 脚本实体已下线：指纹只挂在用例上（自愈读取用例侧数据）
    assert "locator('#new')" in case.selector_fingerprints_json


def test_empty_fingerprints_do_not_overwrite(tmp_path, monkeypatch):
    """未采到指纹（空串）时保留既有指纹，绝不清空。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase, TestCase, TestRun
    import backend.aitestpilot.db_executor as ex
    from backend.aitestpilot.db_worker import WorkerOutcome

    eng = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    monkeypatch.setattr(ex, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())

    existing = '[{"step_index": 1, "primary_selector": "keep-me", "candidates": []}]'

    async def _seed():
        async with factory() as s:
            s.add(TestRun(
                id="r1", project_id="p1", name="采集", status="QUEUED",
                case_ids_json='["c1"]', execution_mode="full",
                env_json="{}", max_retries=0, summary_json="{}", created_at="2026-01-01",
            ))
            s.add(TestCase(
                id="c1", project_id="p1", title="用例",
                automation_status="READY",
                exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                exec_source="RECORDED",
                selector_fingerprints_json=existing,
            ))
            await s.commit()
    asyncio.run(_seed())

    runner = ex.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)
    monkeypatch.setattr(runner.worker, "execute_steps", lambda *a, **kw: WorkerOutcome(
        status="PASSED", duration_ms=5, step_results=[], screenshots=[],
        mode="真实执行", selector_fingerprints_json="",
    ))
    asyncio.run(runner.execute_run("r1"))

    async def _get():
        async with factory() as s:
            case = await s.get(TestCase, "c1")
            s.expunge(case)
            return case
    assert "keep-me" in asyncio.run(_get()).selector_fingerprints_json


# ---------- 端到端匹配契约 ----------

def test_find_fingerprint_matches_extracted_selector():
    """自愈闭环关键：报错文本提取出的选择器能命中按轨迹采集的指纹。"""
    from backend.aitestpilot.selector_fingerprint import (
        SelectorFingerprintBuilder, parse_trace_target,
    )
    from backend.aitestpilot.self_healing import SelfHealingEngine
    import backend.aitestpilot.db_executor as ex

    page = _FakePage({"ph:请输入账号": _FakeElement({"data-testid": "acc"})})
    target = "get_by_placeholder('请输入账号')"
    fp = asyncio.run(SelectorFingerprintBuilder().build_from_locator_target(page, target))
    assert fp is not None

    # 从 Playwright 报错文本提取失效选择器（复用执行器既有实现）
    runner = ex.DBBackgroundRunner.__new__(ex.DBBackgroundRunner)
    error_text = (
        "Locator.fill: Timeout 30000ms exceeded.\n"
        f"Call log:\n  - waiting for {target}\n"
    )
    extracted = runner._extract_failed_selector(error_text)
    assert extracted == target or extracted in target or target in extracted

    # 兜底：即便提取有差异，parse_trace_target 也能把两边归一化到同一实参
    assert parse_trace_target(target)[1] == "'请输入账号'"

    matched = SelfHealingEngine()._find_fingerprint([fp], target)
    assert matched is not None
    assert matched.primary_selector == target

# ---------- 逐页即时采集（覆盖多页流程）----------

def test_capture_target_collects_before_action(tmp_path):
    """动作发生前即采集：元素在场时拿到指纹（旧实现只在结束时采，多页流程采不到）。"""
    from backend.aitestpilot.db_worker import _ActionRecorder
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder

    page = _FakePage({"ph:请输入账号": _FakeElement({"data-testid": "acc"})})
    builder = SelectorFingerprintBuilder()

    async def _on_target(target):
        return await builder.build_from_locator_target(page, target)

    rec = _ActionRecorder(on_target=_on_target)
    asyncio.run(rec.capture_target("get_by_placeholder('请输入账号')"))

    assert len(rec.captured_fingerprints) == 1
    assert rec.captured_fingerprints[0].primary_selector == "get_by_placeholder('请输入账号')"


def test_capture_target_skips_non_locator_and_dedupes(tmp_path):
    """非定位表达式（URL 等）跳过；同一目标只采一次。"""
    from backend.aitestpilot.db_worker import _ActionRecorder

    calls: list[str] = []

    async def _on_target(target):
        calls.append(target)
        return None

    rec = _ActionRecorder(on_target=_on_target)
    for t in ["http://x/login", "goto", "locator('#a')", "locator('#a')", "locator('#b')"]:
        asyncio.run(rec.capture_target(t))

    assert calls == ["locator('#a')", "locator('#b')"], f"实际调用 {calls}"


def test_capture_target_never_raises_when_callback_boom(tmp_path):
    """采集回调抛错不得影响执行。"""
    from backend.aitestpilot.db_worker import _ActionRecorder

    async def _boom(target):
        raise RuntimeError("capture down")

    rec = _ActionRecorder(on_target=_boom)
    asyncio.run(rec.capture_target("locator('#a')"))
    assert rec.captured_fingerprints == []


def test_capture_target_noop_without_callback(tmp_path):
    """未注入回调时静默跳过（保持既有行为不变）。"""
    from backend.aitestpilot.db_worker import _ActionRecorder

    rec = _ActionRecorder()
    asyncio.run(rec.capture_target("locator('#a')"))
    assert rec.captured_fingerprints == []


def test_collect_merges_captured_and_trace(tmp_path):
    """合并两条来源：过程中采集 + 结束时轨迹兜底，且不重复。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto")
    # 页面只剩末页元素（模拟执行结束时的真实状态）
    page = _FakePage({"#last": _FakeElement({"data-testid": "last"})})
    builder = SelectorFingerprintBuilder()

    async def _capture(target):
        return await builder.build_from_locator_target(page, target)

    # 过程中采集到「登录页元素」（借用同一 builder 造一份指纹对象）
    captured = []
    login_page = _FakePage({"ph:账号": _FakeElement({"data-testid": "acc"})})

    async def _fake_build(p, target, **kw):
        return await SelectorFingerprintBuilder().build_from_locator_target(login_page, target)

    fp = asyncio.run(_fake_build(page, "get_by_placeholder('账号')"))
    if fp is not None:
        captured.append(fp)

    actions = [{"t": 1, "action": "click", "detail": "locator('#last')"}]
    raw = asyncio.run(worker._collect_fingerprints(page, actions, captured=captured))
    assert raw
    items = json.loads(raw)
    primaries = {i["primary_selector"] for i in items}
    # 过程中的指纹与轨迹兜底的指纹都在结果里
    if captured:
        assert "get_by_placeholder('账号')" in primaries
    assert "locator('#last')" in primaries


def test_collect_without_captured_still_works(tmp_path):
    """向后兼容：不传 captured 时行为与旧版一致。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto")
    page = _FakePage({"ph:请输入账号": _FakeElement({"data-testid": "acc"})})
    raw = asyncio.run(worker._collect_fingerprints(
        page, [{"t": 1, "action": "fill", "detail": "get_by_placeholder('请输入账号')"}],
    ))
    assert raw and len(json.loads(raw)) == 1

# ---------- M2 收尾回归：用例自身声明的引擎优先于 run 级默认 full ----------

def test_resolve_execution_mode_respects_case_engine_smoke():
    """SMOKE 用例在默认 full 的 run 下必须走 smoke——否则会用 Python 语义
    解释 JSON 规格而假失败（复验/回归 run 默认 full 即踩中）。"""
    from types import SimpleNamespace
    import backend.aitestpilot.db_executor as ex

    runner = ex.DBBackgroundRunner.__new__(ex.DBBackgroundRunner)
    runner.__dict__["_is_enabled"] = lambda flag: False
    run = SimpleNamespace(execution_mode="full", triggered_by="manual")
    case = SimpleNamespace(execution_engine="SMOKE", case_type="API")
    assert runner._resolve_execution_mode(run, case, []) == "smoke"


def test_resolve_execution_mode_respects_run_level_full_for_dom_case():
    from types import SimpleNamespace
    import backend.aitestpilot.db_executor as ex

    runner = ex.DBBackgroundRunner.__new__(ex.DBBackgroundRunner)
    runner.__dict__["_is_enabled"] = lambda flag: False
    run = SimpleNamespace(execution_mode="full", triggered_by="manual")
    case = SimpleNamespace(execution_engine="DOM", case_type="WEB")
    assert runner._resolve_execution_mode(run, case, []) == "full"


def test_resolve_execution_mode_run_level_smoke_still_wins():
    from types import SimpleNamespace
    import backend.aitestpilot.db_executor as ex

    runner = ex.DBBackgroundRunner.__new__(ex.DBBackgroundRunner)
    runner.__dict__["_is_enabled"] = lambda flag: False
    run = SimpleNamespace(execution_mode="smoke", triggered_by="manual")
    case = SimpleNamespace(execution_engine="DOM", case_type="WEB")
    assert runner._resolve_execution_mode(run, case, []) == "smoke"


def test_verify_run_inherits_case_engine_end_to_end(monkeypatch, tmp_path):
    """复验 run（默认 full）遇到 SMOKE 用例应走 smoke 引擎并执行成功。"""
    from backend.db.models_atp import TestCase, TestRun
    import backend.aitestpilot.db_executor as ex
    from backend.aitestpilot.db_worker import WorkerOutcome

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool,
                              connect_args={"check_same_thread": False})
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    monkeypatch.setattr(ex, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())

    async def _seed():
        async with factory() as s:
            s.add(TestRun(id="r1", project_id="p1", name="复验", status="QUEUED",
                          case_ids_json='["c1"]', env_json="{}", execution_mode="full",
                          max_retries=0, summary_json="{}", created_at="2026-01-01",
                          triggered_by="bug_verify"))
            s.add(TestCase(id="c1", project_id="p1", title="API 用例",
                           case_id="TC_1", case_type="API", execution_engine="SMOKE",
                           automation_status="READY",
                           exec_steps_json=json.dumps({"requests": [
                               {"method": "GET", "path": "/api/health",
                                "expect": {"status": 200}}]}, ensure_ascii=False)))
            await s.commit()
    asyncio.run(_seed())

    runner = ex.DBBackgroundRunner(artifacts_dir=tmp_path)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)
    seen = {}

    async def fake_smoke(run, test_case, steps, smoke_script=None, variables=None):
        seen["mode"] = "smoke"
        return WorkerOutcome(status="PASSED", duration_ms=1, step_results=[], mode="smoke")

    monkeypatch.setattr(runner, "_execute_smoke", fake_smoke)
    monkeypatch.setattr(runner.worker, "execute_steps", lambda *a, **kw: WorkerOutcome(
        status="PASSED", duration_ms=1, step_results=[], mode="full"))
    asyncio.run(runner.execute_run("r1"))
    assert seen.get("mode") == "smoke", "复验 run 未按用例引擎选路"

