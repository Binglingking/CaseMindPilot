"""M3-1 回归：OpenAPI / Swagger 契约导入与端点浏览。"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


OPENAPI3 = {
    "openapi": "3.0.3",
    "info": {"title": "订单 API", "version": "1.2.0"},
    "servers": [{"url": "https://api.example.test/v1"}],
    "paths": {
        "/orders/{orderId}": {
            "parameters": [{
                "name": "orderId", "in": "path", "required": True,
                "schema": {"type": "string"},
            }],
            "get": {
                "summary": "查询订单",
                "parameters": [{
                    "name": "verbose", "in": "query", "schema": {"type": "boolean"},
                }],
                "responses": {
                    "200": {"description": "成功", "content": {"application/json": {
                        "schema": {"type": "object", "properties": {"id": {"type": "string"}}},
                    }}},
                },
            },
            "post": {
                "summary": "更新订单",
                "requestBody": {"required": True, "content": {"application/json": {
                    "schema": {"type": "object", "required": ["status"], "properties": {
                        "status": {"type": "string", "enum": ["PAID", "CANCELED"]},
                    }},
                    "example": {"status": "PAID"},
                }}},
                "responses": {"204": {"description": "已更新"}},
            },
        },
    },
}

SWAGGER2_YAML = """
swagger: '2.0'
info:
  title: 用户 API
  version: '2.0'
schemes: [https]
host: api.example.test
basePath: /api
paths:
  /users:
    post:
      summary: 创建用户
      parameters:
        - in: body
          name: body
          required: true
          schema:
            type: object
            required: [name]
            properties:
              name:
                type: string
      responses:
        '201':
          description: created
          schema:
            type: object
            properties:
              id:
                type: integer
