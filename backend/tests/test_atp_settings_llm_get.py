"""GET /api/atp/settings/llm — AI 页面「当前模型」徽标数据源。

覆盖：
  - 无 settings 记录：回退 config.py 默认值（与 core.llm.get_llm_config 解析优先级一致）
  - 有 settings 记录：返回最后一行的 model / base_url / api_key_configured
  - 行内字段为空：逐字段回退默认值
  - 不泄漏 API Key：只返回 api_key_configured 布尔值，响应体不含明文

陷阱：atp 路由同测试多请求必须走 httpx.AsyncClient + ASGITransport 同事件循环
（TestClient 的 portal 循环在请求结束后取消 StaticPool 单连接的 reset，
第二个请求拿到全新空内存库，见 test_atp_case_files.py 文档字符串）。
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI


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


def _client():
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_settings import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def test_get_llm_defaults_when_empty(atp_session_factory):
    from backend.config import settings as app_settings

    async def _flow():
        async with _client() as ac:
            return await ac.get("/api/atp/settings/llm")

    body = asyncio.run(_flow()).json()
    assert body["model"] == app_settings.default_model
    assert body["base_url"] == app_settings.default_openrouter_base
    assert body["api_key_configured"] is False


def test_get_llm_returns_db_row_and_never_leaks_key(atp_session_factory):
    factory = atp_session_factory
    from backend.db.models_atp import Settings

    async def _seed():
        async with factory() as s:
            s.add(Settings(id="s1", base_url="https://example.com/v1",
                           model="test/model-a", api_key_ref="sk-secret"))
            await s.commit()
    asyncio.run(_seed())

    async def _flow():
        async with _client() as ac:
            return await ac.get("/api/atp/settings/llm")

    r = asyncio.run(_flow())
    body = r.json()
    assert body["model"] == "test/model-a"
    assert body["base_url"] == "https://example.com/v1"
    assert body["api_key_configured"] is True
    # 不泄漏明文 Key：字段不存在 + 全响应文本不含 Key
    assert "api_key" not in body
    assert "sk-secret" not in r.text


def test_get_llm_empty_fields_fallback_per_field(atp_session_factory):
    """行存在但 model/base_url 为空 → 逐字段回退默认；ref 非空仍算已配置。"""
    factory = atp_session_factory
    from backend.config import settings as app_settings
    from backend.db.models_atp import Settings

    async def _seed():
        async with factory() as s:
            s.add(Settings(id="s2", base_url="", model="", api_key_ref="${env:K}"))
            await s.commit()
    asyncio.run(_seed())

    async def _flow():
        async with _client() as ac:
            return await ac.get("/api/atp/settings/llm")

    body = asyncio.run(_flow()).json()
    assert body["model"] == app_settings.default_model
    assert body["base_url"] == app_settings.default_openrouter_base
    assert body["api_key_configured"] is True
