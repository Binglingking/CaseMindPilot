"""UnitSplitter tests — mock chat()."""
from __future__ import annotations

import json

import pytest

from backend.agents.case_gen import unit_splitter
from backend.agents.case_gen.unit_splitter import UnitSplitter
from backend.core.llm import LLMConfig


PROJECT = "demo"


def _cfg() -> LLMConfig:
    return LLMConfig(base_url="http://x", api_key="k", model="m")


def test_split_returns_units(monkeypatch, tmp_settings):
    payload = {
        "units": [
            {"unit_id": "login", "name": "登录", "description": "登录场景", "estimated_cases": 30},
            {"unit_id": "register", "name": "注册", "description": "注册场景", "estimated_cases": 20},
        ],
        "rationale": "按业务域拆分",
    }
    monkeypatch.setattr(unit_splitter, "chat", lambda **kw: json.dumps(payload))
    draft = UnitSplitter(PROJECT).run("用户管理需求", "testcase", _cfg())
    assert not draft.fallback
    assert len(draft.units) == 2
    assert {u.unit_id for u in draft.units} == {"login", "register"}
    assert draft.rationale == "按业务域拆分"


def test_split_fallback_on_llm_error(monkeypatch, tmp_settings):
    def _boom(**_):
        raise RuntimeError("boom")
    monkeypatch.setattr(unit_splitter, "chat", _boom)
    draft = UnitSplitter(PROJECT).run("xx", "testcase", _cfg())
    assert draft.fallback
    assert len(draft.units) == 1
    assert draft.units[0].unit_id == "unit_overall"


def test_split_fallback_on_unparseable(monkeypatch, tmp_settings):
    monkeypatch.setattr(unit_splitter, "chat", lambda **kw: "not json {{")
    draft = UnitSplitter(PROJECT).run("xx", "testcase", _cfg())
    assert draft.fallback
    assert len(draft.units) == 1


def test_split_dedupes_unit_ids(monkeypatch, tmp_settings):
    payload = {
        "units": [
            {"unit_id": "a", "name": "X"},
            {"unit_id": "a", "name": "Y"},
            {"unit_id": "a", "name": "Z"},
        ],
    }
    monkeypatch.setattr(unit_splitter, "chat", lambda **kw: json.dumps(payload))
    draft = UnitSplitter(PROJECT).run("xx", "testcase", _cfg())
    ids = [u.unit_id for u in draft.units]
    assert len(ids) == len(set(ids))


def test_split_caps_estimated_cases(monkeypatch, tmp_settings):
    payload = {"units": [{"unit_id": "a", "name": "A", "estimated_cases": 9999}]}
    monkeypatch.setattr(unit_splitter, "chat", lambda **kw: json.dumps(payload))
    draft = UnitSplitter(PROJECT).run("xx", "testcase", _cfg(),
                                       target_cases_per_unit=50)
    assert draft.units[0].estimated_cases <= 100  # 2 * target


def test_split_respects_max_units(monkeypatch, tmp_settings):
    payload = {"units": [{"unit_id": f"u{i}", "name": f"N{i}"} for i in range(40)]}
    monkeypatch.setattr(unit_splitter, "chat", lambda **kw: json.dumps(payload))
    draft = UnitSplitter(PROJECT).run("xx", "testcase", _cfg(), max_units=10)
    assert len(draft.units) == 10
