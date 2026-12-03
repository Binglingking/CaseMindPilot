"""Output file management for testcase JSON and XMind Markdown files.

P4：K8s 单容器无 PVC，所有生成物存入 MySQL `generated_artifacts` 表。
本地开发 fallback 到 outputs/ 文件系统（DB 不可用时）。

用法：
    from backend.services import output_service
    items = output_service.list_outputs("my_project", "testcase")
    content = output_service.read_output_content("my_project", "testcase", "file.md")
"""
from __future__ import annotations

import json
import mimetypes
from io import BytesIO
from pathlib import Path
from typing import Optional

from backend.core.project import project_manager


SAFE_KINDS = {"testcase", "xmind", "req_analysis"}


def _validate_kind(kind: str) -> None:
    if kind not in SAFE_KINDS:
        raise ValueError(f"kind must be testcase, xmind, or req_analysis, got: {kind}")


def _validate_filename(filename: str) -> str:
    name = Path(filename).name
    if ".." in name or "/" in name or "\\" in name:
        raise ValueError(f"Invalid filename: {filename}")
    return name


def _dir_for(project: str, kind: str) -> Path:
    """保留用于本地文件 fallback。"""
    _validate_kind(kind)
    if kind == "testcase":
        return project_manager.out_testcase_dir(project)
    if kind == "xmind":
        return project_manager.out_xmind_dir(project)
    return project_manager.out_req_analysis_dir(project)


def _use_db() -> bool:
    """检测是否可用 DB（artifact_store 可导入且 MySQL 可连）。"""
    try:
        from backend.services.artifact_store import list_artifacts
        list_artifacts("__probe__", "testcase")
        return True
    except Exception:
        return False


# ---- public API -----------------------------------------------------------


def _fs_list_for_kind(project: str, k: str) -> list[dict]:
    """列出文件系统里某个 kind 的生成物。"""
    items = []
    try:
        d = _dir_for(project, k)
    except Exception:
        return items
    if not d.exists():
        return items
    for p in d.iterdir():
        if not p.is_file():
            continue
        if k == "req_analysis" and p.suffix.lower() != ".pdf":
            continue
        try:
            st = p.stat()
        except Exception:
            continue
        items.append({
            "name": p.name, "kind": k,
            "size": int(st.st_size), "mtime": float(st.st_mtime),
            "path": str(p),
        })
    return items


def _db_time_to_ts(v) -> float:
    """DB 里的 updated_at 是 ISO 字符串，归一化为 epoch 秒，便于与文件系统 mtime 统一排序。"""
    if isinstance(v, (int, float)):
        return float(v)
    try:
        from datetime import datetime, timezone
        s = str(v).replace("Z", "+00:00")
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


def list_outputs(project: str, kind: str | None = None) -> list[dict]:
    """列出生成物。按 kind 独立决定来源：DB 有记录则以 DB 为准，
    DB 无记录（或不可用）时回退文件系统——这样历史本地文件仍可见。"""
    kinds = [kind] if kind else sorted(SAFE_KINDS)
    items = []
    for k in kinds:
        db_items = None
        try:
            from backend.services.artifact_store import list_artifacts as _db_list
            rows = _db_list(project, k)
            db_items = [{
                "name": a["filename"],
                "kind": a["kind"],
                "size": a["size"],
                "mtime": _db_time_to_ts(a["updated_at"]),
                "path": "",  # K8s 无本地路径
            } for a in rows]
        except Exception:
            db_items = None
        if db_items:
            if k == "req_analysis":
                # JSON 为本地 sidecar，不在库里展示（与文件系统路径行为一致）
                db_items = [it for it in db_items if it["name"].lower().endswith(".pdf")]
            items.extend(db_items)
        else:
            items.extend(_fs_list_for_kind(project, k))
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def _in_db(project: str, kind: str, fname: str) -> bool:
    """检查某生成物是否已入库（DB 不可用时返回 False，走文件系统）。"""
    try:
        from backend.services.artifact_store import read_info as _db_info
        return _db_info(project, kind, fname) is not None
    except Exception:
        return False


