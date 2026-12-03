"""平台融合 M5-1 回归：页面探索 + 元素库（录制/编排/执行的接地基础）。

覆盖：
  - 候选选择器构建：优先级顺序、只产出 page.locator() 可消费的形式
  - 快照 → 元素库条目：stable_key 页内唯一、无候选元素被剔除
  - 元素库端点：列表过滤、手工新增、编辑、软删除、非法候选 400
  - 项目删除级联包含 ui_pages / ui_elements
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI


# ---------- 纯函数：候选构建 ----------

def test_build_candidates_priority_order():
    from backend.aitestpilot.element_library import build_candidates

    el = {
        "tag": "input", "type": "text", "id": "user", "name": "username",
        "placeholder": "请输入账号", "aria": "账号", "testid": "login-user",
        "role": "", "text": "", "cssPath": "body > form > input",
    }
    candidates = build_candidates(el)
    strategies = [c["strategy"] for c in candidates]
    # data-testid 是最高稳定度，必须排第一
    assert strategies[0] == "data_testid"
    assert candidates[0]["selector"] == '[data-testid="login-user"]'
    assert candidates[0]["stability"] == "highest"
    # 全部候选都必须能被 page.locator() 直接消费
    assert all(c["selector"] for c in candidates)
    assert strategies.index("aria") < strategies.index("css")


def test_build_candidates_dedupes():
    from backend.aitestpilot.element_library import build_candidates

    el = {"tag": "input", "id": "x", "name": "", "placeholder": "", "aria": "",
          "testid": "", "role": "", "text": "", "cssPath": "#x"}
    candidates = build_candidates(el)
    selectors = [c["selector"] for c in candidates]
    assert len(selectors) == len(set(selectors))


def test_build_candidates_empty_when_nothing_locatable():
    from backend.aitestpilot.element_library import build_candidates
    assert build_candidates({"tag": "div"}) == []


# ---------- 快照 → 元素库条目 ----------

def test_elements_from_snapshot_builds_stable_keys():
    from backend.aitestpilot.element_library import elements_from_snapshot

    page = {
        "title": "登录", "url": "http://env/login",
        "elements": [
            {"tag": "input", "type": "text", "name": "username",
             "placeholder": "请输入账号", "aria": "", "testid": "", "id": "",
             "role": "", "text": "", "cssPath": "input"},
            {"tag": "input", "type": "password", "name": "password",
             "placeholder": "请输入密码", "aria": "", "testid": "", "id": "",
             "role": "", "text": "", "cssPath": "input"},
            {"tag": "div", "type": "", "name": "", "placeholder": "", "aria": "",
             "testid": "", "id": "", "role": "", "text": "", "cssPath": ""},
        ],
    }
    items = elements_from_snapshot(page)
    # 第三个元素无任何可定位特征 → 不进元素库
    assert len(items) == 2
    keys = [i["stable_key"] for i in items]
    assert len(keys) == len(set(keys))
    assert items[0]["primary_selector"] == 'input[name="username"]'
    assert items[0]["source"] == "EXPLORED"


def test_elements_from_snapshot_dedupes_stable_key_collision():
    from backend.aitestpilot.element_library import elements_from_snapshot

    page = {"elements": [
        {"tag": "button", "text": "提交", "name": "", "placeholder": "", "aria": "",
         "testid": "", "id": "", "role": "", "cssPath": "button"},
        {"tag": "button", "text": "提交", "name": "", "placeholder": "", "aria": "",
         "testid": "", "id": "", "role": "", "cssPath": "button:nth-of-type(2)"},
    ]}
    items = elements_from_snapshot(page)
    keys = [i["stable_key"] for i in items]
    assert len(keys) == len(set(keys))


def test_slug_keeps_chinese():
    from backend.aitestpilot.element_library import _slug
    assert _slug("提交按钮") == "提交按钮"
    assert _slug("User Login!") == "user-login"
    assert _slug("") == "el"


# ---------- 路由层 ----------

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
    from backend.api.atp_routes.routes_ui_library import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _seed(factory) -> None:
    from backend.db.models_atp import UIPage, UIElement

    async def _seed():
        async with factory() as s:
            s.add(UIPage(id="pg1", project_id="p1", name="登录页",
                         url="http://env/login", element_count=2,
                         created_at="2026-09-21"))
            s.add(UIPage(id="pg2", project_id="p2", name="其它项目页",
                         url="http://other/", created_at="2026-09-21"))
            s.add(UIElement(id="e1", project_id="p1", page_id="pg1",
                            name="账号", stable_key="username",
                            primary_selector='[name="username"]',
                            candidates_json='[{"selector": "[name=\\"username\\"]",'
                                            ' "strategy": "css", "stability": "high"}]',
                            status="ACTIVE", created_at="2026-09-21"))
            s.add(UIElement(id="e2", project_id="p1", page_id="pg1",
                            name="密码", stable_key="password",
                            primary_selector="input[type=password]",
                            status="RETIRED", created_at="2026-09-21"))
            await s.commit()
    asyncio.run(_seed())


def test_list_pages_filters_by_project(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            return await client.get("/api/atp/ui-library/pages", params={"project_id": "p1"})
    resp = asyncio.run(_run())
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == "pg1"


def test_list_elements_filters(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            active = await client.get("/api/atp/ui-library/elements",
                                      params={"project_id": "p1", "status": "ACTIVE"})
            kw = await client.get("/api/atp/ui-library/elements",
                                  params={"project_id": "p1", "keyword": "密码"})
            return active, kw
    active, kw = asyncio.run(_run())
    assert active.json()["total"] == 1
    assert active.json()["items"][0]["id"] == "e1"
    assert kw.json()["total"] == 1
    assert kw.json()["items"][0]["id"] == "e2"


def test_create_element_requires_selector(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            return await client.post("/api/atp/ui-library/elements",
                                     json={"project_id": "p1", "name": "无选择器"})
    resp = asyncio.run(_run())
    assert resp.status_code == 400


def test_create_element_rejects_bad_candidates(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            return await client.post("/api/atp/ui-library/elements",
                                     json={"project_id": "p1", "name": "x",
                                           "candidates": [{"strategy": "css"}]})
    resp = asyncio.run(_run())
    assert resp.status_code == 400


def test_create_element_uses_first_candidate_as_primary(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            return await client.post("/api/atp/ui-library/elements", json={
                "project_id": "p1", "name": "提交按钮",
                "candidates": [{"selector": '[data-testid="submit"]',
                                "strategy": "data_testid", "stability": "highest"}],
            })
    resp = asyncio.run(_run())
    assert resp.status_code == 200
    body = resp.json()
    assert body["primary_selector"] == '[data-testid="submit"]'
    assert body["source"] == "MANUAL"


def test_update_element_and_retire(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            upd = await client.put("/api/atp/ui-library/elements/e1",
                                   json={"name": "账号输入框",
                                         "primary_selector": '[aria-label="账号"]'})
            retired = await client.delete("/api/atp/ui-library/elements/e1")
            return upd, retired
    upd, retired = asyncio.run(_run())
    assert upd.status_code == 200
    assert upd.json()["name"] == "账号输入框"
    assert upd.json()["primary_selector"] == '[aria-label="账号"]'
    assert retired.json()["status"] == "RETIRED"


def test_retire_element_404_for_unknown(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            return await client.delete("/api/atp/ui-library/elements/nope")
    assert asyncio.run(_run()).status_code == 404


def test_explore_requires_project_and_base_url(atp_session_factory):
    _seed(atp_session_factory)

    async def _run():
        async with _client() as client:
            no_project = await client.post("/api/atp/ui-library/explore", json={})
            no_url = await client.post("/api/atp/ui-library/explore",
                                       json={"project_id": "p1"})
            return no_project, no_url
    no_project, no_url = asyncio.run(_run())
    assert no_project.status_code == 400
    assert no_url.status_code == 400
    assert "base_url" in no_url.json()["detail"]


# ---------- 项目删除级联 ----------

def test_ui_library_tables_in_purge_scope():
    from backend.aitestpilot.project_purge import _DIRECT_TABLES
    names = {t[0] for t in _DIRECT_TABLES}
    assert "ui_pages" in names
    assert "ui_elements" in names
