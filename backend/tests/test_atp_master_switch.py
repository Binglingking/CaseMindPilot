"""AITestPilot 修复清单 #10 回归：总开关运行时校验 + feature flag 免重启。

覆盖：
  - _require_atp_enabled：总开关关闭 → 业务路由 403（带开启指引），开启 → 放行
  - /atp/features 保持开放（前端靠它读 flag 决定是否展示 ATP 菜单，不能被闸门挡住）
  - _flag_gate：功能 flag 关闭 → 403，开启 → 放行
  - 聚合路由全链路：基础路由带总开关闸门、新功能路由带 flag 闸门
"""
from __future__ import annotations

import asyncio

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

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


@pytest.fixture
def flags(monkeypatch):
    """可切换的 feature flags——模拟运行时翻转开关。"""
    state = {"flags": {}}
    import backend.api.atp_routes._helpers as helpers
    monkeypatch.setattr(helpers, "_load_features", lambda: dict(state["flags"]))
    return state


def _aggregate_client():
    from backend.api.routes_aitestpilot import router
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def test_master_switch_off_blocks_business_routes(atp_session_factory, flags):
    flags["flags"] = {"enable_aitestpilot": False}
    resp = _aggregate_client().get("/api/atp/cases?project_id=p1")
    assert resp.status_code == 403
    assert "enable_aitestpilot" in resp.json()["detail"]


def test_features_endpoint_stays_open(atp_session_factory, flags):
    """/atp/features 是前端读 flag 的入口，总开关关闭也必须可达。"""
    flags["flags"] = {"enable_aitestpilot": False}
    resp = _aggregate_client().get("/api/atp/features")
    assert resp.status_code == 200
    assert isinstance(resp.json(), dict)  # 返回真实 flag 集（不走测试闸门，不受 patch 影响）


def test_master_switch_on_passes(atp_session_factory, flags):
    flags["flags"] = {"enable_aitestpilot": True}
    resp = _aggregate_client().get("/api/atp/cases?project_id=p1")
    assert resp.status_code == 200
    # 用例管理两级视图改造后 GET /cases 返回分页信封（空库 → items 为空）
    assert resp.json()["items"] == []


def test_flag_flip_takes_effect_without_restart(atp_session_factory, flags):
    """运行时翻转 flag 立即生效（此前 import 时求值，必须重启）。"""
    client = _aggregate_client()

    flags["flags"] = {"enable_aitestpilot": True, "enable_atp_risk_driven": False}
    resp = client.get("/api/atp/risk/dashboard?project_id=p1")
    assert resp.status_code == 403
    assert "enable_atp_risk_driven" in resp.json()["detail"]

    # 不重启，翻转 flag
    flags["flags"] = {"enable_aitestpilot": True, "enable_atp_risk_driven": True}
    resp = client.get("/api/atp/risk/dashboard?project_id=p1")
    assert resp.status_code != 403  # 已放行（后续是业务逻辑/数据问题）


def test_master_switch_also_gates_feature_routes(atp_session_factory, flags):
    """总开关关闭时，即使功能 flag 开着也被挡（闸门叠加）。"""
    flags["flags"] = {"enable_aitestpilot": False, "enable_atp_risk_driven": True}
    resp = _aggregate_client().get("/api/atp/risk/dashboard?project_id=p1")
    assert resp.status_code == 403
    assert "enable_aitestpilot" in resp.json()["detail"]
