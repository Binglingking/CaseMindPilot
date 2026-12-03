"""平台融合 M5-2/3/4 回归：录制 → 结构化步骤 → 编排 → 编译执行。

覆盖：
  - codegen 解析：定位/动作/断言三类语句 → 结构化步骤
  - 接地：元素命中元素库则绑定；未命中标记 unbound，**绝不编造选择器**（红线 3）
  - 校验：非法动作 / 缺元素 / 缺 value / 缺 expected 一律拒绝
  - 编译：步骤 → 确定性 Playwright 脚本（执行端契约 async def test_case(page)）
  - 端点：录制入库、流程 CRUD、编译产出待审核脚本、未接地阻止编译
  - 项目删除级联包含 ui_flows
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI


# ---------- 纯函数：codegen 解析 ----------

CODEGEN = '''
from playwright.sync_api import Page, expect


def test_example(page: Page) -> None:
    page.goto("https://demo.example.com/login")
    page.get_by_placeholder("请输入账号").click()
    page.get_by_placeholder("请输入账号").fill("demo")
    page.get_by_label("密码").fill("secret")
    page.get_by_role("button", name="登录").click()
    expect(page.get_by_text("欢迎回来")).to_be_visible()
    page.locator("#search").fill("订单")
    page.get_by_role("button", name="新建订单").click()
'''


def test_steps_from_codegen_parses_actions():
    from backend.aitestpilot.flow_recipe import steps_from_codegen

    steps = steps_from_codegen(CODEGEN)
    actions = [s["action"] for s in steps]
    assert "goto" in actions
    assert "fill" in actions
    assert "click" in actions
    assert "expect_visible" in actions
    # goto 带上了 URL
    goto = next(s for s in steps if s["action"] == "goto")
    assert goto["value"] == "https://demo.example.com/login"
    # fill 带上了输入值，且元素是定位表达式
    fill = next(s for s in steps if s["action"] == "fill")
    assert fill["value"] == "demo"
    assert "get_by_placeholder" in fill["element"]["selector"]


def test_steps_from_codegen_captures_assertion():
    from backend.aitestpilot.flow_recipe import steps_from_codegen

    steps = steps_from_codegen(CODEGEN)
    visible = next(s for s in steps if s["action"] == "expect_visible")
    assert "get_by_text" in visible["element"]["selector"]
    assert visible["step_no"] >= 1


def test_steps_from_codegen_invalid_code_returns_empty():
    from backend.aitestpilot.flow_recipe import steps_from_codegen
    assert steps_from_codegen("this is not python ((") == []


def test_steps_from_codegen_numbers_sequentially():
    from backend.aitestpilot.flow_recipe import steps_from_codegen
    steps = steps_from_codegen(CODEGEN)
    assert [s["step_no"] for s in steps] == list(range(1, len(steps) + 1))


# ---------- 接地 ----------

ELEMENTS = [
    {"id": "e1", "stable_key": "username", "name": "账号",
     "primary_selector": "input[name=\"username\"]",
     "page_url": "http://env/login",
     "candidates": [{"selector": "get_by_placeholder('请输入账号')"},
                    {"selector": "[placeholder=\"请输入账号\"]"}]},
    {"id": "e2", "stable_key": "create-order", "name": "新建订单",
     "primary_selector": '[data-testid="create-order"]',
     "page_url": "http://env/home", "candidates": []},
]


def test_selector_tokens_cross_notation():
    """同一元素的不同写法要归一到同一批令牌（跨写法匹配的基础）。"""
    from backend.aitestpilot.flow_recipe import selector_tokens

    a = selector_tokens("get_by_test_id('login-btn')")
    b = selector_tokens('[data-testid="login-btn"]')
    assert ("testid", "login-btn") in a
    assert ("testid", "login-btn") in b
    c = selector_tokens('get_by_role("button", name="登录")')
    assert ("role", "button") in c and ("rolename", "登录") in c


def test_bind_matches_by_testid_notation_difference():
    """codegen 的 get_by_test_id 要能命中元素库的 [data-testid] 候选。"""
    from backend.aitestpilot.flow_recipe import bind_steps_to_library

    steps = [{"step_no": 1, "action": "click",
              "element": {"selector": "get_by_test_id('create-order')", "stable_key": ""}}]
    bound, warnings = bind_steps_to_library(steps, ELEMENTS)
    assert bound[0]["element"]["stable_key"] == "create-order"
    assert not warnings


def test_bind_matches_placeholder_notation_difference():
    from backend.aitestpilot.flow_recipe import bind_steps_to_library

    steps = [{"step_no": 1, "action": "fill", "value": "demo",
              "element": {"selector": "get_by_placeholder('请输入账号')", "stable_key": ""}}]
    bound, warnings = bind_steps_to_library(steps, ELEMENTS)
    assert bound[0]["element"]["stable_key"] == "username"


def test_goto_is_not_bound_to_element():
    """非元素动作不得被误绑到同名元素上（goto 的 URL 文本不是元素）。"""
    from backend.aitestpilot.flow_recipe import bind_steps_to_library

    steps = [{"step_no": 1, "action": "goto", "value": "/username"}]
    bound, _ = bind_steps_to_library(steps, ELEMENTS)
    assert "element" not in bound[0] or not bound[0].get("element")


def test_bind_steps_matches_element_library():
    from backend.aitestpilot.flow_recipe import bind_steps_to_library, steps_from_codegen

    steps = steps_from_codegen(CODEGEN)
    bound, warnings = bind_steps_to_library(steps, ELEMENTS)
    # 「请输入账号」的 fill 步骤应接地到 username 元素
    fill = next(s for s in bound if s["action"] == "fill" and s.get("value") == "demo")
    assert fill["element"]["stable_key"] == "username"
    assert fill["element"]["element_id"] == "e1"


def test_bind_steps_marks_unbound_without_inventing_selector():
    from backend.aitestpilot.flow_recipe import bind_steps_to_library, steps_from_codegen

    steps = steps_from_codegen(CODEGEN)
    bound, warnings = bind_steps_to_library(steps, ELEMENTS)
    # 密码框不在元素库中 → 保留原表达式并标记 unbound，不得编造
    unbound = [s for s in bound if (s.get("element") or {}).get("unbound")]
    assert unbound, "应有未接地元素"
    for s in unbound:
        assert s["element"]["selector"], "未接地也必须保留原始定位表达式"
    assert any("不在元素库" in w for w in warnings)


# ---------- 步骤校验 ----------

def test_validate_steps_rejects_bad_action():
    from backend.aitestpilot.flow_recipe import validate_steps
    with pytest.raises(ValueError):
        validate_steps([{"action": "explode"}])


def test_validate_steps_requires_element_for_click():
    from backend.aitestpilot.flow_recipe import validate_steps
    with pytest.raises(ValueError):
        validate_steps([{"action": "click"}])


def test_validate_steps_requires_value_for_fill():
    from backend.aitestpilot.flow_recipe import validate_steps
    with pytest.raises(ValueError):
        validate_steps([{"action": "fill", "element": {"selector": "#a"}}])


def test_validate_steps_requires_expected_for_expect_text():
    from backend.aitestpilot.flow_recipe import validate_steps
    with pytest.raises(ValueError):
        validate_steps([{"action": "expect_text",
                         "element": {"selector": "#a"}}])


def test_validate_steps_accepts_stable_key_only():
    """NL 草稿用顶层 stable_key 引用元素——校验层须接受并转成 element 结构。"""
    from backend.aitestpilot.flow_recipe import validate_steps
    steps = validate_steps([{"action": "click", "stable_key": "create-order"}])
    assert steps[0]["element"]["stable_key"] == "create-order"


def test_validate_steps_empty_rejected():
    from backend.aitestpilot.flow_recipe import validate_steps
    with pytest.raises(ValueError):
        validate_steps([])


# ---------- 编译 ----------

# ---------- 录制 → 用例执行步骤（原「流程 + 编译」链路的后继）----------

@pytest.fixture
def atp_session_factory(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    eng = create_async_engine(
        "sqlite+aiosqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _client():
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_ui_flows import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _seed_case(factory, *, case_type: str = "FUNCTIONAL", status: str = "MANUAL_ONLY") -> None:
    from backend.db.models_atp import TestCase

    async def _seed():
        async with factory() as s:
            s.add(TestCase(
                id="c1", project_id="project", case_id="TC_1",
                title="录制目标用例", case_type=case_type,
                execution_engine="SMOKE" if case_type == "API" else "DOM",
                review_status="APPROVED", automation_status=status,
                source="MANUAL", created_at="2026-01-01", updated_at="2026-01-01",
            ))
            await s.commit()
    asyncio.run(_seed())


def _scenario(factory, requests, *, seed=True, case_type="WEB", status="MANUAL_ONLY"):
    """seed + 请求同事件循环（StaticPool 单连接陷阱）。"""
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_ui_flows import router
    from backend.db.models_atp import TestCase

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")

    async def _go():
        if seed:
            await _seed_case_async(factory, case_type=case_type, status=status)
        results = []
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            for method, path, payload in requests:
                resp = await client.request(method, path, json=payload)
                results.append(resp)
            async with factory() as session:
                case = await session.get(TestCase, "c1")
                snapshot = None if case is None else {
                    "automation_status": case.automation_status,
                    "exec_source": case.exec_source,
                    "exec_steps_json": case.exec_steps_json or "",
                }
        return results, snapshot
    return asyncio.run(_go())


async def _seed_case_async(factory, *, case_type: str = "FUNCTIONAL", status: str = "MANUAL_ONLY") -> None:
    from backend.db.models_atp import TestCase

    async with factory() as s:
        s.add(TestCase(
            id="c1", project_id="project", case_id="TC_1",
            title="录制目标用例", case_type=case_type,
            execution_engine="SMOKE" if case_type == "API" else "DOM",
            review_status="APPROVED", automation_status=status,
            source="MANUAL", created_at="2026-01-01", updated_at="2026-01-01",
        ))
        await s.commit()


CODEGEN_ONE_STEP = (
    "from playwright.sync_api import Page\n\n"
    "def test_example(page: Page) -> None:\n"
    "    page.goto('http://x.test/login')\n"
)


def test_record_import_writes_case_exec_steps(atp_session_factory):
    """回退通道：粘贴 codegen 产物 → 直接写进用例执行步骤（READY）。"""
    code = (
        "from playwright.sync_api import Page, expect\n\n"
        "def test_example(page: Page) -> None:\n"
        "    page.goto('http://example.test/login')\n"
        "    page.locator('#user').fill('demo')\n"
        "    page.locator('#go').click()\n"
        "    expect(page.locator('#result')).to_contain_text('完成')\n"
    )
    [resp], snapshot = _scenario(atp_session_factory, [
        ("POST", "/api/atp/ui-flows/record-import",
         {"project_id": "project", "case_id": "c1", "code": code}),
    ])
    assert resp.status_code == 200
    assert resp.json()["case_id"] == "c1"
    assert resp.json()["step_count"] >= 3
    assert snapshot["automation_status"] == "READY"
    assert snapshot["exec_source"] == "RECORDED"
    # codegen 的 goto 是 action_catalog 兼容别名，原样保存；执行时映射为 open
    assert json.loads(snapshot["exec_steps_json"])[0]["action"] in ("open", "goto")


def test_record_import_rejects_empty_code(atp_session_factory):
    [resp], _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/ui-flows/record-import",
         {"project_id": "project", "case_id": "c1", "code": "   "}),
    ])
    assert resp.status_code == 400


def test_record_import_rejects_unparseable(atp_session_factory):
    [resp], _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/ui-flows/record-import",
         {"project_id": "project", "case_id": "c1", "code": "print('not codegen')"}),
    ])
    assert resp.status_code == 400


def test_record_import_requires_case(atp_session_factory):
    [resp], _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/ui-flows/record-import",
         {"project_id": "project", "code": "page.goto('http://x.test')"}),
    ], seed=False)
    assert resp.status_code == 400


def test_record_import_rejects_api_case_and_unknown_case(atp_session_factory):
    results, _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/ui-flows/record-import",
         {"project_id": "project", "case_id": "c1", "code": "page.goto('http://x.test')"}),
    ], case_type="API")
    # API 用例不参与 UI 录制
    assert results[0].status_code == 400
    unknown, _ = _scenario(atp_session_factory, [
        ("POST", "/api/atp/ui-flows/record-import",
         {"project_id": "project", "case_id": "missing", "code": CODEGEN_ONE_STEP}),
    ], seed=False)
    assert unknown[0].status_code == 404


def test_removed_flow_endpoints_are_gone(atp_session_factory):
    """独立「流程」实体与其编译端点已随重构下线。"""
    async def _go():
        from httpx import ASGITransport, AsyncClient
        from backend.api.atp_routes.routes_ui_flows import router
        app = FastAPI()
        app.include_router(router, prefix="/api/atp")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            return [
                await client.get("/api/atp/ui-flows"),
                await client.post("/api/atp/ui-flows", json={"project_id": "project"}),
                await client.post("/api/atp/ui-flows/f1/compile"),
                await client.get("/api/atp/ui-flows/f1"),
            ]
    responses = asyncio.run(_go())
    assert all(r.status_code in (404, 405) for r in responses)


def test_suites_replace_flows_in_purge_scope():
    """项目清理范围：用例集在，废弃的 ui_flows / automation_scripts 不在。"""
    from backend.aitestpilot.project_purge import _DIRECT_TABLES

    tables = {t[0] for t in _DIRECT_TABLES}
    assert "test_suites" in tables
    assert "ui_flows" not in tables
    assert "automation_scripts" not in tables