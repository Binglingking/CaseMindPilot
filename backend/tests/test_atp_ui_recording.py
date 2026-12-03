"""Interactive UI recording and declarative runner regression tests."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.aitestpilot.action_catalog import ACTION_CATALOG, catalog_payload, validate_action
from backend.aitestpilot.flow_recipe import validate_steps
from backend.aitestpilot.flow_runtime import FlowBlocked, FlowRunner, run_flow
from backend.aitestpilot.ui_recording import RecordingSession, SESSIONS


def test_catalog_and_validation():
    assert catalog_payload()["total"] == 41
    assert len(ACTION_CATALOG) == len(set(ACTION_CATALOG))
    assert len({item["category"] for item in catalog_payload()["actions"]}) == 8
    assert "capture" in ACTION_CATALOG["execute_api"]["fields"]
    assert "capture" not in ACTION_CATALOG["execute_api"]["required_fields"]
    for item in catalog_payload()["actions"]:
        payload = {"action": item["action"], "element": {"selector": "#target"},
                   "value": "1", "expected": "ok", "name": "result", "sql": "SELECT 1",
                   "request": {"method": "GET", "path": "/"}, "query": {"id": "test"}}
        assert validate_action(payload)["action"] == item["action"]
    assert validate_action({"action": "execute_api", "request": {"method": "GET", "path": "/"}})
    with pytest.raises(ValueError):
        validate_action({"action": "click"})
    with pytest.raises(ValueError):
        validate_action({"action": "execute_db", "sql": ""})
    with pytest.raises(ValueError):
        validate_action({"action": "execute_api", "request": "{bad}"})


def test_new_and_legacy_steps_validate_together():
    """新旧动作混排都能通过校验（执行源是步骤本身，不存在中间脚本产物）。"""
    steps = validate_steps([
        {"action": "goto", "value": "/"},
        {"action": "click", "element": {"selector": "#submit"}},
        {"action": "assert_element_absent", "element": {"selector": "#missing"}},
        {"action": "execute_api", "request": {"method": "GET", "path": "/api"}},
    ])
    # 旧动作名（goto/fill/expect_*）是 action_catalog 的兼容别名，原样保留；
    # 执行时由 flow_runtime._legacy_step 映射到新动作名。
    assert [step["action"] for step in steps] == [
        "goto", "click", "assert_element_absent", "execute_api",
    ]


def test_recording_append_grounding_and_pause():
    async def run():
        session = RecordingSession("project", "name", "http://example.test", [
            {"id": "e1", "stable_key": "submit", "name": "提交",
             "primary_selector": "#submit", "candidates": []},
        ])
        session.state = "RECORDING"
        await session.append({"action": "click", "element": {"selector": "#submit"}}, captured=True)
        await session.append({"action": "click", "element": {"selector": "#missing"}}, captured=True)
        assert session.steps[0]["element"]["stable_key"] == "submit"
        assert session.steps[1]["element"]["unbound"]
        session.state = "PAUSED"
        await session.append({"action": "refresh"}, captured=True)
        assert len(session.steps) == 2
        await session.append({"action": "set_variable", "name": "x", "value": "1"})
        assert len(session.steps) == 3
    asyncio.run(run())


@pytest.fixture
def atp_session_factory(monkeypatch, tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'recording.db').as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)

    async def create_tables():
        async with engine.begin() as connection:
            await connection.run_sync(ATPBase.metadata.create_all)
    asyncio.run(create_tables())
    return factory


def test_record_session_api_lifecycle(atp_session_factory, monkeypatch):
    """录制会话必须绑定用例；停止时把步骤写进该用例的执行步骤（READY）。"""
    from backend.api.atp_routes.routes_ui_flows import router
    from backend.db.repository import Repository

    async def fake_start(self):
        self.state = "RECORDING"
        self.current_url = self.base_url
        await self.append({"action": "open", "value": self.base_url})

    async def fake_close(self):
        return None

    monkeypatch.setattr(RecordingSession, "start", fake_start)
    monkeypatch.setattr(RecordingSession, "close", fake_close)
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")

    async def seed_case():
        async with atp_session_factory() as session:
            await Repository("test_cases", session).create({
                "id": "case-1", "project_id": "project",
                "title": "录制目标用例", "case_type": "WEB", "execution_engine": "DOM",
                "review_status": "APPROVED", "automation_status": "MANUAL_ONLY",
                "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
            })

    async def read_case():
        async with atp_session_factory() as session:
            case = await Repository("test_cases", session).get("case-1")
            return json.loads(case.exec_steps_json or "[]"), case.automation_status, case.exec_source

    asyncio.run(seed_case())

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            catalog = await client.get("/api/atp/ui-flows/actions")
            no_case = await client.post("/api/atp/ui-flows/record-sessions", json={
                "project_id": "project", "base_url": "http://example.test"})
            start = await client.post("/api/atp/ui-flows/record-sessions", json={
                "project_id": "project", "case_id": "case-1", "base_url": "http://example.test"})
            assert start.status_code == 200
            session_id = start.json()["id"]
            duplicate = await client.post("/api/atp/ui-flows/record-sessions", json={
                "project_id": "project", "case_id": "case-1", "base_url": "http://example.test"})
            connector = await client.post("/api/atp/ui-flows/connectors/test", json={
                "project_id": "project", "action": "esms_sms_cn"})
            wrong = await client.get(f"/api/atp/ui-flows/record-sessions/{session_id}", params={"project_id": "other"})
            pause = await client.post(f"/api/atp/ui-flows/record-sessions/{session_id}/pause", json={"project_id": "project"})
            session = SESSIONS[session_id]
            await session.append({"action": "click", "element": {"selector": "#go", "page_url": "http://example.test"}})
            session.verified_targets[("http://example.test", "#go")] = {
                "selector": "#go", "name": "Go", "candidates": [{"selector": "#go", "strategy": "css"}]}
            append = await client.post(f"/api/atp/ui-flows/record-sessions/{session_id}/steps", json={
                "project_id": "project", "step": {"action": "set_variable", "name": "item", "value": "1"}})
            resume = await client.post(f"/api/atp/ui-flows/record-sessions/{session_id}/pause", json={"project_id": "project"})
            stop = await client.post(f"/api/atp/ui-flows/record-sessions/{session_id}/stop", json={"project_id": "project"})
            deleted = await client.delete(f"/api/atp/ui-flows/record-sessions/{session_id}", params={"project_id": "project"})
            return (catalog, no_case, wrong, pause, append, resume, stop, deleted,
                    duplicate, connector)

    try:
        (catalog, no_case, wrong, pause, append, resume, stop, deleted,
         duplicate, connector) = asyncio.run(run())
        assert catalog.json()["total"] == 41
        # 未绑定用例的录制请求被拒（产物必须有归属）
        assert no_case.status_code == 400
        assert wrong.status_code == 404
        assert pause.json()["state"] == "PAUSED"
        assert append.json()["steps"][-1]["action"] == "set_variable"
        assert resume.json()["state"] == "RECORDING"
        assert stop.json()["case_id"] == "case-1"
        assert stop.json()["automation_status"] == "READY"
        assert stop.json()["step_count"] == 3
        assert stop.json()["unbound_count"] == 0
        assert deleted.json()["deleted"] is True
        assert duplicate.status_code == 409
        assert connector.json()["status"] == "BLOCKED"
        # 录制产物已经写进用例执行步骤，且元素接地到元素库
        steps, status, source = asyncio.run(read_case())
        assert status == "READY" and source == "RECORDED"
        assert steps[1]["element"]["stable_key"].startswith("recorded.")
    finally:
        SESSIONS.clear()

def test_upload_endpoint_stages_files(atp_session_factory, monkeypatch, tmp_path):
    from backend.api.atp_routes import routes_ui_flows
    monkeypatch.setattr(routes_ui_flows, "UPLOAD_ROOT", tmp_path / "uploads")
    app = FastAPI()
    app.include_router(routes_ui_flows.router, prefix="/api/atp")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/atp/ui-flows/uploads",
                                         data={"project_id": "project", "directory": "true"},
                                         files={"files": ("sample.txt", b"hello", "text/plain")})
            return response

    response = asyncio.run(run())
    assert response.status_code == 200
    assert response.json()["count"] == 1
    from pathlib import Path
    assert Path(response.json()["paths"][0]).read_bytes() == b"hello"
    assert Path(response.json()["directory"]).is_dir()


def test_result_api_exposes_step_statuses(atp_session_factory):
    from backend.db.repository import Repository
    from backend.api.atp_routes.routes_runs import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")

    async def run():
        async with atp_session_factory() as session:
            await Repository("test_results", session).create({
                "id": "result", "run_id": "run", "case_id": "case", "status": "BLOCKED",
                "step_results": [{"step_no": 1, "action": "esms_sms_cn", "status": "BLOCKED",
                                  "duration_ms": 3, "error": "连接器未配置"}],
            })
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.get("/api/atp/runs/run/results")

    response = asyncio.run(run())
    assert response.status_code == 200
    assert response.json()[0]["step_results"][0]["status"] == "BLOCKED"


def test_real_chromium_flow_and_blocked_plugin(tmp_path):
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(accept_downloads=True)
            page = await context.new_page()
            await page.set_content("""<input id='user'>
                <button id='go' onclick="document.querySelector('#result').textContent='完成';console.log('[WebSDK] success')">提交</button>
                <div id='result'></div>
                <iframe id='inner' srcdoc="<span id='inside'>内部</span>"></iframe>
                <input id='file' type='file'>
                <input id='chooser' type='file'>
                <input id='folder' type='file' webkitdirectory multiple>
                <a id='download' download='data.txt' href='data:text/plain,hello'>下载</a>""")
            upload = tmp_path / "sample.txt"
            upload.write_text("sample", encoding="utf-8")
            folder = tmp_path / "folder"
            folder.mkdir()
            (folder / "nested.txt").write_text("nested", encoding="utf-8")
            runner = FlowRunner(page, config={"upload_root": str(tmp_path)})
            steps = [
                {"action": "set_variable", "name": "username", "value": "tester"},
                {"action": "input_text", "element": {"selector": "#user"}, "value": "{{username}}"},
                {"action": "click", "element": {"selector": "#go"}},
                {"action": "assert_contains_text", "element": {"selector": "#result"}, "expected": "完成"},
                {"action": "assert_websdk_console", "expected": "success"},
                {"action": "switch_iframe", "value": "#inner"},
                {"action": "get_element_text", "element": {"selector": "#inside"}, "name": "inside"},
                {"action": "exit_iframe"},
                {"action": "upload_file", "element": {"selector": "#file"}, "value": str(upload)},
                {"action": "upload_file_chooser", "element": {"selector": "#chooser"}, "value": str(upload)},
                {"action": "upload_directory_chooser", "element": {"selector": "#folder"}, "value": str(folder)},
                {"action": "click", "element": {"selector": "#download"}},
                {"action": "download_file", "value": "data.txt"},
            ]
            runner.config["download_dir"] = str(tmp_path)
            results = await runner.run(steps)
            assert all(result["status"] == "PASSED" for result in results)
            assert runner.variables["inside"] == "内部"
            assert (tmp_path / "data.txt").read_text() == "hello"
            with pytest.raises(FlowBlocked) as error:
                await runner.run([{"action": "esms_sms_cn", "name": "otp", "query": {"phone": "test"}}])
            assert error.value.flow_results[-1]["status"] == "BLOCKED"
            await context.close()
            await browser.close()

    asyncio.run(run())


def test_declarative_steps_run_in_real_browser(tmp_path):
    """用例执行步骤在真实浏览器里确定性执行（无脚本中间产物）。"""
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("<input id='name'><button id='go'>Go</button>")
            steps = validate_steps([
                {"action": "fill", "element": {"selector": "#name"}, "value": "tester"},
                {"action": "click", "element": {"selector": "#go"}},
                {"action": "assert_element_exists", "element": {"selector": "#go"}},
            ])
            results = await run_flow(page, steps, "http://example.test")
            assert [item["status"] for item in results] == ["PASSED"] * 3
            assert await page.locator("#name").input_value() == "tester"
            await browser.close()

    asyncio.run(run())

def test_api_and_db_capture_in_browser(tmp_path):
    from playwright.async_api import async_playwright

    async def respond(reader, writer):
        await reader.read(8192)
        payload = b'{"data":{"token":"demo"}}'
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                     + str(len(payload)).encode() + b"\r\nConnection: close\r\n\r\n" + payload)
        await writer.drain()
        writer.close()

    async def run():
        server = await asyncio.start_server(respond, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.set_content("<div>完成</div>")
                runner = FlowRunner(page, f"http://127.0.0.1:{port}",
                                    config={"db_url": "sqlite+aiosqlite:///:memory:"})
                results = await runner.run([
                    {"action": "execute_api", "request": {"method": "GET", "path": "/token"},
                     "expect": {"status": 200, "contains": "token"}, "capture": {"token": "$.data.token"}},
                    {"action": "set_variable", "name": "copied", "value": "{{token}}"},
                    {"action": "execute_db", "sql": "SELECT 7 AS number", "expect": {"count": 1},
                     "capture": {"number": "0.number"}},
                    {"action": "assert_text", "expected": "完成"},
                    {"action": "assert_text_absent", "expected": "未出现"},
                ])
                assert all(result["status"] == "PASSED" for result in results)
                assert runner.variables["copied"] == "demo"
                assert runner.variables["number"] == 7
                await browser.close()
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())


def test_navigation_dialog_and_browser_close(tmp_path):
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context()
            await context.route("http://example.test/**", lambda route: route.fulfill(
                status=200, content_type="text/html",
                body="<button id='alert' onclick=\"alert('hi')\">alert</button>"))
            first = await context.new_page()
            second = await context.new_page()
            runner = FlowRunner(first, "http://example.test")
            results = await runner.run([
                {"action": "open", "value": "/home"},
                {"action": "refresh"},
                {"action": "handle_alert", "value": "accept"},
                {"action": "click", "element": {"selector": "#alert"}},
                {"action": "switch_page", "value": "1"},
                {"action": "close_page", "value": "1"},
                {"action": "close_browser"},
            ])
            assert all(item["status"] == "PASSED" for item in results)
            assert first.is_closed() and second.is_closed()
            await browser.close()

    asyncio.run(run())


def test_real_browser_capture_events():
    from playwright.async_api import async_playwright
    from backend.aitestpilot.ui_recording import _CAPTURE_SCRIPT

    async def run():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context()
            session = RecordingSession("project", "name", "http://example.test", [])
            session.state = "RECORDING"
            await context.expose_binding("__atpRecord", session._record_binding)
            await context.add_init_script(_CAPTURE_SCRIPT)
            await context.route("http://example.test/**", lambda route: route.fulfill(
                status=200, content_type="text/html",
                body="<input id='user'><button id='go'>Go</button><button id='spa' onclick=\"history.pushState(null,'','/next')\">Next</button>"))
            page = await context.new_page()
            await page.goto("http://example.test/")
            await page.locator("#user").fill("hello")
            await page.locator("#go").click()
            await page.locator("#go").dblclick()
            await page.locator("#spa").click()
            await page.locator("#user").click()
            await page.locator("#go").click()
            await page.wait_for_timeout(150)
            actions = [step["action"] for step in session.steps]
            assert "click" in actions
            assert "input_text" in actions
            assert "double_click" in actions
            assert any(step["action"] == "open" and step.get("value", "").endswith("/next") for step in session.steps)
            assert any((step.get("element") or {}).get("unbound") for step in session.steps)
            await context.close()
            await browser.close()

    asyncio.run(run())