def _read_bytes(project: str, kind: str, filename: str) -> Optional[bytes]:
    """读取生成物原始字节。DB 优先；DB 无记录时 fallback 文件。"""
    fname = _validate_filename(filename)
    try:
        from backend.services.artifact_store import read as _db_read
        data = _db_read(project, kind, fname)
        if data is not None:
            return data
    except Exception:
        pass
    d = _dir_for(project, kind)
    target = d / fname
    if not target.exists() or not target.is_file():
        return None
    return target.read_bytes()


def read_output_content(project: str, kind: str, filename: str) -> dict:
    _validate_kind(kind)
    fname = _validate_filename(filename)
    raw_bytes = _read_bytes(project, kind, fname)
    if raw_bytes is None:
        raise ValueError(f"文件不存在: {filename}")

    size = len(raw_bytes)

    if kind == "req_analysis":
        return {
            "name": fname, "kind": kind,
            "size": size, "mtime": 0,
            "content_type": mimetypes.guess_type(fname)[0] or "application/pdf",
            "truncated": False,
        }

    raw = raw_bytes.decode("utf-8", errors="replace")
    max_chars = 40000
    truncated = len(raw) > max_chars

    if kind == "testcase":
        if fname.endswith(".md"):
            from backend.services.md_case_utils import md_to_cases
            return {
                "name": fname, "kind": kind,
                "size": size, "mtime": 0,
                "cases": md_to_cases(raw),
                "markdown": raw[:max_chars] if truncated else raw,
                "truncated": truncated,
            }
        try:
            data = json.loads(raw)
        except Exception:
            data = {"cases": [], "_raw": raw}
        return {
            "name": fname, "kind": kind,
            "size": size, "mtime": 0,
            "data": data,
            "cases": data.get("cases", []) if isinstance(data, dict) else [],
            "truncated": truncated,
        }
    else:
        content = raw[:max_chars] if truncated else raw
        return {
            "name": fname, "kind": kind,
            "size": size, "mtime": 0,
            "markdown": content, "truncated": truncated,
        }


def read_output_raw(project: str, kind: str, filename: str) -> str:
    """读取生成物原始文本。DB 优先，fallback 文件。"""
    _validate_kind(kind)
    fname = _validate_filename(filename)
    raw_bytes = _read_bytes(project, kind, fname)
    if raw_bytes is None:
        raise ValueError(f"文件不存在: {filename}")
    return raw_bytes.decode("utf-8", errors="replace")


def get_output_bytes(project: str, kind: str, filename: str) -> bytes:
    """读取生成物原始字节（用于下载/导出）。DB 优先，fallback 文件。"""
    _validate_kind(kind)
    fname = _validate_filename(filename)
    raw_bytes = _read_bytes(project, kind, fname)
    if raw_bytes is None:
        raise ValueError(f"文件不存在: {filename}")
    return raw_bytes


def write_output(project: str, kind: str, filename: str, content: bytes,
                 mime: str = "application/octet-stream") -> None:
    """写入生成物。DB 优先，fallback 文件。"""
    fname = _validate_filename(filename)
    try:
        from backend.services.artifact_store import write as _db_write
        _db_write(project, kind, fname, content, mime)
        return
    except Exception:
        pass
    d = _dir_for(project, kind)
    d.mkdir(parents=True, exist_ok=True)
    (d / fname).write_bytes(content)


def output_exists(project: str, kind: str, filename: str) -> bool:
    """检查生成物是否已存在（DB 优先，fallback 文件系统）。"""
    _validate_kind(kind)
    fname = _validate_filename(filename)
    try:
        from backend.services.artifact_store import read_info as _db_info
        if _db_info(project, kind, fname) is not None:
            return True
    except Exception:
        pass
    return (_dir_for(project, kind) / fname).exists()


