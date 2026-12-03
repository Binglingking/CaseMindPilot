from __future__ import annotations

import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

from backend.config import settings
from backend.core import folders as folders_store
from backend.core.file_scanner import scan_folder
from backend.core.parser import SUPPORTED_EXTS


def list_folders_with_stats(project: str) -> list[dict]:
    """Summary only — no files array to keep payload light.

    K8s 部署：文件夹路径可能指向虚拟路径（如 "uploads://project"），
    此时统计从 DB 取（document_store.list_docs）。
    本地开发：保持原有 os.walk 行为。
    """
    from backend.services import document_store

    out = []
    for f in folders_store.list_folders(project):
        p = Path(f)
        # 用统一判定（兼容历史畸形路径），而非脆弱的字符串前缀比较——
        # 历史实现因 Path 归一化吃掉斜杠，导致虚拟目录统计恒为 0
        if folders_store.is_virtual_path(f):
            # 虚拟文件夹：从 DB 统计
            docs = document_store.list_current_docs(project)
            by_ext: dict = {}
            total_size = 0
            for d in docs:
                ext = f".{d['ext']}" if d['ext'] else "(no-ext)"
                by_ext[ext] = by_ext.get(ext, 0) + 1
                total_size += d.get("size", 0)
            out.append({
                "path": f,
                "exists": True,
                "file_count": len(docs),
                "total_size": total_size,
                "by_ext": by_ext,
            })
        elif p.exists():
            files = scan_folder(f) if p.exists() else []
            by_ext = Counter((Path(x.rel_path).suffix.lower() or "(no-ext)") for x in files)
            total_size = sum(x.size for x in files)
            out.append({
                "path": f,
                "exists": True,
                "file_count": len(files),
                "total_size": total_size,
                "by_ext": dict(by_ext),
            })
        else:
            out.append({
                "path": f,
                "exists": False,
                "file_count": 0,
                "total_size": 0,
                "by_ext": {},
            })
    return out


def list_files_of_folder(project: str, path: str) -> dict:
    """Detailed files for ONE configured folder. Validates path is registered."""
    raw_registered = folders_store.list_folders(project)
    if folders_store.is_virtual_path(path):
        from datetime import datetime
        from backend.services.document_store import list_current_docs

        if folders_store.normalize_folder_path(path) not in {
            folders_store.normalize_folder_path(root) for root in raw_registered
        }:
            raise ValueError(f"Path not registered for project: {path}")
        docs = sorted(list_current_docs(project), key=lambda doc: doc["filename"].casefold())
        files = [{
            "name": doc["filename"], "rel_path": doc["filename"],
            "abs_path": f"{path}/{doc['filename']}", "virtual": True, "doc_id": doc["doc_id"],
            "ext": f".{doc['ext']}" if doc["ext"] else "", "size": doc["size"],
            "mtime": datetime.fromisoformat(doc["uploaded_at"].replace("Z", "+00:00")).timestamp(),
        } for doc in docs]
        return {"path": path, "exists": True, "count": len(files),
                "total_size": sum(file["size"] for file in files), "files": files}

    registered = [str(Path(f).resolve()) for f in raw_registered]
    requested = str(Path(path).resolve())
    if requested not in registered:
        # fallback: compare raw strings too (Windows case / separator quirks)
        if path not in raw_registered and requested not in raw_registered:
            raise ValueError(f"Path not registered for project: {path}")

    p = Path(path)
    if not p.exists():
        return {"path": path, "exists": False, "files": []}

    files = scan_folder(path)
    items = []
    for x in files:
        fp = Path(x.path)
        items.append({
            "name": fp.name,
            "rel_path": x.rel_path.replace("\\", "/"),
            "abs_path": x.path,
            "ext": (fp.suffix.lower() or "(no-ext)"),
            "size": int(x.size),
            "mtime": float(x.mtime),
        })
    items.sort(key=lambda r: r["rel_path"].lower())
    return {
        "path": path,
        "exists": True,
        "count": len(items),
        "total_size": sum(i["size"] for i in items),
        "files": items,
    }


def add_folder(project: str, path: str) -> dict:
    p = Path(path).expanduser()
    if not p.exists():
        raise ValueError(f"Path does not exist: {p}")
    if not p.is_dir():
        raise ValueError(f"Path is not a directory: {p}")
    folders = folders_store.add_folder(project, str(p))
    return {"folders": folders}


