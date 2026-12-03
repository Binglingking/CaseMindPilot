"""任务注册器 + GET /api/tasks 聚合（bug单#22）。"""
from __future__ import annotations

import pytest

from backend.services import task_registry


@pytest.fixture(autouse=True)
def _clean_registry():
    task_registry._tasks.clear()
    yield
    task_registry._tasks.clear()


def test_register_snapshot_shape():
    t = task_registry.register("t1", "proj", "testcase", "生成测试用例", question="登录", total=3)
    assert t["status"] == "running"
    assert t["done"] == 0 and t["failed"] == 0
    items = task_registry.list_tasks("proj")
    assert len(items) == 1
    assert items[0]["task_id"] == "t1"
    assert items[0]["label"] == "生成测试用例"
    assert "_last_update" not in items[0]


def test_update_only_when_running_and_field_whitelist():
    task_registry.register("t1", "proj", "testcase", "生成测试用例")
    task_registry.update("t1", progress=50, done=1, status="done")  # status 不可经 update 修改
    t = task_registry.get("t1")
    assert t["progress"] == 50 and t["done"] == 1
    assert t["status"] == "running"
    task_registry.update("missing", progress=1)  # 不存在不报错


def test_finish_and_ttl_prune(monkeypatch):
    task_registry.register("t1", "proj", "qa", "AI 问答")
    task_registry.finish("t1", status="done", message="ok")
    assert task_registry.get("t1")["status"] == "done"
    # 二次 finish 无效（已非 running）
    task_registry.finish("t1", status="failed")
    assert task_registry.get("t1")["status"] == "done"

    # 超 TTL 清理
    t = task_registry._tasks["t1"]
    t["ended_at"] = t["ended_at"] - (task_registry.FINISHED_TTL + 1)
    task_registry.prune()
    assert task_registry.get("t1") is None


def test_stale_running_marked_interrupted():
    task_registry.register("t1", "proj", "xmind", "生成 XMind")
    t = task_registry._tasks["t1"]
    t["started_at"] -= task_registry.STALE_SECONDS + 1
    task_registry.prune()
    got = task_registry.get("t1")
    assert got["status"] == "interrupted"
    assert "中断" in got["message"]


def test_interrupt_marks_status():
    task_registry.register("t1", "proj", "case_review", "用例评审")
    task_registry.interrupt("t1")
    assert task_registry.get("t1")["status"] == "interrupted"


def test_list_tasks_sorted_and_filtered():
    task_registry.register("a", "p1", "qa", "AI 问答")
    task_registry.register("b", "p2", "qa", "AI 问答")
    task_registry.register("c", "p1", "testcase", "生成测试用例")
    assert {t["task_id"] for t in task_registry.list_tasks("p1")} == {"a", "c"}


# ---------- GET /api/tasks 聚合 ----------

from fastapi.testclient import TestClient

from backend.api.routes_tasks import router as tasks_router


def _client() -> TestClient:
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(tasks_router, prefix="/api")
    return TestClient(app)


def test_api_tasks_aggregates_registry(monkeypatch):
    task_registry.register("t1", "proj", "testcase", "生成测试用例", total=5)
    task_registry.update("t1", done=2, progress=40)
    task_registry.finish("t1", "done", "ok")

    client = _client()
    data = client.get("/api/tasks", params={"project": "proj"}).json()
    ids = {t["task_id"] for t in data["tasks"]}
    assert "t1" in ids
    row = next(t for t in data["tasks"] if t["task_id"] == "t1")
    assert row["status"] == "done" and row["progress"] == 40


def test_api_tasks_batch_running_without_sse_is_interrupted(monkeypatch, tmp_path):
    """manifest 仍 running 且注册器无条目 → 聚合为 interrupted（防呆）。"""
    from backend.services import batch_service

    proj = "batch_tasks_proj"
    manifest = batch_service.create_batch(
        project=proj, kind="testcase", question="登录模块",
        units=[], llm_model="m", llm_base_url=None,
    )
    manifest.status = "running"
    batch_service.save_manifest(manifest)
    try:
        client = _client()
        data = client.get("/api/tasks", params={"project": proj}).json()
        row = next((t for t in data["tasks"] if t["task_id"] == f"batch:{manifest.batch_id}"), None)
        assert row is not None
        assert row["status"] == "interrupted"
    finally:
        batch_service.delete_batch(proj, manifest.batch_id)


def test_api_tasks_batch_finished_within_ttl(monkeypatch):
    from backend.services import batch_service

    proj = "batch_tasks_done_proj"
    manifest = batch_service.create_batch(
        project=proj, kind="xmind", question="脑图",
        units=[], llm_model="m", llm_base_url=None,
    )
    manifest.status = "done"
    batch_service.save_manifest(manifest)
    try:
        client = _client()
        data = client.get("/api/tasks", params={"project": proj}).json()
        row = next((t for t in data["tasks"] if t["task_id"] == f"batch:{manifest.batch_id}"), None)
        assert row is not None
        assert row["status"] == "done"
    finally:
        batch_service.delete_batch(proj, manifest.batch_id)


# ---------- 一键清理（bug单#26） ----------

def test_clear_finished_keeps_running():
    task_registry.register("r1", "p", "qa", "运行中")
    task_registry.register("d1", "p", "qa", "已完成")
    task_registry.finish("d1", "done")
    task_registry.register("f1", "p", "qa", "已失败")
    task_registry.fail("f1", "boom")

    cleared = task_registry.clear_finished()
    assert cleared == 2
    assert task_registry.get("r1") is not None
    assert task_registry.get("r1")["status"] == "running"
    assert task_registry.get("d1") is None
    assert task_registry.get("f1") is None


def test_api_tasks_clear_endpoint():
    task_registry.register("r1", "p", "qa", "运行中")
    task_registry.register("d1", "p", "qa", "已完成")
    task_registry.finish("d1", "done")

    client = _client()
    resp = client.post("/api/tasks/clear")
    assert resp.status_code == 200
    assert resp.json()["cleared"] == 1
    # 清理后只剩运行中任务
    ids = {t["task_id"] for t in client.get("/api/tasks", params={"project": "p"}).json()["tasks"]}
    assert ids == {"r1"}