"""


@pytest.fixture
def atp_session_factory(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)
    import backend.aitestpilot.db_executor as executor
    monkeypatch.setattr(executor, "async_session_factory", factory)

    async def create_all():
        async with engine.begin() as connection:
            await connection.run_sync(ATPBase.metadata.create_all)
    asyncio.run(create_all())
    return factory


@pytest.fixture(autouse=True)
def casemind_project(monkeypatch):
    class Manager:
        @staticmethod
        def list_projects():
            return [{"name": "p1"}]
    monkeypatch.setattr("backend.core.project.project_manager", Manager)


def _client():
    from backend.api.atp_routes.routes_api_specs import router
    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return TestClient(app)


def _async_client():
    """多请求测试共用 ASGI 事件循环，避免 SQLite StaticPool 重置成空库。"""
    from httpx import ASGITransport, AsyncClient
    from backend.api.atp_routes.routes_api_specs import router

    app = FastAPI()
    app.include_router(router, prefix="/api/atp")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


def test_parse_openapi3_keeps_contract_details():
    from backend.aitestpilot.api_spec import parse_spec

    parsed = parse_spec(json.dumps(OPENAPI3))
    assert parsed["spec_format"] == "OPENAPI3"
    assert parsed["name"] == "订单 API"
    assert parsed["base_url"] == "https://api.example.test/v1"
    assert len(parsed["endpoints"]) == 2

    get_order = next(item for item in parsed["endpoints"] if item["method"] == "GET")
    assert get_order["path"] == "/orders/{orderId}"
    assert {(p["in"], p["name"]) for p in get_order["parameters"]} == {
        ("path", "orderId"), ("query", "verbose"),
    }

    update = next(item for item in parsed["endpoints"] if item["method"] == "POST")
    assert update["request_body"]["required"] is True
    assert update["request_body"]["schema"]["properties"]["status"]["enum"] == ["PAID", "CANCELED"]
    assert update["request_body"]["example"] == {"status": "PAID"}


def test_parse_swagger2_yaml_keeps_base_and_body_schema():
    from backend.aitestpilot.api_spec import parse_spec

    parsed = parse_spec(SWAGGER2_YAML)
    assert parsed["spec_format"] == "SWAGGER2"
    assert parsed["name"] == "用户 API"
    assert parsed["base_url"] == "https://api.example.test/api"
    endpoint = parsed["endpoints"][0]
    assert endpoint["method"] == "POST"
    assert endpoint["request_body"]["schema"]["required"] == ["name"]
    assert endpoint["responses"][0]["status"] == "201"


@pytest.mark.parametrize("content", ["", "[]", '{"openapi": "2.0"}', "not: [valid"])
def test_parse_rejects_invalid_specs(content):
    from backend.aitestpilot.api_spec import ApiSpecError, parse_spec

    with pytest.raises(ApiSpecError):
        parse_spec(content)


def test_import_content_and_browse(atp_session_factory):
    async def flow():
        async with _async_client() as client:
            response = await client.post("/api/atp/api-specs/import-content", json={
                "project_id": "p1",
                "content": json.dumps(OPENAPI3),
            })
            assert response.status_code == 200
            imported = response.json()
            assert imported["name"] == "订单 API"
            assert imported["endpoint_count"] == 2
            assert imported["raw_content"]

            listed = await client.get("/api/atp/api-specs", params={"project_id": "p1"})
            assert listed.status_code == 200
            assert len(listed.json()) == 1
            assert listed.json()[0]["endpoints"][0]["id"]

            detail = await client.get(f"/api/atp/api-specs/{imported['id']}")
            assert detail.status_code == 200
            assert detail.json()["raw_content"] == json.dumps(OPENAPI3)
    asyncio.run(flow())


def test_import_content_rejects_unknown_project(atp_session_factory):
    client = _client()
    response = client.post("/api/atp/api-specs/import-content", json={
        "project_id": "ghost",
        "content": json.dumps(OPENAPI3),
    })
    assert response.status_code == 404


def test_import_url_uses_downloader(atp_session_factory, monkeypatch):
    import backend.api.atp_routes.routes_api_specs as routes

    monkeypatch.setattr(routes, "_download_url", lambda url: SWAGGER2_YAML)
    response = _client().post("/api/atp/api-specs/import-url", json={
        "project_id": "p1",
        "url": "https://example.test/swagger.yaml",
        "name": "远程用户接口",
    })
    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "远程用户接口"
    assert data["source_type"] == "URL"
    assert data["source_url"] == "https://example.test/swagger.yaml"
    assert data["spec_format"] == "SWAGGER2"


def test_import_file_json(atp_session_factory):
    response = _client().post(
        "/api/atp/api-specs/import-file",
        data={"project_id": "p1", "name": "上传订单接口"},
        files={"file": ("orders.json", json.dumps(OPENAPI3), "application/json")},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "上传订单接口"


def test_delete_api_spec(atp_session_factory):
    async def flow():
        async with _async_client() as client:
            created = await client.post("/api/atp/api-specs/import-content", json={
                "project_id": "p1", "content": json.dumps(OPENAPI3),
            })
            item = created.json()
            response = await client.delete(f"/api/atp/api-specs/{item['id']}")
            assert response.status_code == 200
            assert (await client.get(f"/api/atp/api-specs/{item['id']}")).status_code == 404
    asyncio.run(flow())


def _generated_cases_payload(path: str = "/orders/123", authorization: str = "") -> str:
    headers = {"Authorization": authorization} if authorization else {}
    return json.dumps({
        "cases": [
            {
                "title": "读取订单成功",
                "priority": "P1",
                "kind": "positive",
                "preconditions": "订单已存在",
                "tags": ["回归"],
                "requests": [{
                    "method": "GET",
                    "path": path,
                    "headers": headers,
                    "expect": {"status": 200, "json_path": "id"},
                }],
            },
        ],
    }, ensure_ascii=False)


def test_generate_api_cases_creates_request_draft(atp_session_factory, monkeypatch):
    import backend.core.llm as llm
    from backend.db.models_atp import TestCase

    async def fake_completion(**kwargs):
        return _generated_cases_payload()
    monkeypatch.setattr(llm, "chat_completion", fake_completion)

    async def flow():
        async with _async_client() as client:
            imported = await client.post("/api/atp/api-specs/import-content", json={
                "project_id": "p1", "content": json.dumps(OPENAPI3),
            })
            assert imported.status_code == 200
            spec_id = imported.json()["id"]
            generated = await client.post(f"/api/atp/api-specs/{spec_id}/generate-cases", json={
                "endpoint_ids": ["GET /orders/{orderId}"],
            })
            assert generated.status_code == 200
            body = generated.json()
            assert body["count"] == 1
            return body["cases"][0]

    created = asyncio.run(flow())

    assert "script_id" not in created      # 脚本实体已下线

    async def inspect():
        async with atp_session_factory() as session:
            case = await session.get(TestCase, created["id"])
            session.expunge(case)
            return case

    case = asyncio.run(inspect())
    assert case.case_type == "API"
    assert case.execution_engine == "SMOKE"
    # 请求由 LLM 依契约推断（path/body/断言都可能猜错）→ AI 产物进待确认区
    assert case.automation_status == "PENDING_CONFIRM"
    assert case.exec_source == "AI_DRAFT"
    assert case.review_status == "PENDING"
    assert case.source == "API_CONTRACT"
    assert "api_spec" in case.source_ref
    # 执行步骤直接存在用例上（唯一执行源），不再是独立脚本
    requests = json.loads(case.exec_steps_json)["requests"]
    assert requests[0]["method"] == "GET" and requests[0]["path"].startswith("/")
    assert json.loads(case.tags_json) == ["API", "接口契约", "回归"]
    assert requests[0]["path"] == "/orders/123"


def test_generate_api_cases_rejects_contract_escape(atp_session_factory, monkeypatch):
    import backend.core.llm as llm

    async def fake_completion(**kwargs):
        return _generated_cases_payload(path="/admin/users")
    monkeypatch.setattr(llm, "chat_completion", fake_completion)

    async def flow():
        async with _async_client() as client:
            imported = await client.post("/api/atp/api-specs/import-content", json={
                "project_id": "p1", "content": json.dumps(OPENAPI3),
            })
            spec_id = imported.json()["id"]
            return await client.post(f"/api/atp/api-specs/{spec_id}/generate-cases", json={})

    response = asyncio.run(flow())
    assert response.status_code == 502
    assert "不在契约白名单" in response.json()["detail"]


def test_generate_api_cases_rejects_static_authorization(atp_session_factory, monkeypatch):
    import backend.core.llm as llm

    async def fake_completion(**kwargs):
        return _generated_cases_payload(authorization="Bearer invented-token")
    monkeypatch.setattr(llm, "chat_completion", fake_completion)

    async def flow():
        async with _async_client() as client:
            imported = await client.post("/api/atp/api-specs/import-content", json={
                "project_id": "p1", "content": json.dumps(OPENAPI3),
            })
            spec_id = imported.json()["id"]
            return await client.post(f"/api/atp/api-specs/{spec_id}/generate-cases", json={})

    response = asyncio.run(flow())
    assert response.status_code == 502
    assert "Authorization" in response.json()["detail"]


def test_generate_api_cases_allows_runtime_authorization_template(atp_session_factory, monkeypatch):
    import backend.core.llm as llm

    async def fake_completion(**kwargs):
        return _generated_cases_payload(authorization="Bearer {{token}}")
    monkeypatch.setattr(llm, "chat_completion", fake_completion)

    async def flow():
        async with _async_client() as client:
            imported = await client.post("/api/atp/api-specs/import-content", json={
                "project_id": "p1", "content": json.dumps(OPENAPI3),
            })
            spec_id = imported.json()["id"]
            return await client.post(f"/api/atp/api-specs/{spec_id}/generate-cases", json={})

    assert asyncio.run(flow()).status_code == 200