def remove_folder(project: str, path: str) -> dict:
    folders = folders_store.remove_folder(project, path)
    return {"folders": folders}


def _uploaded_document(project: str, path: str) -> dict | None:
    from backend.services.document_store import list_current_docs

    parent, _, filename = folders_store.normalize_folder_path(path).rpartition("/")
    roots = {folders_store.normalize_folder_path(root) for root in folders_store.list_folders(project)}
    if parent != f"uploads://{project}" or parent not in roots:
        return None
    return next((doc for doc in list_current_docs(project) if doc["filename"] == filename), None)


def read_requirement_document(project: str, path: str) -> str:
    from backend.core.parser import parse_bytes, parse_file
    from backend.core.project import project_manager, sanitize_name
    from backend.services import document_store

    if folders_store.is_virtual_path(path):
        document = _uploaded_document(project, path)
        if document is None:
            raise FileNotFoundError("项目上传目录里没有该文档")
        contents = document_store.read(project, document["doc_id"])
        if contents is None:
            raise FileNotFoundError("上传文档已不可用")
        return parse_bytes(document["filename"], contents)

    target = Path(path).resolve(strict=True)
    roots = [Path(root).resolve() for root in folders_store.list_folders(project)
             if not folders_store.is_virtual_path(root)]
    roots.append((project_manager.root_docs / sanitize_name(project)).resolve())
    if not target.is_file() or not any(target.is_relative_to(root) for root in roots):
        raise ValueError("引用文件不在该项目的资料目录中")
    return parse_file(target)


def open_file(project: str, path: str) -> dict:
    """Open a local file with the OS default application. Guarded to registered
    project folders so an attacker can't make us open arbitrary system files."""
    if folders_store.is_virtual_path(path):
        from backend.core.project import project_manager
        from backend.services import document_store

        document = _uploaded_document(project, path)
        if document is None:
            raise ValueError("项目上传目录里没有该文档")
        content = document_store.read(project, document["doc_id"])
        if content is None:
            raise ValueError("上传文档已不可用")
        destination = project_manager.mem_dir(project) / "opened" / document["doc_id"]
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / Path(document["filename"]).name
        if not target.exists():
            target.write_bytes(content)
        return _open_local_path(target)

    target = Path(path).resolve()
    if not target.exists():
        raise ValueError(f"File does not exist: {target}")
    if not target.is_file():
        raise ValueError(f"Not a file: {target}")

    registered = [Path(f).resolve() for f in folders_store.list_folders(project)
                  if not folders_store.is_virtual_path(f)]
    if not registered:
        raise ValueError("项目尚未配置任何目录，不允许打开任意文件。")
    allowed = False
    for root in registered:
        try:
            target.relative_to(root)
            allowed = True
            break
        except ValueError:
            continue
    if not allowed:
        raise ValueError(
            "安全拒绝：目标文件不在该项目任何已注册目录之内。"
        )

    return _open_local_path(target)


def _open_local_path(target: Path) -> dict:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception as e:
        raise RuntimeError(f"打开文件失败：{e}") from e
    return {"ok": True, "path": str(target)}


def upload_files(project: str, files: list[tuple[str, bytes]]) -> dict:
    """Upload requirement doc files to DB (MySQL uploaded_documents table).

    K8s 单容器部署无 PVC，文件内容存入 MySQL 而非本地磁盘。
    本地文件夹扫描功能通过 feature flag 控制（K8s 里禁用）。

    Args:
        project: project name
        files: list of (filename, content_bytes)

    Returns:
        dict with uploaded count, skipped count, doc_ids
    """
    from backend.services import document_store

    uploaded = []
    skipped = []
    for filename, content in files:
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
        ext = Path(filename).suffix.lower()
        if ext not in SUPPORTED_EXTS:
            skipped.append(filename)
            continue
        result = document_store.upload(project, filename, content)
        if result["existed"]:
            skipped.append(filename)
        else:
            uploaded.append(filename)

    # Auto-register "uploads" as a virtual folder（K8s 里用固定路径）
    registered = folders_store.list_folders(project)
    virtual_folder = f"uploads://{project}"
    already_registered = virtual_folder in registered
    if not already_registered and uploaded:
        folders_store.add_folder(project, virtual_folder)

    return {
        "uploaded": len(uploaded),
        "skipped": len(skipped),
        "uploaded_names": uploaded,
        "skipped_names": skipped,
        "folder": virtual_folder,
    }
