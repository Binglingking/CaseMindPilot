"""M3-1：OpenAPI / Swagger 契约解析。

把 OpenAPI 3.x 与 Swagger 2.0 归一为轻量端点清单，供前端浏览、M3-2
接口用例生成和 M3-3 Smoke 执行共用。原始内容仍完整保存在 ``api_specs``，
这里的产物只用于展示与提示词，不尝试替代完整 JSON Schema 引擎。
"""
from __future__ import annotations

import json
from copy import deepcopy
from typing import Any


HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
MAX_SPEC_BYTES = 5 * 1024 * 1024
MAX_SCHEMA_DEPTH = 5


class ApiSpecError(ValueError):
    """契约不合法或不受支持。"""


def load_spec(raw_content: str | bytes) -> dict[str, Any]:
    """读取 JSON 或 YAML 内容，返回根对象。"""
    if isinstance(raw_content, bytes):
        if len(raw_content) > MAX_SPEC_BYTES:
            raise ApiSpecError("接口文档超过 5MB 限制")
        try:
            text = raw_content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ApiSpecError("接口文档必须是 UTF-8 JSON 或 YAML") from exc
    else:
        text = str(raw_content or "")
        if len(text.encode("utf-8")) > MAX_SPEC_BYTES:
            raise ApiSpecError("接口文档超过 5MB 限制")

    if not text.strip():
        raise ApiSpecError("接口文档不能为空")

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        try:
            import yaml

            data = yaml.safe_load(text)
        except Exception as exc:  # noqa: BLE001 - 对用户给可操作提示
            raise ApiSpecError("接口文档不是合法 JSON 或 YAML") from exc

    if not isinstance(data, dict):
        raise ApiSpecError("接口文档根节点必须是对象")
    return data


def parse_spec(raw_content: str | bytes) -> dict[str, Any]:
    """解析 OpenAPI 3.x / Swagger 2.0，返回归一化契约。"""
    document = load_spec(raw_content)
    if str(document.get("openapi") or "").startswith("3"):
        return _parse_openapi3(document)
    if str(document.get("swagger") or "") == "2.0":
        return _parse_swagger2(document)
    raise ApiSpecError("仅支持 OpenAPI 3.x 或 Swagger 2.0 文档")


def _parse_openapi3(document: dict[str, Any]) -> dict[str, Any]:
    info = document.get("info") if isinstance(document.get("info"), dict) else {}
    servers = document.get("servers") if isinstance(document.get("servers"), list) else []
    base_url = ""
    if servers and isinstance(servers[0], dict):
        base_url = str(servers[0].get("url") or "")

    endpoints = _parse_paths(document, dialect="OPENAPI3")
    return {
        "spec_format": "OPENAPI3",
        "name": str(info.get("title") or "OpenAPI 接口文档"),
        "version": str(info.get("version") or ""),
        "base_url": base_url,
        "endpoints": endpoints,
    }


def _parse_swagger2(document: dict[str, Any]) -> dict[str, Any]:
    info = document.get("info") if isinstance(document.get("info"), dict) else {}
    scheme = ""
    schemes = document.get("schemes") if isinstance(document.get("schemes"), list) else []
    if schemes:
        scheme = str(schemes[0] or "")
    host = str(document.get("host") or "")
    base_path = str(document.get("basePath") or "")
    base_url = f"{scheme}://{host}{base_path}" if scheme and host else base_path

    endpoints = _parse_paths(document, dialect="SWAGGER2")
    return {
        "spec_format": "SWAGGER2",
        "name": str(info.get("title") or "Swagger 接口文档"),
        "version": str(info.get("version") or ""),
        "base_url": base_url,
        "endpoints": endpoints,
    }


def _parse_paths(document: dict[str, Any], *, dialect: str) -> list[dict[str, Any]]:
    paths = document.get("paths") if isinstance(document.get("paths"), dict) else {}
    endpoints: list[dict[str, Any]] = []
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        path_parameters = path_item.get("parameters") if isinstance(path_item.get("parameters"), list) else []
        for method in HTTP_METHODS:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            parameters = _merge_parameters(
                path_parameters,
                operation.get("parameters") if isinstance(operation.get("parameters"), list) else [],
                document,
                dialect,
            )
            request_body = _request_body(operation, document, dialect)
            responses = _responses(operation, document, dialect)
            endpoint = {
                "id": f"{method.upper()} {path}",
                "method": method.upper(),
                "path": str(path),
                "summary": str(operation.get("summary") or ""),
                "description": str(operation.get("description") or ""),
                "operation_id": str(operation.get("operationId") or ""),
                "tags": [str(tag) for tag in operation.get("tags", []) if str(tag)],
                "parameters": parameters,
                "request_body": request_body,
                "responses": responses,
            }
            endpoints.append(endpoint)
    endpoints.sort(key=lambda item: (item["path"], item["method"]))
    return endpoints


