"""红线 1 回归（2026-09-21 调研结论）：自愈不得静默改写主定位器。

业界失败模式（mask drift）：自愈把测试悄悄修到错误元素上，于是继续绿灯，
但校验的已经是错的东西。本文件固化修复后的契约：

  - 自愈后 primary_selector 仍是脚本原始表达式（_find_fingerprint 继续可命中）
  - 自愈建议只进 candidates，并在指纹上打 pending_review / healed_from / healed_to
  - 人工确认（accept）后才允许提升主定位器；拒绝则丢弃建议
  - 脚本代码的自愈修补只在内存生效，不落库（不绕过 M2-4 审核闸门）
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI


# ---------- 引擎层：只写候选 + 待确认 ----------

def test_heal_does_not_overwrite_primary_selector():
    from backend.aitestpilot.selector_fingerprint import (
        SelectorCandidate, SelectorFingerprint,
    )
    from backend.aitestpilot.self_healing import SelfHealingEngine

    fp = SelectorFingerprint(
        step_index=1,
        primary_selector="get_by_placeholder('old')",
        candidates=[SelectorCandidate(selector="get_by_placeholder('old')",
                                      strategy="css", stability="medium")],
    )
    updated = SelfHealingEngine().update_fingerprints_after_heal(
        fingerprints=[fp], failed_selector="get_by_placeholder('old')",
        healed_selector='[data-testid="acc"]', strategy="candidate_fallback:data_testid",
    )
    target = updated[0]
    # 主定位器保持脚本原始表达式——这是匹配契约的根
    assert target.primary_selector == "get_by_placeholder('old')"
    # 建议进了候选且带来源标记
    assert target.candidates[0].selector == '[data-testid="acc"]'
    assert target.candidates[0].healed_from == "get_by_placeholder('old')"
    # 待确认标记 + before/after 审计痕迹
    assert target.pending_review is True
    assert target.healed_from == "get_by_placeholder('old')"
    assert target.healed_to == '[data-testid="acc"]'
    assert target.healed_at


def test_heal_keeps_find_fingerprint_matchable():
    """修复后仍能被报错提取出的表达式命中（否则自愈链路彻底空转）。"""
    from backend.aitestpilot.selector_fingerprint import (
        SelectorCandidate, SelectorFingerprint,
    )
    from backend.aitestpilot.self_healing import SelfHealingEngine

    failed = "locator('#submit')"
    fp = SelectorFingerprint(
        step_index=1, primary_selector=failed,
        candidates=[SelectorCandidate(selector=failed, strategy="css", stability="medium")],
    )
    engine = SelfHealingEngine()
    engine.update_fingerprints_after_heal([fp], failed, 'text="提交"', "candidate_fallback:text")
    assert engine._find_fingerprint([fp], failed) is fp


def test_pending_review_survives_json_roundtrip():
    from backend.aitestpilot.selector_fingerprint import (
        SelectorCandidate, SelectorFingerprint,
        fingerprints_from_json, fingerprints_to_json,
    )

    fp = SelectorFingerprint(
        step_index=2, primary_selector="locator('#a')",
        candidates=[SelectorCandidate(selector="locator('#a')", strategy="css",
                                      stability="medium"),
                    SelectorCandidate(selector='[data-testid="x"]', strategy="data_testid",
                                      stability="high", healed_from="locator('#a')")],
        pending_review=True, healed_from="locator('#a')", healed_to='[data-testid="x"]',
        healed_at="2026-09-21T00:00:00Z", created_at="2026-09-21T00:00:00Z",
    )
    restored = fingerprints_from_json(fingerprints_to_json([fp]))[0]
    assert restored.pending_review is True
    assert restored.healed_to == '[data-testid="x"]'
    assert restored.candidates[1].healed_from == "locator('#a')"


# ---------- 人工确认闸门 ----------

def test_confirm_promotes_and_clears_pending():
    from backend.aitestpilot.selector_fingerprint import (
        SelectorCandidate, SelectorFingerprint,
    )
    from backend.aitestpilot.self_healing import confirm_healed_fingerprint

    fp = SelectorFingerprint(
        step_index=1, primary_selector="locator('#old')",
        candidates=[SelectorCandidate(selector="locator('#old')", strategy="css",
                                      stability="medium"),
                    SelectorCandidate(selector='[data-testid="new"]', strategy="data_testid",
                                      stability="high", healed_from="locator('#old')")],
        pending_review=True, healed_from="locator('#old')", healed_to='[data-testid="new"]',
    )
    confirm_healed_fingerprint(fp)
    assert fp.primary_selector == '[data-testid="new"]'
    assert fp.pending_review is False
    # 审计痕迹保留
    assert fp.healed_from == "locator('#old')"
    # 采纳的建议升为最高稳定度
    assert fp.candidates[1].stability == "highest"


def test_confirm_without_target_is_noop():
    from backend.aitestpilot.selector_fingerprint import SelectorFingerprint
    from backend.aitestpilot.self_healing import confirm_healed_fingerprint

    fp = SelectorFingerprint(step_index=1, primary_selector="locator('#keep')")
    confirm_healed_fingerprint(fp)
    assert fp.primary_selector == "locator('#keep')"


# ---------- 执行步骤：自愈只改内存副本，不落库 ----------

def test_self_heal_patches_exec_steps_in_memory_only():
    """自愈重试用内存里的执行步骤副本；用例落库的定位器必须保持原样。

    红线 1：定位器的正式变更只能在元素库人工确认，执行器不得静默改写用例。
    """
    from backend.aitestpilot.exec_steps import patch_steps_selector
    from types import SimpleNamespace
    import backend.aitestpilot.db_executor as ex

    steps = [
        {"step_no": 1, "action": "click", "element": {"selector": "locator('#old')"}},
        {"step_no": 2, "action": "click", "element": {"selector": "#keep"}},
    ]
    patched = patch_steps_selector(steps, "locator('#old')", 'get_by_test_id("new")')
    assert patched is not None
    assert patched[0]["element"]["selector"] == 'get_by_test_id("new")'
    assert patched[1]["element"]["selector"] == "#keep"
    # 原列表不被就地改写（只改内存副本）
    assert steps[0]["element"]["selector"] == "locator('#old')"

    runner = ex.DBBackgroundRunner.__new__(ex.DBBackgroundRunner)
    assert not hasattr(runner, "_patch_script_in_memory")
    assert not hasattr(runner, "_update_script_selector")


# ---------- 路由层：pending / confirm ----------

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
    from backend.api.atp_routes.routes_self_healing import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def _seed_case(factory, fps_json: str) -> None:
    from backend.db.models_atp import TestCase

    async def _seed():
        async with factory() as s:
            s.add(TestCase(
                id="c1", project_id="p1", title="用例",
                selector_fingerprints_json=fps_json,
            ))
            await s.commit()
    asyncio.run(_seed())


PENDING_JSON = (
    '[{"step_index": 1, "primary_selector": "locator(\'#old\')",'
    ' "candidates": [{"selector": "[data-testid=\\"new\\"]",'
    ' "strategy": "data_testid", "stability": "high",'
    ' "healed_from": "locator(\'#old\')"}],'
    ' "pending_review": true, "healed_from": "locator(\'#old\')",'
    ' "healed_to": "[data-testid=\\"new\\"]", "healed_at": "2026-09-21T00:00:00Z"}]'
)


def test_pending_endpoint_lists_suggestions(atp_session_factory):
    _seed_case(atp_session_factory, PENDING_JSON)

    async def _run():
        async with _client() as client:
            return await client.get("/api/atp/self-healing/pending", params={"case_id": "c1"})
    resp = asyncio.run(_run())
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["primary_selector"] == "locator('#old')"
    assert item["healed_to"] == '[data-testid="new"]'


def test_confirm_endpoint_accepts_and_persists(atp_session_factory):
    from backend.db.models_atp import TestCase
    _seed_case(atp_session_factory, PENDING_JSON)

    async def _run():
        async with _client() as client:
            resp = await client.post(
                "/api/atp/self-healing/confirm",
                json={"case_id": "c1", "step_index": 1, "accept": True},
            )
            async with atp_session_factory() as s:
                case = await s.get(TestCase, "c1")
                s.expunge(case)
            return resp, case
    resp, case = asyncio.run(_run())
    assert resp.status_code == 200
    assert resp.json()["primary_selector"] == '[data-testid="new"]'
    assert resp.json()["remaining_pending"] == 0
    assert '"primary_selector": "[data-testid=\\"new\\"]"' in case.selector_fingerprints_json
    assert '"pending_review": true' not in case.selector_fingerprints_json


def test_confirm_endpoint_rejects_discards_suggestion(atp_session_factory):
    from backend.db.models_atp import TestCase
    _seed_case(atp_session_factory, PENDING_JSON)

    async def _run():
        async with _client() as client:
            resp = await client.post(
                "/api/atp/self-healing/confirm",
                json={"case_id": "c1", "step_index": 1, "accept": False},
            )
            async with atp_session_factory() as s:
                case = await s.get(TestCase, "c1")
                s.expunge(case)
            return resp, case
    resp, case = asyncio.run(_run())
    assert resp.status_code == 200
    assert resp.json()["accepted"] is False
    # 主定位器未变，建议候选被丢弃
    assert '"primary_selector": "locator(\'#old\')"' in case.selector_fingerprints_json
    assert "data_testid" not in case.selector_fingerprints_json


def test_confirm_endpoint_404_when_nothing_pending(atp_session_factory):
    _seed_case(atp_session_factory, "[]")

    async def _run():
        async with _client() as client:
            return await client.post(
                "/api/atp/self-healing/confirm",
                json={"case_id": "c1", "step_index": 1, "accept": True},
            )
    resp = asyncio.run(_run())
    assert resp.status_code == 404
