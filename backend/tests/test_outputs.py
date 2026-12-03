from fastapi.testclient import TestClient

from backend.agents.query_agent import QueryAgent
from backend.api.routes import router
from backend.core.llm import LLMConfig
from backend.core.project import project_manager
from backend.services import output_service


PROJECT = "outputs_proj"


def _seed_outputs():
    project_manager.create(PROJECT)
    tc = project_manager.out_testcase_dir(PROJECT) / "testcase_seed.md"
    xm = project_manager.out_xmind_dir(PROJECT) / "xmind_seed.md"
    req_pdf = project_manager.out_req_analysis_dir(PROJECT) / "req_analysis_seed.pdf"
    req_json = project_manager.out_req_analysis_dir(PROJECT) / "req_analysis_seed.json"
    tc.write_text("# cases\n", encoding="utf-8")
    xm.write_text("# map\n", encoding="utf-8")
    req_pdf.write_bytes(b"%PDF-1.4\nseed\n")
    req_json.write_text('{"summary":"sidecar"}', encoding="utf-8")
    return tc, xm, req_pdf, req_json


def test_output_service_supports_req_analysis(tmp_settings):
    _seed_outputs()

    items = output_service.list_outputs(PROJECT)
    names = {(it["kind"], it["name"]) for it in items}
    assert ("testcase", "testcase_seed.md") in names
    assert ("xmind", "xmind_seed.md") in names
    assert ("req_analysis", "req_analysis_seed.pdf") in names
    assert ("req_analysis", "req_analysis_seed.json") not in names

    meta = output_service.read_output_content(PROJECT, "req_analysis", "req_analysis_seed.pdf")
    assert meta["kind"] == "req_analysis"
    assert meta["content_type"] == "application/pdf"

    output_service.rename_output(PROJECT, "req_analysis", "req_analysis_seed.pdf", "renamed.pdf")
    assert (project_manager.out_req_analysis_dir(PROJECT) / "renamed.pdf").exists()

    output_service.delete_output(PROJECT, "req_analysis", "renamed.pdf")
    assert not (project_manager.out_req_analysis_dir(PROJECT) / "renamed.pdf").exists()


def test_output_service_rejects_invalid_kind(tmp_settings):
    project_manager.create(PROJECT)
    try:
        output_service.read_output_content(PROJECT, "bad", "x")
    except ValueError as exc:
        assert "kind must be" in str(exc)
    else:
        raise AssertionError("invalid kind should fail")


def test_outputs_download_route(tmp_settings):
    _seed_outputs()
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router, prefix="/api")
    client = TestClient(app)

    r = client.get("/api/outputs/download", params={
        "project": PROJECT, "kind": "xmind", "filename": "xmind_seed.md",
    })
    assert r.status_code == 200
    assert r.text.strip() == "# map"

    r = client.get("/api/outputs/download", params={
        "project": PROJECT, "kind": "req_analysis", "filename": "req_analysis_seed.pdf",
    })
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content.startswith(b"%PDF")

    r = client.get("/api/outputs/download", params={
        "project": PROJECT, "kind": "req_analysis", "filename": "missing.pdf",
    })
    assert r.status_code == 404


def test_req_analysis_query_persists_pdf(tmp_settings, monkeypatch):
    project_manager.create(PROJECT)

    def fake_chat(*args, **kwargs):
        return '{"summary":"ok","statistics":{"total":0},"issues":[]}'

    monkeypatch.setattr("backend.agents.query_agent.chat", fake_chat)
    monkeypatch.setattr(
        "backend.services.req_analysis_service.generate_pdf_report",
        lambda project, data: b"%PDF-1.4\nreq\n",
    )

    result = QueryAgent(PROJECT).run(
        question="登录需求",
        mode="req_analysis",
        llm_cfg=LLMConfig("", "", ""),
    )

    assert result["mode"] == "req_analysis"
    assert result["pdf_filename"].endswith(".pdf")
    assert (project_manager.out_req_analysis_dir(PROJECT) / result["pdf_filename"]).exists()
    assert output_service.list_outputs(PROJECT, "req_analysis")[0]["name"] == result["pdf_filename"]


