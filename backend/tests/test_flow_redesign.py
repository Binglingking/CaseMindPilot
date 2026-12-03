"""bug单#9 / #12 流程改造后端测试。

覆盖：
- ReqOutliner 需求大纲生成
- UnitReviewer 模块评审（解析 / 失败降级）
- UnitSplitter 重新优化模式 + 正常模式不受影响
- batch_service 持久化 outline / unit_review，旧 manifest 兼容
- 路由层校验（req-outline 拒绝 testcase、case-review 入参校验）
"""
from __future__ import annotations

import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agents.case_gen import req_outliner, unit_reviewer, unit_splitter
from backend.core.llm import LLMConfig
from backend.schemas.batch import BatchUnit
from backend.services import batch_service


PROJECT = "demo"
LLM_MOCK = {"base_url": "http://u", "api_key": "k", "model": "m"}


def _client() -> TestClient:
    from backend.api import routes as api_routes

    app = FastAPI()
    app.include_router(api_routes.router, prefix="/api")
    return TestClient(app)


# ---------- ReqOutliner ----------

def test_req_outliner_returns_markdown(monkeypatch, tmp_settings):
    captured = {}

    def fake_chat(messages, cfg, temperature=0.2, json_mode=False):
        captured["messages"] = messages
        return "  ## 需求大纲\n- 登录\n  "

    monkeypatch.setattr(req_outliner, "chat", fake_chat)
    out = req_outliner.ReqOutliner(project=PROJECT).run(
        "登录", "xmind", LLMConfig("u", "k", "m"), ref_text="r",
    )
    assert out.startswith("## 需求大纲")
    assert captured["messages"][0]["role"] == "system"


# ---------- UnitReviewer ----------

def test_unit_reviewer_parses_and_sorts_issues(monkeypatch, tmp_settings):
    raw = json.dumps({
        "summary": "总体可行",
        "overall_ok": False,
        "issues": [
            {"unit_id": "a", "severity": "low", "type": "naming", "comment": "c", "suggestion": "s"},
            {"unit_id": "a", "severity": "high", "type": "coverage", "comment": "缺异常流", "suggestion": "补充"},
        ],
    }, ensure_ascii=False)
    monkeypatch.setattr(unit_reviewer, "chat", lambda **kw: raw)
    review = unit_reviewer.UnitReviewer(project=PROJECT).run(
        "q", "xmind", [BatchUnit(unit_id="a", name="A")], LLMConfig("u", "k", "m"),
    )
    assert review.overall_ok is False
    assert [i.severity for i in review.issues] == ["high", "low"]


def test_unit_reviewer_llm_failure_non_blocking(monkeypatch, tmp_settings):
    def boom(**kw):
        raise RuntimeError("llm down")

    monkeypatch.setattr(unit_reviewer, "chat", boom)
    review = unit_reviewer.UnitReviewer(project=PROJECT).run(
        "q", "xmind", [BatchUnit(unit_id="a", name="A")], LLMConfig("u", "k", "m"),
    )
    assert review.overall_ok is True
    assert review.issues == []


# ---------- UnitSplitter ----------

def test_splitter_optimize_mode(monkeypatch, tmp_settings):
    captured = {}

    def fake_chat(messages, cfg, temperature=0.2, json_mode=True):
        captured["system"] = messages[0]["content"]
        captured["user"] = messages[1]["content"]
        return json.dumps({
            "units": [{"unit_id": "optimized", "name": "优化后", "description": "d", "estimated_cases": 10}],
            "rationale": "吸收评审意见",
        })

    monkeypatch.setattr(unit_splitter, "chat", fake_chat)
    draft = unit_splitter.UnitSplitter(project=PROJECT).run(
        "q", "xmind", LLMConfig("u", "k", "m"),
        outline="## 大纲",
        review_text="模块A粒度过粗",
        previous_units=[BatchUnit(unit_id="a", name="A", description="d")],
    )
    assert "优化后的模块拆分方案" in captured["system"]
    # 大纲走 user prompt（system 只有拆分规则）
    assert "已确认的需求大纲" in captured["user"]
    assert "模块评审意见" in captured["user"]
    assert "上一次的模块拆分方案" in captured["user"]
    assert draft.fallback is False
    assert draft.units[0].unit_id == "optimized"


def test_splitter_normal_mode_unchanged(monkeypatch, tmp_settings):
    captured = {}

    def fake_chat(messages, cfg, temperature=0.2, json_mode=True):
        captured["system"] = messages[0]["content"]
        return json.dumps({
            "units": [{"unit_id": "a", "name": "A", "description": "d", "estimated_cases": 10}],
            "rationale": "r",
        })

    monkeypatch.setattr(unit_splitter, "chat", fake_chat)
    draft = unit_splitter.UnitSplitter(project=PROJECT).run(
        "q", "testcase", LLMConfig("u", "k", "m"),
    )
    assert "拆分专家" in captured["system"]
    assert draft.fallback is False
    assert draft.units[0].unit_id == "a"


# ---------- batch_service：outline / unit_review 持久化 ----------

def test_create_batch_persists_outline_and_review(tmp_settings):
    from backend.services.batch_service import manifest_path

    m = batch_service.create_batch(
        PROJECT, "xmind", "登录脑图", [BatchUnit(unit_id="a", name="A")],
        outline="## 需求概述\n登录", unit_review={"summary": "ok"},
    )
    loaded = batch_service.load_manifest(PROJECT, "xmind", m.batch_name)
    assert loaded.outline.startswith("## 需求概述")
    assert loaded.unit_review.get("summary") == "ok"

    # 旧 manifest（无新字段）加载不报错，走默认值
    p = manifest_path(m.project, m.kind, m.batch_name)
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw.pop("outline", None)
    raw.pop("unit_review", None)
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    legacy = batch_service.load_manifest(PROJECT, "xmind", m.batch_name)
    assert legacy.outline == ""
    assert legacy.unit_review == {}


