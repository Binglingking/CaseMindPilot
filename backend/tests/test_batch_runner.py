"""批量生成事件流回归测试。

覆盖 bug单#1：unit_started 时序颠倒 + 事件缺顶层 status 字段，
导致前端把已完成模块一直显示"生成中"、进度恒为 0/16。
"""
from __future__ import annotations

from backend.agents.case_gen.unit_generator import UnitGenResult
from backend.schemas.batch import BatchUnit
from backend.services import batch_runner, batch_service

PROJECT = "batch_runner_proj"


def _fake_gen(monkeypatch, results):
    """monkeypatch _run_one_unit，按 unit_id 返回预置结果。"""
    def fake_run_one(manifest, unit, *args, **kwargs):
        return results[unit.unit_id]
    monkeypatch.setattr(batch_runner, "_run_one_unit", fake_run_one)


def test_run_batch_serial_event_order(tmp_settings, monkeypatch):
    from backend.core.project import project_manager
    project_manager.create(PROJECT)

    units = [
        BatchUnit(unit_id="u1", name="模块一"),
        BatchUnit(unit_id="u2", name="模块二"),
        BatchUnit(unit_id="u3", name="模块三"),
    ]
    manifest = batch_service.create_batch(PROJECT, "testcase", "登录模块测试用例", units)
    results = {
        "u1": UnitGenResult(unit_id="u1", success=True, cases=[{"case": 1}]),
        "u2": UnitGenResult(unit_id="u2", success=False, error="boom"),
        "u3": UnitGenResult(unit_id="u3", success=True, cases=[{"case": 2}, {"case": 3}]),
    }
    _fake_gen(monkeypatch, results)

    events = list(batch_runner.run_batch(manifest, None))
    kinds = [e["event"] for e in events]
    # 串行时序：u1 开始→完成，u2 开始→失败，u3 开始→完成，最后 batch_done
    assert kinds == [
        "batch_started",
        "unit_started", "unit_done",
        "unit_started", "unit_failed",
        "unit_started", "unit_done",
        "batch_done",
    ]
    # 完成事件带顶层 status / output_file / case_count（前端补丁字段）
    done_ev = events[2]
    assert done_ev["status"] == "done"
    assert done_ev["case_count"] == 1
    assert done_ev["output_file"]
    fail_ev = events[4]
    assert fail_ev["status"] == "failed"
    assert "boom" in fail_ev["error"]

    # manifest 状态正确（前端展示 3/3 的数据源）
    saved = batch_service.load_manifest(manifest.project, manifest.kind, manifest.batch_name)
    by_id = {u.unit_id: u for u in saved.units}
    assert by_id["u1"].status == "done"
    assert by_id["u2"].status == "failed"
    assert by_id["u3"].status == "done"
    assert saved.status == "partial"


def test_run_batch_serial_one_at_a_time(tmp_settings, monkeypatch):
    """串行模式下，unit_started 必须在下一个单元开始前到达：
    前一单元未完成时，下一单元不得提前进入 running。"""
    from backend.core.project import project_manager
    project_manager.create(PROJECT)

    events_seen = []

    def fake_run_one(manifest, unit, *args, **kwargs):
        # 执行时检查：自己应该是当前唯一 running 单元
        running = [u.unit_id for u in manifest.units if u.status == "running"]
        events_seen.append((unit.unit_id, running))
        return UnitGenResult(unit_id=unit.unit_id, success=True, cases=[{"c": 1}])

    monkeypatch.setattr(batch_runner, "_run_one_unit", fake_run_one)

    units = [BatchUnit(unit_id="a", name="A"), BatchUnit(unit_id="b", name="B")]
    manifest = batch_service.create_batch(PROJECT, "testcase", "并行度1测试", units)
    list(batch_runner.run_batch(manifest, None))

    assert events_seen == [("a", ["a"]), ("b", ["b"])], \
        f"串行执行时应只有一个 running 单元: {events_seen}"


def test_run_batch_parallel_marks_all_running(tmp_settings, monkeypatch):
    """并行模式：全部单元提交时标记 running 并推送 started。"""
    from backend.core.project import project_manager
    project_manager.create(PROJECT)

    started_seen = []

    def fake_run_one(manifest, unit, *args, **kwargs):
        started_seen.append((unit.unit_id, unit.status))
        return UnitGenResult(unit_id=unit.unit_id, success=True, cases=[])

    monkeypatch.setattr(batch_runner, "_run_one_unit", fake_run_one)

    units = [BatchUnit(unit_id=f"p{i}", name=f"P{i}") for i in range(3)]
    manifest = batch_service.create_batch(
        PROJECT, "xmind", "并行批次测试", units, max_parallel=2,
    )
    events = list(batch_runner.run_batch(manifest, None))
    started = [e for e in events if e["event"] == "unit_started"]
    assert len(started) == 3, "并行模式下每个单元都应收到 unit_started"

    saved = batch_service.load_manifest(manifest.project, manifest.kind, manifest.batch_name)
    assert all(u.status == "done" for u in saved.units)
    assert saved.status == "done"