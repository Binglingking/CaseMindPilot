"""bug单#21：单次生成（非分模块）测试用例解析失败的修复。

- _parse_testcase_output：JSON 失败时回退 Markdown 表格解析；彻底失败返回错误信息
- _testcase / 流式路径：解析失败显式报错，不再写空文件（此前只写表头 + 卡片显示 0 条）
- _excel_from_md：空表格报错文案改为「文件中没有用例数据」
"""
import pytest

from backend.agents import query_agent as qa_mod
from backend.agents.query_agent import _parse_testcase_output


MD_TABLE = """| 序号 | 目录 | 模块 | 子项 | 用例名称 | 前置条件 | 用例步骤 | 预期结果 | 优先级 | 类型 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 功能 | 登录 | 密码校验 | 正向 正确密码登录 | 1.已登录 | 1.输入密码 2.点击登录 | 1.登录成功 | P0 | functional |
"""


def test_valid_json():
    data, err = _parse_testcase_output('{"cases": [{"name": "a", "steps": ["1"]}]}')
    assert data is not None and err == ""
    assert data["cases"][0]["name"] == "a"


def test_json_with_fence():
    raw = '```json\n{"cases": [{"name": "fenced", "steps": ["x"]}]}\n```'
    data, err = _parse_testcase_output(raw)
    assert err == ""
    assert data["cases"] == [{"name": "fenced", "steps": ["x"]}]


def test_json_top_level_list():
    data, err = _parse_testcase_output('[{"name": "listed"}]')
    assert err == ""
    assert data["cases"][0]["name"] == "listed"


def test_markdown_table_fallback():
    """json_mode 被网关忽略、模型直接输出 Markdown 表格时应能恢复用例。"""
    data, err = _parse_testcase_output(MD_TABLE)
    assert err == ""
    assert len(data["cases"]) == 1
    c = data["cases"][0]
    assert c["name"] == "正向 正确密码登录"
    assert c["module"] == "登录"


def test_garbage_returns_error_note():
    data, err = _parse_testcase_output("这不是用例，随便一段话")
    assert data is None
    assert "未能生成有效测试用例" in err
    assert "随便一段话" in err


def test_empty_raw_returns_error_note():
    data, err = _parse_testcase_output("")
    assert data is None
    assert "模型返回为空" in err


def test_empty_cases_json_is_error():
    """模型按约束输出 {"cases":[]}（0 条）时同样显式报错，不再假成功。"""
    data, err = _parse_testcase_output('{"cases": []}')
    assert data is None
    assert "未能生成有效测试用例" in err


def test_excel_from_md_empty_table_message():
    from backend.services.excel_service import _excel_from_md

    empty_md = (
        "# 测试用例_x\n\n"
        "| 序号 | 目录 | 模块 | 子项 | 用例名称 | 前置条件 | 用例步骤 | 预期结果 | 优先级 | 类型 |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
    )
    with pytest.raises(ValueError, match="没有用例数据"):
        _excel_from_md(empty_md)


def test_testcase_mode_raises_instead_of_empty_file(monkeypatch, tmp_path):
    """非流式 _testcase：解析失败时抛 RuntimeError，且不落任何 .md 文件。"""
    agent = qa_mod.QueryAgent("__tc_parse_proj__")
    monkeypatch.setattr(qa_mod, "chat", lambda **kw: "这不是 JSON，也不是表格")
    monkeypatch.setattr(qa_mod.QueryAgent, "_retrieve", lambda self, q, top_k=None: [])
    monkeypatch.setattr(qa_mod, "_memory_prompt", lambda project: "")

    with pytest.raises(RuntimeError, match="未能生成有效测试用例"):
        agent._testcase("q", "ctx", "", [], None, [], "", None)

    from backend.core.project import project_manager
    tc_dir = project_manager.out_testcase_dir("__tc_parse_proj__")
    assert not any(tc_dir.glob("testcase_*.md")) if tc_dir.exists() else True