def test_download_falls_back_to_fs_when_db_record_missing(tmp_settings):
    """回归：DB 表存在、库里也有该 kind 的记录，但目标文件只在文件系统
    （历史遗留数据）时，下载/读取仍应回退文件系统而不是 404。"""
    from fastapi import FastAPI
    from backend.services import artifact_store

    _seed_outputs()
    # 让 req_analysis 在 DB 里"可用"（有别的记录），但缺目标文件的记录
    artifact_store.write(PROJECT, "req_analysis", "req_analysis_other.pdf",
                         b"%PDF-1.4\nother\n", "application/pdf")

    # 下载走文件系统 fallback
    app = FastAPI()
    app.include_router(router, prefix="/api")
    client = TestClient(app)
    r = client.get("/api/outputs/download", params={
        "project": PROJECT, "kind": "req_analysis", "filename": "req_analysis_seed.pdf",
    })
    assert r.status_code == 200
    assert r.content.startswith(b"%PDF")

    # 列表以 DB 为准，但 DB 空的 kind 仍回退文件系统
    names = {(it["kind"], it["name"]) for it in output_service.list_outputs(PROJECT)}
    assert ("req_analysis", "req_analysis_other.pdf") in names  # DB 记录
    assert ("testcase", "testcase_seed.md") in names            # DB 无记录 → 文件系统

    # 只在文件系统的文件同样可重命名/删除
    output_service.rename_output(PROJECT, "req_analysis", "req_analysis_seed.pdf", "renamed.pdf")
    assert (project_manager.out_req_analysis_dir(PROJECT) / "renamed.pdf").exists()
    output_service.delete_output(PROJECT, "req_analysis", "renamed.pdf")
    assert not (project_manager.out_req_analysis_dir(PROJECT) / "renamed.pdf").exists()


def test_req_analysis_outputs_stored_in_db(tmp_settings, monkeypatch):
    """回归：需求分析 PDF/JSON 生成后必须入库（write_output），否则 K8s 下载 404。"""
    from backend.services import artifact_store

    project_manager.create(PROJECT)

    def fake_chat(*args, **kwargs):
        return '{"summary":"ok","statistics":{"total":0},"issues":[]}'

    monkeypatch.setattr("backend.agents.query_agent.chat", fake_chat)
    monkeypatch.setattr(
        "backend.services.req_analysis_service.generate_pdf_report",
        lambda project, data: b"%PDF-1.4\nreq\n",
    )

    result = QueryAgent(PROJECT).run(
        question="登录需求",
        mode="req_analysis",
        llm_cfg=LLMConfig("", "", ""),
    )

    pdf_name = result["pdf_filename"]
    assert artifact_store.read(PROJECT, "req_analysis", pdf_name) == b"%PDF-1.4\nreq\n"
    # JSON sidecar 入库但不在列表中展示
    json_name = result["output_filename"]
    assert artifact_store.read(PROJECT, "req_analysis", json_name) is not None
    listed = {it["name"] for it in output_service.list_outputs(PROJECT, "req_analysis")}
    assert pdf_name in listed and json_name not in listed


# ---------- bug单#27：单次生成（不勾选分模块）产物必须同步 AI 用例库 ----------

_VALID_CASES_JSON = (
    '{"cases": [{"name": "正向 正确密码登录", "catalog": "功能测试", "module": "登录",'
    ' "sub_item": "密码校验", "preconditions": ["已注册"], "steps": ["输入密码", "点击登录"],'
    ' "expected": "登录成功", "priority": "P0", "type": "functional"}]}'
)


def _stub_retrieval(monkeypatch):
    monkeypatch.setattr(QueryAgent, "_retrieve", lambda self, q, top_k=None: [])
    monkeypatch.setattr("backend.agents.query_agent._memory_prompt", lambda project: "")


