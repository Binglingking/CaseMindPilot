"""Per-project list of local folders (SQLite)."""
from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import delete, select

from backend.db.models import Project, SourceFolder
from backend.db.session import session_scope


# 虚拟文件夹前缀（K8s 部署的上传目录，不落本地文件系统）
VIRTUAL_PREFIX = "uploads://"

# 历史畸形路径：Path().resolve() 会把 "uploads://proj" 的单引号斜杠吃掉，
# 变成 "uploads:<单斜杠>proj" 或带盘符前缀的形态，这里统一识别并还原。
_VIRTUAL_LOOSE_RE = re.compile(r"^(?:.*[\\/])?uploads:[\\/]*(?P<proj>.+)$")


def is_virtual_path(path: str) -> bool:
    """是否为虚拟文件夹路径（含历史畸形形态）。"""
    return virtual_project(path) is not None


def virtual_project(path: str) -> str | None:
    """从虚拟路径中取出项目名；非虚拟路径返回 None。

    同时兼容三种形态：
      - 正确：        uploads://<项目>
      - 畸形（相对）： uploads:<单斜杠><项目>
      - 畸形（绝对）： <盘符前缀>uploads:<单斜杠><项目>
    """
    if not path:
        return None
    text = str(path).replace("\\", "/")
    if text.startswith(VIRTUAL_PREFIX):
        name = text[len(VIRTUAL_PREFIX):]
        return name or None
    m = _VIRTUAL_LOOSE_RE.match(text)
    if m:
        name = (m.group("proj") or "").strip("/\\")
        return name or None
    return None


def normalize_folder_path(path: str) -> str:
    """路径归一化：虚拟路径原样保留双斜杠，真实路径才做绝对化。

    这里刻意区分处理——历史实现对所有路径统一 Path().resolve()，
    把 uploads:// 的第二个斜杠吃掉了，导致虚拟目录统计永远为 0。
    """
    project = virtual_project(path)
    if project is not None:
        return f"{VIRTUAL_PREFIX}{project}"
    return str(Path(path).resolve())


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


def list_folders(project: str) -> list[str]:
    with session_scope() as session:
        rows = session.scalars(
            select(SourceFolder.path)
            .where(SourceFolder.project == project)
            .order_by(SourceFolder.path)
        ).all()
        return list(rows)


def save_folders(project: str, folders: list[str]) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        session.execute(delete(SourceFolder).where(SourceFolder.project == project))
        for path in sorted(set(folders)):
            session.add(SourceFolder(project=project, path=path))


def add_folder(project: str, path: str) -> list[str]:
    path = normalize_folder_path(path)
    with session_scope() as session:
        _ensure_project(session, project)
        existing = session.get(SourceFolder, {"project": project, "path": path})
        if existing is None:
            session.add(SourceFolder(project=project, path=path))
    return list_folders(project)


def remove_folder(project: str, path: str) -> list[str]:
    path_norm = normalize_folder_path(path)
    with session_scope() as session:
        row = session.get(SourceFolder, {"project": project, "path": path_norm})
        if row is not None:
            session.delete(row)
    return list_folders(project)

def repair_legacy_virtual_paths() -> dict:
    """就地修正历史畸形虚拟路径（幂等，可重复执行）。

    只改 source_folders 表里的**路径字符串**，绝不移动/删除任何文件——
    历史数据本体（uploads/Documents 表里的文档内容、真实目录下的文件）
    完全不受影响。

    返回 {"scanned": n, "repaired": [(project, old, new), ...]}
    """
    repaired: list[tuple[str, str, str]] = []
    scanned = 0
    with session_scope() as session:
        rows = session.scalars(select(SourceFolder)).all()
        scanned = len(rows)
        for row in rows:
            project = virtual_project(row.path)
            if project is None:
                continue
            fixed = f"{VIRTUAL_PREFIX}{project}"
            if row.path == fixed:
                continue  # 已是正确形态
            # 主键含 project+path，改路径等价于换一条记录：删旧插新
            session.delete(row)
            session.flush()
            if session.get(SourceFolder, {"project": row.project, "path": fixed}) is None:
                session.add(SourceFolder(project=row.project, path=fixed))
            repaired.append((row.project, row.path, fixed))
    return {"scanned": scanned, "repaired": repaired}
