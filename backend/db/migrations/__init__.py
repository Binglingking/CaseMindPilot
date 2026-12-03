"""Alembic migrations 目录。

`_has_migrations()` 让 `session.ensure_schema` 判断是否走 alembic 路径。
测试环境使用 in-memory engine 时，不必走 alembic（直接 create_all 即可）。
"""
from __future__ import annotations

from pathlib import Path


def _has_migrations() -> bool:
    """当前目录下 versions/ 里存在至少一个 migration 文件才返回 True。"""
    versions_dir = Path(__file__).parent / "versions"
    if not versions_dir.exists():
        return False
    for entry in versions_dir.iterdir():
        if entry.is_file() and entry.suffix == ".py" and entry.name != "__init__.py":
            return True
    return False
