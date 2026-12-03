"""在线编辑另存为新文件（bug单#16）测试。

覆盖：
- testcase JSON 另存：保留原 JSON 顶层字段（unit_id/unit_name），仅替换 cases
- testcase MD 另存：cases_to_md 序列化，标题回读一致，导出 Excel 可解析
- xmind markdown 另存：原文落盘，.xmind 打包可用
- 重名 / 同名 / 非法扩展名 → 400
- 原文件在另存后保持不变
"""
import json

from fastapi.testclient import TestClient

from backend.api.routes import router
from backend.core.project import project_manager
from backend.services import output_service
from backend.services.md_case_utils import md_to_cases


PROJECT = "output_edit_proj"

_CASES = [
    {
        "catalog": "登录", "module": "登录模块", "sub_item": "密码登录",
        "name": "正确账号密码登录成功", "preconditions": ["已注册账号"],
        "steps": ["打开登录页", "输入账号密码", "点击登录"],
        "expected_result": "进入首页", "priority": "P0", "category": "功能",
    },
]


def _seed():
    project_manager.create(PROJECT)
    tc_dir = project_manager.out_testcase_dir(PROJECT)
    xm_dir = project_manager.out_xmind_dir(PROJECT)

    json_file = tc_dir / "batch_login.json"
    json_file.write_text(json.dumps({
        "unit_id": "u_login", "unit_name": "登录", "cases": _CASES,
    }, ensure_ascii=False), encoding="utf-8")

    md_file = tc_dir / "testcase_seed.md"
    md_file.write_text("# 测试用例\n\n| 序号 | 目录 | 模块 | 子项 | 用例名称 | 前置条件 | 用例步骤 | 预期结果 | 优先级 | 类型 |\n"
                       "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
                       "| 1 | 登录 | 登录模块 | 密码登录 | 正确账号密码登录成功 | 1.已注册账号 | 1.打开登录页 2.点击登录 | 进入首页 | P0 | 功能 |\n",
                       encoding="utf-8")

    xm_file = xm_dir / "xmind_seed.md"
    xm_file.write_text("# 登录\n\n## 密码登录\n\n### 正常登录\n\n- 打开登录页\n- 输入账号密码\n", encoding="utf-8")
    return json_file, md_file, xm_file


def _client():
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def test_save_as_new_json_preserves_top_level(tmp_settings):
    _seed()
    r = _client().post("/api/outputs/save", json={
        "project": PROJECT, "kind": "testcase",
        "source_name": "batch_login.json", "new_name": "login_edited.json",
        "cases": _CASES + [_CASES[0]],
        "document": {"unit_id": "u_login", "unit_name": "登录", "cases": _CASES},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["name"] == "login_edited.json"

    raw = output_service.read_output_raw(PROJECT, "testcase", "login_edited.json")
    data = json.loads(raw)
    # 顶层字段保留，cases 被替换为编辑后的列表
    assert data["unit_id"] == "u_login" and data["unit_name"] == "登录"
    assert len(data["cases"]) == 2

    # 原文件未被改动
    orig = json.loads((project_manager.out_testcase_dir(PROJECT) / "batch_login.json").read_text(encoding="utf-8"))
    assert len(orig["cases"]) == 1


def test_save_as_new_md_roundtrip_and_excel(tmp_settings):
    _seed()
    r = _client().post("/api/outputs/save", json={
        "project": PROJECT, "kind": "testcase",
        "source_name": "testcase_seed.md", "new_name": "testcase_edited.md",
        "cases": [
            {**_CASES[0], "name": "改后的用例名"},
        ],
        "title": "测试用例_编辑版",
    })
    assert r.status_code == 200, r.text

    raw = output_service.read_output_raw(PROJECT, "testcase", "testcase_edited.md")
    assert raw.startswith("# 测试用例_编辑版")
    cases = md_to_cases(raw)
    assert len(cases) == 1 and cases[0]["name"] == "改后的用例名"

    # 新文件可正常走 Excel 导出
    from backend.services.excel_service import export_testcase_excel
    xlsx = export_testcase_excel(PROJECT, "testcase_edited.md")
    assert xlsx[:2] == b"PK"


def test_save_as_new_xmind(tmp_settings):
    _seed()
    new_md = "# 登录\n\n## 密码登录\n\n### 正常登录\n\n- 打开登录页\n- 点击登录\n"
    r = _client().post("/api/outputs/save", json={
        "project": PROJECT, "kind": "xmind",
        "source_name": "xmind_seed.md", "new_name": "xmind_edited.md",
        "markdown": new_md,
    })
    assert r.status_code == 200, r.text
    assert output_service.read_output_raw(PROJECT, "xmind", "xmind_edited.md") == new_md

    # 序列化格式能被 .xmind 打包服务解析（前端树编辑器产出的约定）
    from backend.services.xmind_pack_service import markdown_to_xmind_bytes, parse_xmind_md
    tree = parse_xmind_md(new_md)
    assert tree["title"] == "登录"
    assert tree["children"][0]["title"] == "密码登录"
    assert markdown_to_xmind_bytes(new_md).startswith(b"PK")


def test_save_as_new_rejects(tmp_settings):
    _seed()
    c = _client()

    # 与其他已存在文件重名
    r = c.post("/api/outputs/save", json={
        "project": PROJECT, "kind": "testcase",
        "source_name": "batch_login.json", "new_name": "testcase_seed.md",
        "cases": _CASES, "document": {},
    })
    assert r.status_code == 400 and "已存在" in r.json()["detail"]

    # 与原文件同名
    r = c.post("/api/outputs/save", json={
        "project": PROJECT, "kind": "testcase",
        "source_name": "batch_login.json", "new_name": "batch_login.json",
        "cases": _CASES,
    })
    assert r.status_code == 400 and "相同" in r.json()["detail"]

    # testcase 不支持的扩展名
    r = c.post("/api/outputs/save", json={
        "project": PROJECT, "kind": "testcase",
        "source_name": "batch_login.json", "new_name": "cases.xlsx",
        "cases": _CASES,
    })
    assert r.status_code == 400 and ".json / .md" in r.json()["detail"]

    # xmind 缺内容
    r = c.post("/api/outputs/save", json={
        "project": PROJECT, "kind": "xmind",
        "source_name": "xmind_seed.md", "new_name": "x2.md",
    })
    assert r.status_code == 400

    # req_analysis 拒绝
    r = c.post("/api/outputs/save", json={
        "project": PROJECT, "kind": "req_analysis",
        "source_name": "a.pdf", "new_name": "b.pdf",
    })
    assert r.status_code == 400

    # 路径穿越：与 rename/delete 一致，被清洗为 basename，不会逃出生成物目录
    r = c.post("/api/outputs/save", json={
        "project": PROJECT, "kind": "testcase",
        "source_name": "batch_login.json", "new_name": "../evil.json",
        "cases": _CASES,
    })
    assert r.status_code == 200
    assert r.json()["name"] == "evil.json"
    assert output_service.output_exists(PROJECT, "testcase", "evil.json")


def test_save_as_new_service_without_document(tmp_settings):
    """不经路由直接调 service：MD 另存为 JSON 时顶层退化为 {"cases": [...]}。"""
    _seed()
    result = output_service.save_as_new(
        PROJECT, "testcase", "testcase_seed.md", "md_to_json.json",
        cases=_CASES,
    )
    assert result["ok"] is True
    data = json.loads(output_service.read_output_raw(PROJECT, "testcase", "md_to_json.json"))
    assert data["cases"][0]["name"] == "正确账号密码登录成功"
    assert "unit_id" not in data  # 无 document 时顶层不捏造批次字段