"""平台融合计划 M1 第二轮回归：删除联动（M1-1 第 3 点）、反向同步（M1-2）、
项目密码覆盖 ATP 端点（M1-6）。三者均为 🔴 项，2026-09-20 经用户确认。

覆盖：
  - M1-1：统计将删数据量；级联清理 ATP 数据（含无 project_id 的子表）；
          清理失败不影响 CaseMind 删除流程
  - M1-6：ATP 端点带项目头/查询串时受密码保护；无项目身份时放行；密钥正确则通过

（M1-2「按文件整批同步到 CaseMind」已随需求管理下线删除。）
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient


@pytest.fixture
def atp_session_factory(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    eng = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _seed_full_project(factory, project="p1", suffix=""):
    """造一份「环境配置 + 接口文档 + 用例 + 步骤 + 执行 + 结果 + Bug」的完整数据。"""
    from backend.db.models_atp import (
        ATPProject, ApiSpec, Bug, CaseStep, TestCase, TestResult, TestRun,
    )

    async def _seed():
        async with factory() as s:
            s.add(ATPProject(id=f"env1{suffix}", name=project, project_name=project,
                             base_url="http://x.local"))
            s.add(ApiSpec(id=f"api1{suffix}", project_id=project, name="接口文档"))
            s.add(TestCase(id=f"c1{suffix}", project_id=project,
                           title="用例A", case_type="WEB",
                           exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]'))
            s.add(CaseStep(id=f"st1{suffix}", case_id=f"c1{suffix}", step_no=1, action="点一下"))
            s.add(TestRun(id=f"run1{suffix}", project_id=project, name="执行A",
                          case_ids_json=json.dumps([f"c1{suffix}"])))
            s.add(TestResult(id=f"res1{suffix}", run_id=f"run1{suffix}", case_id=f"c1{suffix}"))
            s.add(Bug(id=f"b1{suffix}", project_id=project, title="BugA",
                      severity="P2", status="OPEN"))
            await s.commit()
    asyncio.run(_seed())


# ---------- M1-1 第 3 点：统计 + 级联清理 ----------

def test_count_project_data_reports_all_tables(atp_session_factory):
    from backend.aitestpilot.project_purge import count_project_data

    _seed_full_project(atp_session_factory)
    counts = count_project_data("p1")
    assert counts["project_env"] == 1
    assert counts["api_specs"] == 1
    assert counts["test_cases"] == 1
    assert counts["test_runs"] == 1
    assert counts["bugs"] == 1


def test_count_project_data_empty_for_unknown(atp_session_factory):
    from backend.aitestpilot.project_purge import count_project_data

    _seed_full_project(atp_session_factory)
    assert count_project_data("ghost") == {}


def test_purge_removes_project_data_and_children(atp_session_factory):
    """级联清理：直接归属行 + 无 project_id 的子表（case_steps / test_results）。"""
    from backend.aitestpilot.project_purge import purge_project_data
    from backend.db.models_atp import CaseStep, TestResult, TestCase, TestRun

    _seed_full_project(atp_session_factory)
    result = purge_project_data("p1")

    assert result["ok"] is True
    counts = result["counts"]
    assert counts["test_cases"] == 1
    assert counts["case_steps"] == 1  # 子表按父 id 反查清理
    assert counts["test_results"] == 1
    assert counts["project_env"] == 1

    async def _check():
        async with atp_session_factory() as s:
            return (
                await s.get(TestCase, "c1"),
                await s.get(CaseStep, "st1"),
                await s.get(TestRun, "run1"),
                await s.get(TestResult, "res1"),
            )
    case, step, run, res = asyncio.run(_check())
    assert case is None and step is None and run is None and res is None


def test_purge_isolated_to_target_project(atp_session_factory):
    """只清目标项目，不动其他项目的数据。"""
    from backend.aitestpilot.project_purge import purge_project_data, count_project_data
    from backend.db.models_atp import TestCase

    _seed_full_project(atp_session_factory, project="p1", suffix="a")
    _seed_full_project(atp_session_factory, project="p2", suffix="b")
    purge_project_data("p1")

    async def _check():
        async with atp_session_factory() as s:
            kept = await s.get(TestCase, "c1b")
            return kept is not None

    assert asyncio.run(_check()) is True, "p2 的用例不应被 p1 的清理波及"
    assert count_project_data("p1") == {}
    assert count_project_data("p2").get("test_cases") == 1


def test_purge_empty_name_is_safe():
    from backend.aitestpilot.project_purge import purge_project_data
    r = purge_project_data("")
    assert r["ok"] is False


def test_delete_project_calls_purge_and_reports(monkeypatch, atp_session_factory):
    """ProjectManager.delete 会调用清理，并把结果放进返回值（最佳努力）。"""
    from backend.core import project as proj_mod

    called = {}

    def _fake_purge(name):
        called["name"] = name
        return {"ok": True, "counts": {"test_cases": 3}, "errors": []}

    monkeypatch.setattr(proj_mod, "purge_atp_project_data", _fake_purge)

    pm = proj_mod.ProjectManager()
    # 文件系统部分用临时目录，避免动真实项目目录
    import tempfile
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp())
    pm.root_docs = tmp / "docs"
    pm.root_mem = tmp / "mem"
    pm.root_vec = tmp / "vec"
    pm.root_out = tmp / "out"
    for d in (pm.root_docs, pm.root_mem, pm.root_vec, pm.root_out):
        d.mkdir(parents=True, exist_ok=True)

    result = pm.delete("proj-x")
    assert called["name"] == "proj-x"
    assert result["ok"] is True
    assert result["atp_purge"]["counts"]["test_cases"] == 3


def test_delete_survives_purge_failure(monkeypatch):
    """清理抛异常也不能让 CaseMind 删除失败（红线）。"""
    from backend.core import project as proj_mod
    from backend.core.project import purge_atp_project_data as real_purge

    def _boom(name):
        raise RuntimeError("purge down")

    # 包装函数 purge_atp_project_data 必须吞掉底层异常，返回 ok=False
    monkeypatch.setattr("backend.aitestpilot.project_purge.purge_project_data", _boom)
    out = real_purge("p1")
    assert out["ok"] is False
    assert "purge down" in (out["errors"][0] if out["errors"] else "")

    # ProjectManager.delete 拿到 ok=False 的清理结果时，自身仍必须成功
    monkeypatch.setattr(proj_mod, "purge_atp_project_data", real_purge)
    pm = proj_mod.ProjectManager()
    import tempfile
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp())
    pm.root_docs = tmp / "docs"
    pm.root_mem = tmp / "mem"
    pm.root_vec = tmp / "vec"
    pm.root_out = tmp / "out"
    for d in (pm.root_docs, pm.root_mem, pm.root_vec, pm.root_out):
        d.mkdir(parents=True, exist_ok=True)
    result = pm.delete("proj-y")
    assert result["ok"] is True, "ATP 清理失败不得让 CaseMind 项目删除失败"


def test_atp_data_endpoint(monkeypatch):
    """删除前查询接口（只读）供二次确认弹窗使用。"""
    from backend.api import routes as r

    monkeypatch.setattr(r, "count_atp_project_data", lambda n: {"test_cases": 2}, raising=False)
    monkeypatch.setattr("backend.core.project.count_atp_project_data", lambda n: {"test_cases": 2})

    app = FastAPI()
    app.include_router(r.router, prefix="/api")
    data = TestClient(app).get("/api/projects/p1/atp-data").json()
    assert data["project"] == "p1"
    assert data["counts"] == {"test_cases": 2}


# ---------- M1-2 反向同步（按文件整批）----------

def _sync_client():
    from backend.api.atp_routes.routes_cases import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


# ---------- M1-6 ATP 端点纳入项目密码 ----------

def _guarded_app():
    """把真实的 project_access_guard 挂到最小 app 上（含 ATP 路径）。"""
    import backend.main as m

    app = FastAPI()

    @app.middleware("http")
    async def _guard(request: Request, call_next):
        return await m.project_access_guard(request, call_next)

    @app.get("/api/atp/cases")
    async def _cases(project_id: str = ""):
        return {"ok": True, "project_id": project_id}

    @app.get("/api/atp/features")
    async def _features():
        return {"ok": True}

    @app.get("/api/projects")
    async def _projects():
        return {"ok": True}

    return app


def _patch_project_meta(monkeypatch, protected=True):
    class _PM:
        @staticmethod
        def get_meta(name):
            return {"name": name, "has_password": protected}

        @staticmethod
        def verify_password(name, key):
            return key == "secret"
    monkeypatch.setattr("backend.core.project.project_manager", _PM)


def test_atp_query_project_blocked_without_key(monkeypatch):
    """核心回归：ATP 端点带 project_id 且项目受保护时，无密钥必须 403。

    此前 ATP 客户端不发头、守卫也不看查询串 → 受保护项目数据可被绕过读取。
    """
    _patch_project_meta(monkeypatch, protected=True)
    client = TestClient(_guarded_app())
    resp = client.get("/api/atp/cases", params={"project_id": "p1"})
    assert resp.status_code == 403
    assert "密码" in resp.json()["detail"]


def test_atp_query_project_allowed_with_correct_key(monkeypatch):
    _patch_project_meta(monkeypatch, protected=True)
    client = TestClient(_guarded_app())
    resp = client.get("/api/atp/cases", params={"project_id": "p1"},
                      headers={"X-CaseMind-Key": "secret"})
    assert resp.status_code == 200


def test_atp_query_project_rejected_with_wrong_key(monkeypatch):
    _patch_project_meta(monkeypatch, protected=True)
    client = TestClient(_guarded_app())
    resp = client.get("/api/atp/cases", params={"project_id": "p1"},
                      headers={"X-CaseMind-Key": "nope"})
    assert resp.status_code == 403
    assert "错误" in resp.json()["detail"]


def test_atp_header_takes_precedence_and_protects(monkeypatch):
    """/api/atp 也认头部（ATP 客户端现在会带）；无密钥时 403。"""
    _patch_project_meta(monkeypatch, protected=True)
    client = TestClient(_guarded_app())
    resp = client.get("/api/atp/features",
                      headers={"X-CaseMind-Project": "p1"})
    assert resp.status_code == 403


def test_atp_without_project_identity_passes(monkeypatch):
    """无法确定项目身份时放行（探活/跨项目列表不该被误伤）。"""
    _patch_project_meta(monkeypatch, protected=True)
    client = TestClient(_guarded_app())
    assert client.get("/api/atp/features").status_code == 200
    assert client.get("/api/atp/cases").status_code == 200


def test_unprotected_project_passes_without_key(monkeypatch):
    _patch_project_meta(monkeypatch, protected=False)
    client = TestClient(_guarded_app())
    assert client.get("/api/atp/cases", params={"project_id": "p1"}).status_code == 200
    assert client.get("/api/projects").status_code == 200

def test_purge_helpers_safe_inside_running_loop(atp_session_factory):
    """回归：在已有事件循环中调用统计/清理不得泄漏协程。

    修复前实现先建协程、再被 asyncio.run 拒绝，留下
    "coroutine '_purge_async' was never awaited" 泄漏（真实踩到过）。
    """
    import warnings
    from backend.aitestpilot.project_purge import count_project_data, purge_project_data

    async def _stress():
        for _ in range(3):
            count_project_data("__no_such_project__")
            purge_project_data("__no_such_project__")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        asyncio.run(_stress())
        leaks = [w for w in caught if "never awaited" in str(w.message)]

    assert leaks == [], f"存在协程泄漏：{[str(w.message) for w in leaks]}"
    # 同步调用路径同样可用
    assert count_project_data("__no_such_project__") == {}
    assert purge_project_data("__no_such_project__")["ok"] is True

# ---------- M2 收尾回归：写接口请求体也受项目密码守卫 ----------

def test_atp_post_body_project_blocked_without_key(monkeypatch):
    """回归：POST /api/atp/runs 的项目仅在请求体里，旧实现从查询串取不到就放行。"""
    _patch_project_meta(monkeypatch, protected=True)
    app = _guarded_app()

    @app.post("/api/atp/runs")
    async def _runs(payload: dict):
        return {"ok": True, "project_id": payload.get("project_id")}

    client = TestClient(app)
    resp = client.post("/api/atp/runs", json={"project_id": "p1", "case_ids": []})
    assert resp.status_code == 403
    assert "需要密码验证" in resp.json()["detail"]


def test_atp_post_body_project_allowed_with_key(monkeypatch):
    _patch_project_meta(monkeypatch, protected=True)
    app = _guarded_app()

    @app.post("/api/atp/runs")
    async def _runs(payload: dict):
        return {"ok": True, "project_id": payload.get("project_id")}

    client = TestClient(app)
    resp = client.post("/api/atp/runs", json={"project_id": "p1", "case_ids": []},
                       headers={"X-CaseMind-Key": "secret"})
    assert resp.status_code == 200
    assert resp.json()["project_id"] == "p1"


def test_atp_post_body_project_wrong_key_rejected(monkeypatch):
    _patch_project_meta(monkeypatch, protected=True)
    app = _guarded_app()

    @app.post("/api/atp/runs")
    async def _runs(payload: dict):
        return {"ok": True}

    client = TestClient(app)
    resp = client.post("/api/atp/runs", json={"project_id": "p1"},
                       headers={"X-CaseMind-Key": "nope"})
    assert resp.status_code == 403


def test_atp_post_body_guard_keeps_downstream_parseable(monkeypatch):
    """守卫读体后，下游仍能正常解析同一个 JSON 请求体。"""
    _patch_project_meta(monkeypatch, protected=False)
    app = _guarded_app()

    @app.post("/api/atp/runs")
    async def _runs(payload: dict):
        return {"seen": payload}

    client = TestClient(app)
    resp = client.post("/api/atp/runs", json={"project_id": "p2", "name": "x", "case_ids": ["c1"]})
    assert resp.status_code == 200
    assert resp.json()["seen"]["case_ids"] == ["c1"]