def test_single_testcase_generation_stored_in_db(tmp_settings, monkeypatch):
    """bug单#27：单次生成（非分模块）测试用例必须入库，AI 用例库列表可见。"""
    from backend.services import artifact_store

    project_manager.create(PROJECT)
    _stub_retrieval(monkeypatch)
    monkeypatch.setattr("backend.agents.query_agent.chat", lambda **kw: _VALID_CASES_JSON)

    result = QueryAgent(PROJECT).run(
        question="登录需求", mode="testcase", llm_cfg=LLMConfig("", "", ""),
    )

    fname = result["output_filename"]
    assert fname.endswith(".md")
    assert artifact_store.read(PROJECT, "testcase", fname) is not None
    listed = {it["name"] for it in output_service.list_outputs(PROJECT, "testcase")}
    assert fname in listed
    assert (project_manager.out_testcase_dir(PROJECT) / fname).exists()


def test_single_xmind_generation_stored_in_db(tmp_settings, monkeypatch):
    """bug单#27：单次生成 XMind 必须入库，AI 用例库列表可见。"""
    from backend.services import artifact_store

    project_manager.create(PROJECT)
    _stub_retrieval(monkeypatch)
    monkeypatch.setattr(
        "backend.agents.query_agent.chat", lambda **kw: "# 主题\n- 登录\n- 下单\n"
    )

    result = QueryAgent(PROJECT).run(
        question="登录需求", mode="xmind", llm_cfg=LLMConfig("", "", ""),
    )

    fname = result["output_filename"]
    assert fname.endswith(".md")
    assert artifact_store.read(PROJECT, "xmind", fname) is not None
    listed = {it["name"] for it in output_service.list_outputs(PROJECT, "xmind")}
    assert fname in listed
    assert (project_manager.out_xmind_dir(PROJECT) / fname).exists()


def test_stream_testcase_generation_stored_in_db(tmp_settings, monkeypatch):
    """bug单#27：流式路径同样入库（done 事件带 output_filename）。"""
    from backend.services import artifact_store

    project_manager.create(PROJECT)
    _stub_retrieval(monkeypatch)

    def fake_stream(*args, **kwargs):
        yield ("answer", _VALID_CASES_JSON)
        yield ("done", "")

    monkeypatch.setattr("backend.agents.query_agent.chat_stream", fake_stream)

    events = []
    result = QueryAgent(PROJECT).run(
        question="登录需求", mode="testcase", llm_cfg=LLMConfig("", "", ""),
        stream_callback=lambda evt, text: events.append((evt, text)),
    )

    fname = result["output_filename"]
    assert fname.endswith(".md")
    assert artifact_store.read(PROJECT, "testcase", fname) is not None
    listed = {it["name"] for it in output_service.list_outputs(PROJECT, "testcase")}
    assert fname in listed
    assert (project_manager.out_testcase_dir(PROJECT) / fname).exists()
    # 解析失败事件不应出现（正常解析成功）
    assert not any(evt == "error" for evt, _ in events)


def test_stream_testcase_parse_failure_writes_nothing(tmp_settings, monkeypatch):
    """bug单#21 回归：流式解析失败显式报错，不入库、不落任何文件。"""
    from backend.services import artifact_store

    project_manager.create(PROJECT)
    _stub_retrieval(monkeypatch)

    def fake_stream(*args, **kwargs):
        yield ("answer", "这不是 JSON，也不是表格")
        yield ("done", "")

    monkeypatch.setattr("backend.agents.query_agent.chat_stream", fake_stream)

    events = []
    result = QueryAgent(PROJECT).run(
        question="登录需求", mode="testcase", llm_cfg=LLMConfig("", "", ""),
        stream_callback=lambda evt, text: events.append((evt, text)),
    )

    assert any(evt == "error" for evt, _ in events)
    assert "output_filename" not in result
    assert artifact_store.list_artifacts(PROJECT, "testcase") == []
    tc_dir = project_manager.out_testcase_dir(PROJECT)
    assert not any(tc_dir.glob("testcase_*.md"))
