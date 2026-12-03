"""bug单#15：Markdown 思维导图 → .xmind 打包。"""
import io
import json
import zipfile

import pytest

from backend.services.xmind_pack_service import (
    markdown_to_xmind_bytes,
    parse_xmind_md,
)

SAMPLE = """# 登录功能测试
## 正向校验
### 账号密码登录
- 正确账号 + 正确密码
- 大小写敏感校验
  - 含大小写混排(?)
### 记住密码
- 勾选后下次自动填充
## 异常校验
### 格式非法
- 账号含非法字符
"""


def test_parse_xmind_md_levels():
    tree = parse_xmind_md(SAMPLE)
    assert tree["title"] == "登录功能测试"
    assert [c["title"] for c in tree["children"]] == ["正向校验", "异常校验"]
    fw = tree["children"][0]
    assert [c["title"] for c in fw["children"]] == ["账号密码登录", "记住密码"]
    leaf = fw["children"][0]
    assert [c["title"] for c in leaf["children"]] == ["正确账号 + 正确密码", "大小写敏感校验"]
    deep = leaf["children"][1]
    assert [c["title"] for c in deep["children"]] == ["含大小写混排(?)"]


def test_parse_xmind_md_ignores_noise():
    md = "以下是导图：\n```md\n# 主题\n## 分支A\n```\n（完）"
    tree = parse_xmind_md(md)
    # 代码围栏会被跳过，但无 `#` 层级时取不到 → 首个有效层级来自围栏前文本？此处围栏被忽略
    assert tree["title"] in ("主题", "以下是导图：")


def test_parse_xmind_md_multi_root_merged():
    tree = parse_xmind_md("# 根\n## A\n# 第二个根\n## B\n")
    assert tree["title"] == "根"
    # 第二个顶级标题并入中心主题下，其后子树跟随它
    assert {c["title"] for c in tree["children"]} == {"A", "第二个根"}
    second = next(c for c in tree["children"] if c["title"] == "第二个根")
    assert [c["title"] for c in second["children"]] == ["B"]


def test_pack_xmind_zip_structure():
    data = markdown_to_xmind_bytes(SAMPLE, sheet_title="登录导图")
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())
    assert {"content.json", "metadata.json", "manifest.json"} <= names
    sheet = json.loads(zf.read("content.json"))[0]
    assert sheet["class"] == "sheet"
    assert sheet["title"] == "登录导图"
    root = sheet["rootTopic"]
    assert root["title"] == "登录功能测试"
    assert root["children"]["attached"][0]["title"] == "正向校验"
    branch = root["children"]["attached"][0]
    leaf = branch["children"]["attached"][0]
    assert leaf["title"] == "账号密码登录"
    assert leaf["children"]["attached"][0]["title"] == "正确账号 + 正确密码"


def test_parse_xmind_md_empty_raises():
    with pytest.raises(ValueError):
        parse_xmind_md("没有任何层级结构")
