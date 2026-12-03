"""AITestPilot 修复清单 #9 回归：前端关键入口的后端支撑端点。

覆盖：
  - GET /cases/{case_id}：用例详情含步骤（前端展开行渲染 steps）
  - POST /baselines/upload：基线截图 multipart 上传落盘（此前只能建空占位行）
  - GET /baselines/{id}/image：回读截图文件
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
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

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _seed_case(factory, with_steps: bool) -> None:
    from backend.db.models_atp import CaseStep, TestCase

    async def _seed():
        async with factory() as s:
            s.add(TestCase(
                id="c1", project_id="p1", case_id="TC_1",
                title="登录用例", review_status="APPROVED", automation_status="DRAFT",
                source="AI_GENERATED", created_at="2026-01-01", updated_at="2026-01-01",
            ))
            if with_steps:
                # 故意乱序插入，验证详情端点按 step_no 排序
                for step_no, action in ((2, "点击登录"), (1, "输入账号")):
                    s.add(CaseStep(
                        id=f"st{step_no}", case_id="c1", step_no=step_no,
                        action=action, expected=f"预期{step_no}",
                    ))
            await s.commit()
    asyncio.run(_seed())


def _cases_client():
    from backend.api.atp_routes.routes_cases import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


def test_get_case_detail_with_steps(atp_session_factory):
    _seed_case(atp_session_factory, with_steps=True)
    resp = _cases_client().get("/api/atp/cases/c1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "登录用例"
    assert [s["step"] for s in body["steps"]] == [1, 2]  # 按 step_no 排序
    assert body["steps"][0]["action"] == "输入账号"
    assert body["steps"][0]["expected"] == "预期1"


def test_get_case_detail_404(atp_session_factory):
    resp = _cases_client().get("/api/atp/cases/ghost")
    assert resp.status_code == 404


# ---------- 基线截图上传 ----------

def _baselines_client(monkeypatch, tmp_path):
    import backend.api.atp_routes.routes_baselines as rb
    # 落盘目录指向 tmp，测试不写真实 outputs/
    monkeypatch.setattr(rb, "BASELINE_DIR", tmp_path / "baselines")
    from backend.api.atp_routes.routes_baselines import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


def _async_app_client(monkeypatch=None, tmp_path=None, prefix="/api/atp"):
    """httpx.AsyncClient + ASGITransport：请求与随后的库操作必须同事件循环。

    TestClient 的 portal 循环会在请求结束后取消 StaticPool 单连接的 reset，
    连接失效后下一次 checkout 是全新的空内存库（#6 已踩过，本文件直接统一用同循环客户端）。
    """
    if monkeypatch is not None:
        import backend.api.atp_routes.routes_baselines as rb
        monkeypatch.setattr(rb, "BASELINE_DIR", tmp_path / "baselines")
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_baselines import router
    app = FastAPI()
    app.include_router(router, prefix=prefix)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def test_upload_baseline_ok(atp_session_factory, monkeypatch, tmp_path):
    import pathlib
    from sqlalchemy import select
    from backend.db.models_atp import VisualBaseline

    async def _flow():
        async with _async_app_client(monkeypatch, tmp_path) as ac:
            resp = await ac.post("/api/atp/baselines/upload", data={
                "case_id": "c1", "step_no": "2", "semantic_description": "登录页基线",
            }, files={"file": ("shot.png", b"\x89PNG fake data", "image/png")})
            async with atp_session_factory() as s:
                rows = [(r.case_id, r.step_no, bool(r.approved), r.image_path)
                        for r in (await s.execute(select(VisualBaseline))).scalars()]
            return resp, rows

    resp, rows = asyncio.run(_flow())
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"]

    # 落盘且行里记录了路径
    stored = pathlib.Path(body["image_path"])
    assert stored.exists() and stored.parent == tmp_path / "baselines"
    assert stored.read_bytes() == b"\x89PNG fake data"

    assert rows == [("c1", 2, False, str(stored))]


def test_upload_baseline_rejects_bad_extension(atp_session_factory, monkeypatch, tmp_path):
    client = _baselines_client(monkeypatch, tmp_path)
    resp = client.post("/api/atp/baselines/upload", data={"case_id": "c1"}, files={
        "file": ("payload.exe", b"MZ", "application/octet-stream"),
    })
    assert resp.status_code == 400
    assert "png" in resp.json()["detail"]


def test_upload_baseline_rejects_empty(atp_session_factory, monkeypatch, tmp_path):
    client = _baselines_client(monkeypatch, tmp_path)
    resp = client.post("/api/atp/baselines/upload", data={"case_id": "c1"}, files={
        "file": ("empty.png", b"", "image/png"),
    })
    assert resp.status_code == 400


def test_get_baseline_image(atp_session_factory, monkeypatch, tmp_path):
    import pathlib
    stored = tmp_path / "baselines"
    stored.mkdir(parents=True)
    shot = stored / "shot.png"
    shot.write_bytes(b"\x89PNG fake data")

    async def _flow():
        from backend.db.models_atp import VisualBaseline
        async with atp_session_factory() as s:
            s.add(VisualBaseline(
                id="b1", case_id="c1", step_no=1, image_path=str(shot),
                semantic_description="", version=1, approved=0, created_at="2026-01-01",
            ))
            await s.commit()
        async with _async_app_client() as ac:
            return await ac.get("/api/atp/baselines/b1/image")

    resp = asyncio.run(_flow())
    assert resp.status_code == 200
    assert resp.content == b"\x89PNG fake data"


def test_get_baseline_image_missing_file_404(atp_session_factory, monkeypatch, tmp_path):
    async def _flow():
        from backend.db.models_atp import VisualBaseline
        async with atp_session_factory() as s:
            s.add(VisualBaseline(
                id="b404", case_id="c1", step_no=1,
                image_path=str(tmp_path / "gone.png"),
                semantic_description="", version=1, approved=0, created_at="2026-01-01",
            ))
            await s.commit()
        async with _async_app_client() as ac:
            return await ac.get("/api/atp/baselines/b404/image")

    resp = asyncio.run(_flow())
    assert resp.status_code == 404
    assert "不存在" in resp.json()["detail"]
