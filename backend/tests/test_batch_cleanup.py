"""bug单#19：服务重启后的僵尸批次清理（batch_service.cleanup_interrupted_batches）。

生成由浏览器 SSE 驱动，服务重启时仍为 running 的单元已无执行方 →
统一标记 failed（注明可继续生成），批次状态重算。
"""
from __future__ import annotations

from backend.core.project import project_manager
from backend.schemas.batch import BatchUnit
from backend.services import batch_service


PROJECT = "zombie_demo"


def _u(uid: str, name: str = "X") -> BatchUnit:
    return BatchUnit(unit_id=uid, name=name)


def test_cleanup_marks_running_units_failed(tmp_settings):
    m = batch_service.create_batch(PROJECT, "testcase", "登录", [_u("a"), _u("b")])
    batch_service.update_unit(m, "a", status="done", output_file="a.json")
    batch_service.update_unit(m, "b", status="running")
    batch_service.recompute_batch_status(m)
    batch_service.save_manifest(m)

    cleaned = batch_service.cleanup_interrupted_batches(PROJECT)
    assert [c["batch_id"] for c in cleaned] == [m.batch_id]
    assert cleaned[0]["interrupted_units"] == 1

    loaded = batch_service.load_manifest(PROJECT, "testcase", m.batch_name)
    ub = next(u for u in loaded.units if u.unit_id == "b")
    assert ub.status == "failed"
    assert "中断" in (ub.error or "")
    assert loaded.status == "partial"


def test_cleanup_skips_healthy_batches(tmp_settings):
    m = batch_service.create_batch(PROJECT, "testcase", "健康", [_u("a")])
    batch_service.update_unit(m, "a", status="done", output_file="a.json")
    batch_service.recompute_batch_status(m)
    batch_service.save_manifest(m)

    assert batch_service.cleanup_interrupted_batches(PROJECT) == []
    loaded = batch_service.load_manifest(PROJECT, "testcase", m.batch_name)
    assert loaded.status == "done"


def test_cleanup_sweeps_all_projects_and_kinds(tmp_settings):
    # 全量扫描按 docs/ 目录发现项目，先建目录
    for name in ("projA", "projB"):
        (project_manager.root_docs / name).mkdir(parents=True, exist_ok=True)

    m1 = batch_service.create_batch("projA", "testcase", "q", [_u("a", "M1")])
    batch_service.update_unit(m1, "a", status="running")
    batch_service.save_manifest(m1)
    m2 = batch_service.create_batch("projB", "xmind", "q", [_u("a", "M1")])
    batch_service.update_unit(m2, "a", status="running")
    batch_service.save_manifest(m2)

    cleaned = batch_service.cleanup_interrupted_batches()
    ids = {c["batch_id"] for c in cleaned}
    assert m1.batch_id in ids and m2.batch_id in ids
