"""虚拟文件夹路径回归（缺陷修复：uploads:// 被 Path 归一化吃掉斜杠）。

历史缺陷：folders.add_folder 对所有路径统一 Path().resolve()，把
"uploads://proj" 变成带盘符前缀的 "uploads:\proj" 形态，导致
folder_service 的 startswith("uploads://") 判空、虚拟目录统计恒为 0。

修复要求（用户强调）：**不得影响历史已有文件**——只修路径字符串，
不移动/删除任何文件内容。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.folders import (
    is_virtual_path,
    normalize_folder_path,
    repair_legacy_virtual_paths,
    virtual_project,
)


# ---------- 路径识别与归一化 ----------

@pytest.mark.parametrize("raw,proj", [
    ("uploads://Udata", "Udata"),
    ("uploads:\\Udata", "Udata"),                         # 畸形（相对）
    ("D:\\CaseMindPilot\\uploads:\\Udata", "Udata"),   # 畸形（绝对）
])
def test_virtual_project_recognizes_all_forms(raw, proj):
    assert virtual_project(raw) == proj
    assert is_virtual_path(raw) is True


@pytest.mark.parametrize("raw", [
    "D:\\CaseMindPilot\\docs\\AI舆情",
    "C:\\tmp\\something",
    "",
    "/var/data/docs",
])
def test_real_paths_not_treated_as_virtual(raw):
    assert virtual_project(raw) is None
    assert is_virtual_path(raw) is False


def test_normalize_keeps_virtual_double_slash():
    """核心断言：虚拟路径必须保留双斜杠（否则统计永远为 0）。"""
    assert normalize_folder_path("uploads://Udata") == "uploads://Udata"
    # 畸形形态被还原
    assert normalize_folder_path("D:\\x\\uploads:\\Udata") == "uploads://Udata"
    # 真实路径仍做绝对化，行为不变
    assert Path(normalize_folder_path(".")).is_absolute()


# ---------- 历史数据兼容（不碰文件）----------

def test_repair_migration_fixes_legacy_rows(tmp_settings):
    """迁移应把畸形行改成正确形态，且不动真实路径行。"""
    from backend.core import folders as fs
    from backend.db.models import SourceFolder

    fs.add_folder("Udata", "D:\\CaseMindPilot\\docs\\Udata")  # 真实路径
    # 直接塞一条历史畸形行（模拟旧库）
    from backend.db.session import session_scope
    with session_scope() as s:
        s.add(SourceFolder(project="Udata", path="D:\\CaseMindPilot\\uploads:\\Udata"))

    result = repair_legacy_virtual_paths()
    assert result["scanned"] >= 2
    repaired_new = [r[2] for r in result["repaired"]]
    assert "uploads://Udata" in repaired_new

    paths = fs.list_folders("Udata")
    assert "uploads://Udata" in paths
    assert not any("uploads:" in p and not p.startswith("uploads://") for p in paths)
    # 真实路径行原样保留
    assert any(p.endswith("docs\\Udata") or p.endswith("docs/Udata") for p in paths)


def test_repair_migration_is_idempotent(tmp_settings):
    """重复执行不出错、不产生重复行。"""
    from backend.core import folders as fs
    from backend.db.session import session_scope
    from backend.db.models import SourceFolder

    fs.add_folder("Udata", "D:\\CaseMindPilot\\docs\\Udata")  # 先建项目（外键）
    with session_scope() as s:
        s.add(SourceFolder(project="Udata", path="uploads:\\Udata"))

    first = repair_legacy_virtual_paths()
    second = repair_legacy_virtual_paths()
    assert len(first["repaired"]) >= 1
    assert second["repaired"] == []  # 第二次无事可做

    paths = fs.list_folders("Udata")
    assert paths.count("uploads://Udata") == 1


def test_add_folder_accepts_virtual_and_keeps_form(tmp_settings):
    """新增虚拟文件夹时不得被归一化扭曲。"""
    from backend.core import folders as fs
    fs.add_folder("Udata", "uploads://Udata")
    assert "uploads://Udata" in fs.list_folders("Udata")


def test_folder_stats_counts_uploaded_docs(tmp_settings):
    """修复后目录统计应反映真实上传文档数（此前恒为 0）。"""
    from backend.core import folders as fs
    from backend.services import document_store
    from backend.services.folder_service import list_folders_with_stats

    fs.add_folder("Udata", "D:\\CaseMindPilot\\docs\\Udata")  # 先建项目（外键）
    document_store.upload("Udata", "需求.md", "# 需求\n内容".encode("utf-8"))
    from backend.db.session import session_scope
    from backend.db.models import SourceFolder
    with session_scope() as s:
        s.add(SourceFolder(project="Udata", path="uploads:\\Udata"))  # 故意用畸形形态入库

    stats = list_folders_with_stats("Udata")
    virtual = [s for s in stats if "uploads:" in s["path"]]
    assert virtual, "应存在虚拟目录条目"
    assert virtual[0]["file_count"] >= 1, "虚拟目录统计不得为 0"
    assert virtual[0]["exists"] is True
