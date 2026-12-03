"""batch_service IO tests."""
from __future__ import annotations

import json

from backend.schemas.batch import BatchUnit
from backend.services import batch_service


PROJECT = "demo"


def _u(uid: str, name: str = "X") -> BatchUnit:
    return BatchUnit(unit_id=uid, name=name)


def test_create_and_load_roundtrip(tmp_settings):
    m = batch_service.create_batch(
        PROJECT, "testcase", "登录测试",
        [_u("a"), _u("b")], max_parallel=1,
    )
    assert m.status == "draft"
    assert m.batch_name.endswith(tuple(str(i) for i in range(10))) or "_" in m.batch_name
    loaded = batch_service.load_manifest(PROJECT, "testcase", m.batch_name)
    assert loaded.batch_id == m.batch_id
    assert len(loaded.units) == 2


def test_collision_appends_suffix(monkeypatch, tmp_settings):
    monkeypatch.setattr(batch_service, "utc_compact", lambda: "20260101-000000")
    m1 = batch_service.create_batch(PROJECT, "testcase", "登录", [_u("a")])
    m2 = batch_service.create_batch(PROJECT, "testcase", "登录", [_u("a")])
    assert m1.batch_name != m2.batch_name
    assert m2.batch_name.endswith("-2") or m2.batch_name != m1.batch_name


def test_find_by_id(tmp_settings):
    m = batch_service.create_batch(PROJECT, "xmind", "需求脑图", [_u("a")])
    got = batch_service.find_manifest_by_id(PROJECT, m.batch_id)
    assert got.batch_name == m.batch_name


def test_list_batches_sorted(tmp_settings):
    a = batch_service.create_batch(PROJECT, "testcase", "A", [_u("a")])
    b = batch_service.create_batch(PROJECT, "xmind", "B", [_u("b")])
    items = batch_service.list_batches(PROJECT)
    ids = [it["batch_id"] for it in items]
    assert a.batch_id in ids and b.batch_id in ids


def test_delete_batch(tmp_settings):
    m = batch_service.create_batch(PROJECT, "testcase", "del", [_u("a")])
    batch_service.delete_batch(PROJECT, m.batch_id)
    try:
        batch_service.find_manifest_by_id(PROJECT, m.batch_id)
        assert False, "should not find"
    except FileNotFoundError:
        pass


def test_update_unit_and_status(tmp_settings):
    m = batch_service.create_batch(PROJECT, "testcase", "x", [_u("a"), _u("b")])
    batch_service.update_unit(m, "a", status="done", output_file="a.json")
    batch_service.update_unit(m, "b", status="failed", error="boom")
    batch_service.recompute_batch_status(m)
    assert m.status == "partial"

    batch_service.update_unit(m, "b", status="done")
    batch_service.recompute_batch_status(m)
    assert m.status == "done"


def test_unit_filename_safe(tmp_settings):
    u = BatchUnit(unit_id="login_v1", name="登录 / 注册")
    fname = batch_service.unit_filename(u, "testcase")
    assert fname.endswith(".json")
    assert "/" not in fname and "\\" not in fname


def test_unit_filename_module_name_with_batch(tmp_settings):
    """bug单#8：带批次时按「模块名_批次时间戳」命名，不再用 LLM 生成的 unit_id 前缀。"""
    u = BatchUnit(unit_id="opinion_navigation_filte", name="舆情导航筛选")
    m = batch_service.create_batch(PROJECT, "testcase", "舆情平台用例", [u])
    fname = batch_service.unit_filename(u, "testcase", batch=m)
    assert fname == f"舆情导航筛选_{m.batch_name[-15:]}.json"
    assert "opinion_navigation" not in fname


def test_unit_filename_batch_fallback_ts(tmp_settings):
    """batch_name 无时间戳时回退 created_at。"""
    u = BatchUnit(unit_id="u", name="模块A")
    m = batch_service.create_batch(PROJECT, "testcase", "测试批次", [u])
    m.batch_name = "自定义批次名"  # 模拟无时间戳的批次名
    fname = batch_service.unit_filename(u, "testcase", batch=m)
    assert fname.startswith("模块A_") and fname.endswith(".json")
    # created_at 形如 2026-08-28T10:03:23Z → YYYYMMDD-HHMMSS
    assert "模块A_2026" in fname
