"""平台融合计划 M2-1 回归（docs/平台融合与升级计划.md 第 5 节）。

覆盖：
  - /api/atp/project-env GET/PUT：默认值、upsert、参数校验（凭证明文存储，🔴 已过会）
  - project_env：按项目名加载配置；merge 时 run 显式值优先、凭证不入 run env
  - 执行器注入：配置一次后，env_json="{}" 的 run（chat/CI 路径）自动带 base_url 执行
  - Worker：headless / 脚本超时从 env 读取，非法值回落默认
  - SQLite 启动自动补列：旧结构 atp_projects 保留数据补出 M2-1 新列
"""
from __future__ import annotations

import asyncio
import json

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
    # db_executor 是 from ... import 直绑（#8 固化教训），须同时 patch 它命名空间里的绑定
    import backend.aitestpilot.db_executor as atp_db_executor
    monkeypatch.setattr(atp_db_executor, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def _env_client():
    from backend.api.atp_routes.routes_projects import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return app


def _tc():
    from fastapi.testclient import TestClient
    return TestClient(_env_client())


def _httpx_client():
    """同一测试内发多个请求必须走 httpx.AsyncClient + ASGITransport 同事件循环：
    TestClient 的 portal 循环会在请求结束后取消 StaticPool 单连接的 reset，
    第二个请求拿到全新空内存库（test_atp_case_files.py 文档字符串同款陷阱）。"""
    from httpx import ASGITransport, AsyncClient
    return AsyncClient(transport=ASGITransport(app=_env_client()), base_url="http://t")


# ---------- GET/PUT /project-env ----------

def test_project_env_get_defaults(atp_session_factory):
    """未配置项目返回默认值（configured=False），前端表单可直接按默认值展示。"""
    data = _tc().get("/api/atp/project-env", params={"project_id": "p1"}).json()
    assert data["configured"] is False
    cfg = data["config"]
    assert cfg["base_url"] == ""
    assert cfg["browser"] == "chromium"
    assert cfg["headless"] is True
    assert cfg["viewport"] == {"width": 1440, "height": 900}
    assert cfg["timeout_seconds"] == 30
    assert cfg["max_retries"] == 1
    assert cfg["credentials"] == {}


def test_project_env_put_get_roundtrip(atp_session_factory):
    """PUT 保存（凭证明文）→ GET 读回；再次 PUT 是更新不是新增行。"""
    async def _flow():
        async with _httpx_client() as ac:
            r1 = await ac.put("/api/atp/project-env", json={
                "project_id": "投放管理平台",
                "base_url": "https://staging.example.test",
                "browser": "firefox",
                "headless": False,
                "viewport_w": 800,
                "viewport_h": 600,
                "timeout_seconds": 45,
                "max_retries": 3,
                "credentials": {"username": "demo", "password": "secret"},
            })
            g1 = await ac.get("/api/atp/project-env", params={"project_id": "投放管理平台"})
            # upsert：同名项目再存 → 更新同一行
            r2 = await ac.put("/api/atp/project-env", json={
                "project_id": "投放管理平台", "base_url": "https://prod.example.test",
                "credentials": {"username": "demo", "password": "secret2"},
            })
            g2 = await ac.get("/api/atp/project-env", params={"project_id": "投放管理平台"})
        return r1, g1, r2, g2

    r1, g1, r2, g2 = asyncio.run(_flow())

    assert r1.status_code == 200
    cfg = r1.json()["config"]
    assert cfg["base_url"] == "https://staging.example.test"
    assert cfg["browser"] == "firefox"
    assert cfg["headless"] is False
    assert cfg["viewport"] == {"width": 800, "height": 600}
    assert cfg["credentials"] == {"username": "demo", "password": "secret"}

    assert g1.json()["configured"] is True
    assert g1.json()["config"]["credentials"] == {"username": "demo", "password": "secret"}

    assert r2.status_code == 200
    got = g2.json()
    assert got["config"]["base_url"] == "https://prod.example.test"
    assert got["config"]["credentials"]["password"] == "secret2"

    async def _count():
        async with atp_session_factory() as s:
            from sqlalchemy import text as sa_text
            return (await s.execute(
                sa_text("SELECT COUNT(*) FROM atp_projects WHERE project_name = '投放管理平台'")
            )).scalar()
    assert asyncio.run(_count()) == 1


def test_project_env_accepts_credentials_as_json_string(atp_session_factory):
    """凭证也接受 JSON 字符串形式（与 textarea 直传兼容）。"""
    resp = _tc().put("/api/atp/project-env", json={
        "project_id": "p1",
        "credentials": '{"token": "abc"}',
    })
    assert resp.status_code == 200
    assert resp.json()["config"]["credentials"] == {"token": "abc"}


def test_project_env_invalid_browser_400(atp_session_factory):
    resp = _tc().put("/api/atp/project-env", json={
        "project_id": "p1", "browser": "safari",
    })
    assert resp.status_code == 400
    assert "browser" in resp.json()["detail"]


def test_project_env_missing_project_id_400(atp_session_factory):
    client = _tc()
    assert client.put("/api/atp/project-env", json={"base_url": "http://x"}).status_code == 400
    assert client.get("/api/atp/project-env").status_code == 400


def test_project_env_bad_credentials_400(atp_session_factory):
    client = _tc()
    resp = client.put("/api/atp/project-env", json={
        "project_id": "p1", "credentials": "不是JSON",
    })
    assert resp.status_code == 400
    assert "JSON" in resp.json()["detail"]

    resp = client.put("/api/atp/project-env", json={
        "project_id": "p1", "credentials": ["数组不行"],
    })
    assert resp.status_code == 400


def test_project_env_bad_numbers_400(atp_session_factory):
    client = _tc()
    assert client.put("/api/atp/project-env", json={
        "project_id": "p1", "timeout_seconds": "abc",
    }).status_code == 400
    assert client.put("/api/atp/project-env", json={
        "project_id": "p1", "max_retries": -1,
    }).status_code == 400


# ---------- project_env 纯函数 ----------

def test_load_project_config_by_name(atp_session_factory):
    """按 CaseMind 项目名加载配置；未配置返回 {}（执行走默认）。"""
    from backend.aitestpilot.project_env import load_project_config
    from backend.db.models_atp import ATPProject

    async def _seed():
        async with atp_session_factory() as s:
            s.add(ATPProject(
                id="env1", name="p1", project_name="p1", base_url="http://env.local",
                browser="webkit", headless=False, viewport_w=1024, viewport_h=768,
                timeout_seconds=60, max_retries=2, credentials_json='{"k": "v"}',
            ))
            await s.commit()
    asyncio.run(_seed())

    async def _load(project_id):
        async with atp_session_factory() as s:
            return await load_project_config(s, project_id)

    cfg = asyncio.run(_load("p1"))
    assert cfg["base_url"] == "http://env.local"
    assert cfg["browser"] == "webkit"
    assert cfg["headless"] is False
    assert cfg["viewport"] == {"width": 1024, "height": 768}
    assert cfg["timeout_seconds"] == 60
    assert cfg["max_retries"] == 2
    assert cfg["credentials"] == {"k": "v"}

    assert asyncio.run(_load("不存在")) == {}
    assert asyncio.run(_load("")) == {}


def test_merge_run_env_run_wins_and_credentials_excluded():
    """merge：run 显式值优先（含 headless=False）；凭证/登录用例永不入 run env。"""
    from backend.aitestpilot.project_env import merge_run_env

    config = {
        "base_url": "http://env.local",
        "browser": "firefox",
        "headless": True,
        "viewport": {"width": 800, "height": 600},
        "timeout_seconds": 45,
        "max_retries": 3,
        "credentials": {"password": "secret"},
        "login_case_id": "c_login",
    }

    # run 无 env：全量注入，凭证不出现在结果里
    merged = merge_run_env(config, {})
    assert merged["base_url"] == "http://env.local"
    assert merged["browser"] == "firefox"
    assert merged["headless"] is True
    assert merged["viewport"] == {"width": 800, "height": 600}
    assert merged["timeout_seconds"] == 45
    assert "credentials" not in merged
    assert "login_case_id" not in merged

    # run 显式单次值优先；headless=False 不会被配置的 True 覆盖
    merged = merge_run_env(config, {
        "base_url": "http://form.local", "headless": False,
        "browser": "chromium", "viewport": {"width": 111, "height": 222},
    })
    assert merged["base_url"] == "http://form.local"
    assert merged["headless"] is False
    assert merged["browser"] == "chromium"
    assert merged["viewport"] == {"width": 111, "height": 222}
    assert merged["timeout_seconds"] == 45  # run 未给的仍被注入

    # 无配置时原样返回 run env（不注入默认值）
    assert merge_run_env({}, {"base_url": "http://x"}) == {"base_url": "http://x"}


def test_merge_run_env_base_url_trailing_slash_stripped():
    """尾斜杠归一化：配置 base_url 带尾斜杠时注入前去掉，防脚本 f"{BASE_URL}/login" 拼出 //login。"""
    from backend.aitestpilot.project_env import merge_run_env

    merged = merge_run_env({"base_url": "http://site.local/v2/app/"}, {})
    assert merged["base_url"] == "http://site.local/v2/app"

    # run 级单次值同样归一化（run 值来自执行表单，一样可能带尾斜杠）
    merged = merge_run_env({}, {"base_url": "http://form.local/"})
    assert merged["base_url"] == "http://form.local"


def test_config_max_retries():
    from backend.aitestpilot.project_env import config_max_retries

    assert config_max_retries({"max_retries": 3}) == 3
    assert config_max_retries({"max_retries": 0}) == 0  # 0 = 不重试，合法
    assert config_max_retries({"max_retries": "2"}) == 2
    assert config_max_retries({}) is None
    assert config_max_retries({"max_retries": "abc"}) is None


# ---------- 执行器注入（覆盖表单/chat/CI/v1 全部创建路径）----------

def _seed_run_case_script(factory, env_json="{}", max_retries=1):
    from backend.db.models_atp import TestCase, TestRun

    async def _seed():
        async with factory() as s:
            s.add(TestRun(
                id="r1", project_id="p1", name="回归", status="QUEUED",
                case_ids_json='["c1"]', execution_mode="full",
                env_json=env_json, max_retries=max_retries,
                summary_json="{}", created_at="2026-01-01",
            ))
            # 脚本实体已下线：执行源是用例自带的执行步骤
            s.add(TestCase(
                id="c1", project_id="p1",
                title="登录用例", case_type="WEB", execution_engine="DOM",
                automation_status="READY",
                exec_steps_json='[{"step_no":1,"action":"open","value":"/"}]',
                exec_source="RECORDED",
            ))
            await s.commit()
    asyncio.run(_seed())


def _run_executor(factory, monkeypatch, tmp_path):
    from backend.aitestpilot.db_executor import DBBackgroundRunner, WorkerOutcome

    runner = DBBackgroundRunner(artifacts_dir=tmp_path)

    def fake_worker_execute(run, case, exec_steps, record_session=False, report_actions=None, **kwargs):
        return WorkerOutcome(
            status="PASSED", duration_ms=10, step_results=[], screenshots=[], mode="真实执行",
        )

    monkeypatch.setattr(runner.worker, "execute_steps", fake_worker_execute)
    monkeypatch.setattr(runner, "_is_enabled", lambda flag: False)
    return runner


def _fetch_run(factory, run_id="r1"):
    from backend.db.models_atp import TestRun

    async def _get():
        async with factory() as s:
            run = await s.get(TestRun, run_id)
            s.expunge(run)
            return run
    return asyncio.run(_get())


def test_executor_injects_project_env(atp_session_factory, monkeypatch, tmp_path):
    """M2-1 核心：配置一次项目环境后，env_json="{}" 的 run（chat/CI 路径）
    执行时自动带 base_url/浏览器/超时/重试；凭证不落 run.env_json。"""
    from backend.db.models_atp import ATPProject

    async def _seed_env():
        async with atp_session_factory() as s:
            s.add(ATPProject(
                id="env1", name="p1", project_name="p1", base_url="http://env.local",
                browser="firefox", headless=False, viewport_w=800, viewport_h=600,
                timeout_seconds=45, max_retries=3, credentials_json='{"password": "secret"}',
            ))
            await s.commit()
    asyncio.run(_seed_env())

    _seed_run_case_script(atp_session_factory)
    asyncio.run(_run_executor(atp_session_factory, monkeypatch, tmp_path).execute_run("r1"))

    run = _fetch_run(atp_session_factory)
    env = json.loads(run.env_json)
    assert env["base_url"] == "http://env.local"
    assert env["browser"] == "firefox"
    assert env["headless"] is False
    assert env["viewport"] == {"width": 800, "height": 600}
    assert env["timeout_seconds"] == 45
    assert "credentials" not in env and "login_case_id" not in env
    assert run.max_retries == 3


def test_executor_run_env_wins(atp_session_factory, monkeypatch, tmp_path):
    """表单显式传的 env 仍覆盖单次值（base_url 保持表单值）。"""
    from backend.db.models_atp import ATPProject

    async def _seed_env():
        async with atp_session_factory() as s:
            s.add(ATPProject(
                id="env1", name="p1", project_name="p1", base_url="http://env.local",
                max_retries=2,
            ))
            await s.commit()
    asyncio.run(_seed_env())

    _seed_run_case_script(atp_session_factory, env_json='{"base_url": "http://form.local"}')
    asyncio.run(_run_executor(atp_session_factory, monkeypatch, tmp_path).execute_run("r1"))

    run = _fetch_run(atp_session_factory)
    env = json.loads(run.env_json)
    assert env["base_url"] == "http://form.local"
    assert env["browser"] == "chromium"  # run 未给的仍注入
    assert run.max_retries == 2


def test_executor_no_config_untouched(atp_session_factory, monkeypatch, tmp_path):
    """项目未配置环境时 run env 原样保留（行为与 M2-1 之前一致）。"""
    _seed_run_case_script(atp_session_factory, env_json='{"base_url": "http://manual.local"}')
    asyncio.run(_run_executor(atp_session_factory, monkeypatch, tmp_path).execute_run("r1"))

    run = _fetch_run(atp_session_factory)
    assert json.loads(run.env_json) == {"base_url": "http://manual.local"}


# ---------- Worker env 消费 ----------

def test_worker_headless_and_timeout_from_env(tmp_path):
    """Worker 从 env 读 headless/超时；非法值回落构造器默认。"""
    from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker

    worker = DBPlaywrightCaseWorker(tmp_path, mode="auto", timeout_seconds=30)

    assert worker._launch_headless({}) is True                # 缺省有头关闭（无头执行）
    assert worker._launch_headless({"headless": False}) is False
    assert worker._launch_headless({"headless": True}) is True

    assert worker._script_timeout({"timeout_seconds": 12}) == 12.0
    assert worker._script_timeout({}) == 30.0
    assert worker._script_timeout({"timeout_seconds": "abc"}) == 30.0
    assert worker._script_timeout({"timeout_seconds": 0}) == 30.0
    assert worker._script_timeout({"timeout_seconds": -5}) == 30.0


# ---------- SQLite 启动自动补列 ----------

def test_sqlite_auto_adds_project_env_columns():
    """旧结构 atp_projects 启动时自动补 M2-1 新列且保留历史数据。"""
    from sqlalchemy import text as sa_text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase
    from backend.db.engine import _add_missing_columns_sqlite

    eng = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    async def _scenario():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
            # 退化成旧结构（M2-1 之前的列），并放入历史数据
            await conn.execute(sa_text("ALTER TABLE atp_projects RENAME TO atp_projects_tmp"))
            await conn.execute(sa_text("DROP TABLE atp_projects_tmp"))
            await conn.execute(sa_text(
                'CREATE TABLE atp_projects (id VARCHAR(64) PRIMARY KEY, name VARCHAR(256), '
                'description VARCHAR(1024), base_url VARCHAR(512), created_at VARCHAR(32))'
            ))
            await conn.execute(sa_text(
                "INSERT INTO atp_projects (id, name, base_url, created_at) "
                "VALUES ('legacy1', 'p1', 'http://old', '2026-01-01')"
            ))
        async with eng.begin() as conn:
            await conn.run_sync(_add_missing_columns_sqlite, ATPBase)
        return async_sessionmaker(eng, expire_on_commit=False)

    factory = asyncio.run(_scenario())

    async def _verify():
        async with factory() as s:
            cols = {r[1] for r in (await s.execute(sa_text("PRAGMA table_info(atp_projects)"))).all()}
            base_url = (await s.execute(
                sa_text("SELECT base_url FROM atp_projects WHERE id='legacy1'")
            )).scalar()
            # 新列可写（NULL 读取由 row_to_config 兜底）
            await s.execute(sa_text(
                "UPDATE atp_projects SET project_name='p1', browser='firefox', headless=0 "
                "WHERE id='legacy1'"
            ))
            await s.commit()
            return cols, base_url

    cols, base_url = asyncio.run(_verify())
    assert base_url == "http://old"  # 历史数据保留
    assert {"project_name", "browser", "headless", "viewport_w", "viewport_h",
            "timeout_seconds", "max_retries", "credentials_json", "login_case_id",
            "updated_at"} <= cols