# ---------- 路由层 ----------

def test_req_outline_rejects_testcase(tmp_settings):
    resp = _client().post("/api/batch/req-outline", json={
        "project": "p", "question": "q", "kind": "testcase", "llm": LLM_MOCK,
    })
    assert resp.status_code == 400


def test_case_review_analyze_requires_mentions(tmp_settings):
    resp = _client().post("/api/case-review/analyze", json={
        "project": "p", "llm": LLM_MOCK, "mentions": [],
    })
    assert resp.status_code == 400


def test_case_review_analyze_chunked(monkeypatch, tmp_settings):
    """bug单#12验收②：超过 40 条时分批调用，问题按全局序号合并。"""
    from backend.services import output_service

    n = 90
    cases = [
        {"name": f"用例{i:03d}", "module": "登录", "steps": [], "expected_result": "ok"}
        for i in range(1, n + 1)
    ]
    payload = {"unit_id": "u", "unit_name": "批量", "cases": cases}
    output_service.write_output(PROJECT, "testcase", "分批评审样例.json",
                                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                mime="application/json")

    def fake_chat(messages, cfg, temperature=0.2, json_mode=False):
        # 从请求中拿本批用例数，返回对应数量的问题
        import re as _re
        m = _re.search(r"本批 (\d+) 条", messages[1]["content"])
        batch_n = int(m.group(1))
        return json.dumps({
            "summary": "总体有缺预期问题",
            "problems": [{"type": "optimize", "case_names": ["用例001"],
                          "description": "示例问题", "suggestion": "示例建议"}],
        }, ensure_ascii=False)

    monkeypatch.setattr("backend.api.routes_case_review.chat", fake_chat)
    resp = _client().post("/api/case-review/analyze", json={
        "project": PROJECT, "llm": LLM_MOCK,
        "mentions": [{"type": "output", "kind": "testcase", "filename": "分批评审样例.json"}],
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["case_count"] == 90
    assert data["chunk_count"] == 3  # 90 条按 40/批 → 3 批
    # 每批各产出 1 条问题，合并为 3 条
    assert len(data["problems"]) == 3


def test_case_brief_surfaces_legacy_step_expected(tmp_settings):
    """验收①：LegacyCase（预期挂在步骤上）评审输入不再丢失预期。"""
    from backend.api.routes_case_review import _case_brief

    c = {
        "title": "登录",
        "steps": [
            {"index": 1, "action": "输入账号", "expected": "回显正常"},
            {"index": 2, "action": "点击登录", "expected": "跳转首页"},
        ],
    }
    brief = _case_brief(c, 1)
    assert any("预期：回显正常" in s for s in brief["steps"])
    assert "跳转首页" in brief["expected_result"]
    assert brief["case_index"] == 1  # 兜底合并不得污染序号


def test_case_review_apply_requires_todo_items(tmp_settings):
    resp = _client().post("/api/case-review/apply", json={
        "project": "p", "llm": LLM_MOCK,
        "items": [{"case_index": 1, "action": "keep"}],
    })
    assert resp.status_code == 400


def test_case_review_analyze_and_apply_roundtrip(monkeypatch, tmp_settings):
    """端到端（mock LLM）：@一个 testcase 输出 → 评审 → 应用 → 落盘 AI用例库。"""
    from backend.services import output_service

    # 造一个可被 @ 引用的 testcase 输出
    cases = [
        {"name": "登录成功", "module": "登录", "preconditions": "已注册",
         "steps": ["打开页面", "输入账号密码"], "expected_result": "登录成功", "priority": "P0"},
        {"name": "登录失败", "module": "登录", "steps": [], "expected_result": "", "priority": "P1"},
    ]
    payload = {"unit_id": "u1", "unit_name": "登录", "cases": cases}
    output_service.write_output(PROJECT, "testcase", "评审样例_20260101-000000.json",
                                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                mime="application/json")

    # analyze：mock LLM 第一次调用返回评审问题清单，第二次返回生成的用例
    calls = {"n": 0}

    def fake_chat_seq(messages, cfg, temperature=0.2, json_mode=False):
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps({
                "summary": "第2条缺预期",
                "problems": [
                    {"type": "optimize", "case_names": ["登录失败"],
                     "description": "预期结果为空", "suggestion": "补充错误提示预期"},
                ],
            }, ensure_ascii=False)
        return json.dumps({"cases": [{"name": "登录失败-预期校验", "module": "登录"}]}, ensure_ascii=False)

    monkeypatch.setattr("backend.api.routes_case_review.chat", fake_chat_seq)

    client = _client()
    r1 = client.post("/api/case-review/analyze", json={
        "project": PROJECT, "llm": LLM_MOCK,
        "mentions": [{"type": "output", "kind": "testcase", "filename": "评审样例_20260101-000000.json"}],
    })
    assert r1.status_code == 200, r1.text
    data = r1.json()
    assert data["case_count"] == 2
    assert len(data["problems"]) == 1
    assert data["problems"][0]["type"] == "optimize"
    assert data["problems"][0]["related_cases"][0].get("name") == "登录失败"

    r2 = client.post("/api/case-review/apply", json={
        "project": PROJECT, "llm": LLM_MOCK,
        "items": [data["problems"][0]],
    })
    assert r2.status_code == 200, r2.text
    out = r2.json()
    assert out["case_count"] >= 1
    assert out["output_file"].endswith(".json")
    # 落盘可读
    content = output_service.read_output_content(PROJECT, "testcase", out["output_file"])
    assert content["cases"]
