"""Markdown 思维导图 → .xmind 文件打包（bug单#15：生成后直接下载 .xmind）。

AI 生成的思维导图以 Markdown 层级结构存储（prompts/xmind.txt 约定）：
  # 中心主题 / ## 主分支 / ### 子分支 / - 列表（2 空格缩进一层）
本模块把它打包为 XMind Zen（2020+）格式的 zip 包：content.json + metadata.json + manifest.json。
"""
from __future__ import annotations

import io
import json
import re
import uuid
import zipfile

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_LIST_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")

# XMind Zen 根主题默认结构（脑图）
_ROOT_STRUCTURE = "org.xmind.ui.map.unbalanced"


def _clean_title(s: str) -> str:
    """去掉节点上的 Markdown 修饰（粗体/斜体/行内代码/链接）与多余空白。"""
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s or "")
    s = s.replace("**", "").replace("__", "").replace("`", "").strip()
    return s.strip("*_").strip()


def parse_xmind_md(md: str) -> dict:
    """解析为树 {title, children:[...]}。无 `#` 时用第一行有效文本作中心主题。"""
    root: dict | None = None
    stack: list[tuple[int, dict]] = []  # (level, node)

    for raw in (md or "").splitlines():
        line = raw.rstrip()
        s = line.strip()
        if not s or s.startswith(("```", "<!--")):
            continue
        m = _HEADING_RE.match(s)
        if m:
            level = len(m.group(1))
            title = _clean_title(m.group(2))
        else:
            m2 = _LIST_RE.match(line)
            if not m2:
                continue  # 忽略解释文字等非层级内容
            # "- " 为第 4 层，每 2 空格缩进再深一层
            level = 4 + len(m2.group(1)) // 2
            title = _clean_title(m2.group(2))
        if not title:
            continue

        node = {"title": title, "children": []}
        if root is None:
            root = node
            stack = [(level, node)]
            continue
        while stack and stack[-1][0] >= level:
            stack.pop()
        if not stack:
            # 第二个顶级标题：并入中心主题下（XMind 只有一个根）
            root["children"].append(node)
            stack = [(1, root), (level, node)]
            continue
        stack[-1][1]["children"].append(node)
        stack.append((level, node))

    if root is None:
        raise ValueError("Markdown 中未找到思维导图层级内容（缺少标题/列表结构）")
    return root


def _topic(node: dict) -> dict:
    t: dict = {"id": uuid.uuid4().hex, "class": "topic", "title": node["title"]}
    if node["children"]:
        t["children"] = {"attached": [_topic(c) for c in node["children"]]}
    return t


def pack_xmind(tree: dict, sheet_title: str = "") -> bytes:
    """树 → .xmind zip 字节流（XMind Zen content.json 结构）。"""
    root_topic = _topic(tree)
    root_topic["structureClass"] = _ROOT_STRUCTURE
    sheet = {
        "id": uuid.uuid4().hex,
        "class": "sheet",
        "title": (sheet_title or tree["title"] or "思维导图")[:60],
        "rootTopic": root_topic,
    }
    content = json.dumps([sheet], ensure_ascii=False)
    metadata = json.dumps({"creator": {"name": "CaseMindPilot", "version": "1.0"}})
    manifest = json.dumps({"file-entries": {"content.json": {}, "metadata.json": {}}})

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("content.json", content)
        zf.writestr("metadata.json", metadata)
        zf.writestr("manifest.json", manifest)
    return buf.getvalue()


def markdown_to_xmind_bytes(md: str, sheet_title: str = "") -> bytes:
    return pack_xmind(parse_xmind_md(md), sheet_title=sheet_title)