def _merge_parameters(
    path_parameters: list[Any], operation_parameters: list[Any], document: dict[str, Any], dialect: str,
) -> list[dict[str, Any]]:
    values: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in [*path_parameters, *operation_parameters]:
        parameter = _resolve_ref(raw, document)
        if not isinstance(parameter, dict):
            continue
        name = str(parameter.get("name") or "")
        where = str(parameter.get("in") or "")
        if not name or not where:
            continue
        # Swagger 2 的 body 是请求体，不是 URL/header 参数；由 _request_body 单独解析。
        if dialect == "SWAGGER2" and where == "body":
            continue
        schema = parameter.get("schema") if dialect == "OPENAPI3" else parameter
        values[(where, name)] = {
            "name": name,
            "in": where,
            "required": bool(parameter.get("required", False)),
            "description": str(parameter.get("description") or ""),
            "schema": _schema_summary(schema, document),
            "example": _example(parameter, schema),
        }
    return list(values.values())


def _request_body(operation: dict[str, Any], document: dict[str, Any], dialect: str) -> dict[str, Any] | None:
    if dialect == "SWAGGER2":
        body_parameter = next(
            (p for p in operation.get("parameters", [])
             if isinstance(p, dict) and p.get("in") == "body"),
            None,
        )
        if body_parameter is None:
            return None
        parameter = _resolve_ref(body_parameter, document)
        schema = parameter.get("schema") if isinstance(parameter, dict) else None
        return {
            "required": bool(parameter.get("required", False)) if isinstance(parameter, dict) else False,
            "content_type": "application/json",
            "description": str(parameter.get("description") or "") if isinstance(parameter, dict) else "",
            "schema": _schema_summary(schema, document),
            "example": _example(parameter, schema),
        }

    raw = _resolve_ref(operation.get("requestBody"), document)
    if not isinstance(raw, dict):
        return None
    content = raw.get("content") if isinstance(raw.get("content"), dict) else {}
    if not content:
        return None
    content_type = "application/json" if "application/json" in content else next(iter(content))
    media = content.get(content_type) if isinstance(content.get(content_type), dict) else {}
    schema = media.get("schema") if isinstance(media, dict) else None
    return {
        "required": bool(raw.get("required", False)),
        "content_type": content_type,
        "description": str(raw.get("description") or ""),
        "schema": _schema_summary(schema, document),
        "example": _example(media, schema),
    }


def _responses(operation: dict[str, Any], document: dict[str, Any], dialect: str) -> list[dict[str, Any]]:
    raw_responses = operation.get("responses") if isinstance(operation.get("responses"), dict) else {}
    results = []
    for status, raw in raw_responses.items():
        response = _resolve_ref(raw, document)
        if not isinstance(response, dict):
            continue
        if dialect == "SWAGGER2":
            schema = response.get("schema")
            content_type = "application/json"
        else:
            content = response.get("content") if isinstance(response.get("content"), dict) else {}
            content_type = "application/json" if "application/json" in content else (next(iter(content)) if content else "")
            media = content.get(content_type) if isinstance(content.get(content_type), dict) else {}
            schema = media.get("schema") if isinstance(media, dict) else None
        results.append({
            "status": str(status),
            "description": str(response.get("description") or ""),
            "content_type": content_type,
            "schema": _schema_summary(schema, document),
        })
    return results


def _resolve_ref(value: Any, document: dict[str, Any]) -> Any:
    if not isinstance(value, dict) or not isinstance(value.get("$ref"), str):
        return value
    ref = value["$ref"]
    if not ref.startswith("#/"):
        return value
    current: Any = document
    for key in ref[2:].split("/"):
        if not isinstance(current, dict):
            return value
        current = current.get(key.replace("~1", "/").replace("~0", "~"))
    return deepcopy(current) if isinstance(current, dict) else value


def _schema_summary(schema: Any, document: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    if depth >= MAX_SCHEMA_DEPTH:
        return {"type": "object", "truncated": True}
    raw = _resolve_ref(schema, document)
    if not isinstance(raw, dict):
        return {}
    result: dict[str, Any] = {}
    for key in ("type", "format", "description", "enum", "default", "nullable", "minimum", "maximum"):
        if key in raw:
            result[key] = raw[key]
    if isinstance(raw.get("required"), (list, tuple)):
        result["required"] = [str(item) for item in raw["required"]]
    properties = raw.get("properties") if isinstance(raw.get("properties"), dict) else {}
    if properties:
        result["properties"] = {
            str(name): _schema_summary(value, document, depth + 1)
            for name, value in properties.items()
        }
    if raw.get("items"):
        result["items"] = _schema_summary(raw["items"], document, depth + 1)
    if raw.get("allOf") and isinstance(raw["allOf"], list):
        result["allOf"] = [_schema_summary(item, document, depth + 1) for item in raw["allOf"]]
    return result


def _example(container: Any, schema: Any) -> Any:
    if isinstance(container, dict):
        if "example" in container:
            return container["example"]
        examples = container.get("examples")
        if isinstance(examples, dict) and examples:
            first = next(iter(examples.values()))
            if isinstance(first, dict):
                return first.get("value")
            return first
    if isinstance(schema, dict) and "example" in schema:
        return schema["example"]
    return None