def save_as_new(project: str, kind: str, source_name: str, new_name: str,
                *, cases: list | None = None, document: dict | None = None,
                markdown: str | None = None, title: str | None = None) -> dict:
    """在线编辑「另存为新文件」（bug单#16）：不改动原文件，把编辑结果写成新生成物。

    - testcase + *.json：document（原 JSON 顶层，可含 unit_id/unit_name）替换 cases 后落盘；
      未提供 document 时退化为 {"cases": [...]}
    - testcase + *.md：cases_to_md 序列化（标题取 title 或新文件名主干）
    - xmind + *.md/.markdown/.txt：markdown 原文落盘
    """
    _validate_kind(kind)
    if kind == "req_analysis":
        raise ValueError("需求分析 PDF 不支持在线编辑")
    new = _validate_filename(new_name)
    if not new.strip():
        raise ValueError("新文件名不能为空")
    if new == source_name:
        raise ValueError("新文件名不能与原文件相同")
    if output_exists(project, kind, new):
        raise ValueError(f"目标文件名已存在: {new}")

    ext = new.rsplit(".", 1)[-1].lower() if "." in new else ""

    if kind == "xmind":
        if ext not in ("md", "markdown", "txt"):
            raise ValueError("XMind 仅支持另存为 .md / .markdown / .txt")
        if markdown is None:
            raise ValueError("缺少 markdown 内容")
        content = str(markdown).encode("utf-8")
        mime = "text/markdown"
    else:
        if not isinstance(cases, list):
            raise ValueError("缺少用例数据")
        cases = [c for c in cases if isinstance(c, dict)]
        if ext == "json":
            base = document if isinstance(document, dict) else {}
            base["cases"] = cases
            content = json.dumps(base, ensure_ascii=False, indent=2).encode("utf-8")
            mime = "application/json"
        elif ext in ("md", "markdown", "txt"):
            from backend.services.md_case_utils import cases_to_md
            md_title = (title or "").strip() or (new.rsplit(".", 1)[0] if "." in new else new)
            content = cases_to_md(cases, title=md_title).encode("utf-8")
            mime = "text/markdown"
        else:
            raise ValueError("测试用例仅支持另存为 .json / .md")

    write_output(project, kind, new, content, mime)
    return {"ok": True, "source_name": source_name, "name": new, "size": len(content)}


def rename_output(project: str, kind: str, old_name: str, new_name: str) -> dict:
    _validate_kind(kind)
    old = _validate_filename(old_name)
    new = _validate_filename(new_name)
    if not new.strip():
        raise ValueError("新文件名不能为空")

    # DB 里有记录则走 DB，否则 fallback 文件系统
    if _in_db(project, kind, old):
        from backend.services.artifact_store import rename as _db_rename
        ok = _db_rename(project, kind, old, new)
        if not ok:
            raise ValueError(f"目标文件名已存在: {new}")
        return {"ok": True, "old_name": old, "new_name": new}

    d = _dir_for(project, kind)
    src = d / old
    if not src.exists():
        raise ValueError(f"文件不存在: {old_name}")
    dst = d / new
    if dst.exists():
        raise ValueError(f"目标文件已存在: {new_name}")
    src.rename(dst)
    return {"ok": True, "old_name": old, "new_name": new}


def delete_output(project: str, kind: str, filename: str) -> dict:
    _validate_kind(kind)
    fname = _validate_filename(filename)

    if _in_db(project, kind, fname):
        from backend.services.artifact_store import delete as _db_delete
        ok = _db_delete(project, kind, fname)
        if not ok:
            raise ValueError(f"文件不存在: {filename}")
        return {"ok": True, "name": fname}

    d = _dir_for(project, kind)
    target = d / fname
    if not target.exists():
        raise ValueError(f"文件不存在: {filename}")
    target.unlink()
    return {"ok": True, "name": fname}