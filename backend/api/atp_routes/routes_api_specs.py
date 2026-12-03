"""M3-1：OpenAPI / Swagger 契约导入与浏览 API。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request as UrlRequest, urlopen

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile

from backend.aitestpilot.api_spec import ApiSpecError, MAX_SPEC_BYTES, parse_spec
from backend.db import Repository, get_db
from ._helpers import _ensure_casemind_project, _uid


router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _spec_to_dict(row: Any, *, include_raw: bool = False) -> dict[str, Any]:
    try:
        endpoints = json.loads(getattr(row, "endpoints_json", "[]") or "[]")
    except Exception:  # noqa: BLE001 - 历史坏数据只影响展示
        endpoints = []
    if not isinstance(endpoints, list):
        endpoints = []
    result = {
        "id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "version": getattr(row, "version", "") or "",
        "spec_format": getattr(row, "spec_format", "") or "",
        "source_type": getattr(row, "source_type", "") or "",
        "source_url": getattr(row, "source_url", "") or "",
        "endpoint_count": getattr(row, "endpoint_count", len(endpoints)) or 0,
        "endpoints": endpoints,
        "created_at": getattr(row, "created_at", "") or "",
        "updated_at": getattr(row, "updated_at", "") or "",
    }
    if include_raw:
        result["raw_content"] = getattr(row, "raw_content", "") or ""
    return result


async def _save_spec(
    project_id: str,
    content: str,
    *,
    name_override: str = "",
    source_type: str,
    source_url: str = "",
) -> dict[str, Any]:
    _ensure_casemind_project(project_id)
    try:
        parsed = parse_spec(content)
    except ApiSpecError as exc:
        raise HTTPException(400, str(exc)) from exc

    name = (name_override or parsed["name"]).strip()[:512]
    async for db in get_db():
        repo = Repository("api_specs", db)
        obj = await repo.create({
            "id": _uid(),
            "project_id": project_id,
            "name": name or "接口文档",
            "version": str(parsed["version"])[:128],
            "spec_format": parsed["spec_format"],
            "source_type": source_type,
            "source_url": source_url[:2048],
            "raw_content": content,
            "endpoints_json": json.dumps(parsed["endpoints"], ensure_ascii=False),
            "endpoint_count": len(parsed["endpoints"]),
            "created_at": _now(),
            "updated_at": _now(),
        })
        return _spec_to_dict(obj, include_raw=True)
    raise HTTPException(500, "接口文档保存失败")


def _download_url(url: str) -> str:
    """下载 URL 形式的接口文档（只允许 http/https、限制大小与超时）。"""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(400, "接口文档 URL 仅支持完整的 http:// 或 https:// 地址")
    try:
        request = UrlRequest(url, headers={"Accept": "application/json, application/yaml, text/yaml, text/plain"})
        with urlopen(request, timeout=20) as response:  # noqa: S310 - 用户明确要求导入 URL；协议已限制
            raw = response.read(MAX_SPEC_BYTES + 1)
    except Exception as exc:  # noqa: BLE001 - 把网络错误转为 API 语义
        raise HTTPException(400, f"下载接口文档失败：{exc}") from exc
    if len(raw) > MAX_SPEC_BYTES:
        raise HTTPException(400, "接口文档超过 5MB 限制")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "接口文档 URL 返回的内容不是 UTF-8 JSON/YAML") from exc


def _strip_code_fence(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("```"):
        newline = value.find("\n")
        if newline != -1:
            value = value[newline + 1:]
        if value.rstrip().endswith("```"):
            value = value.rstrip()[:-3]
    return value.strip()


def _path_matches_contract(actual_path: str, contract_path: str) -> bool:
    """允许路径参数替换后的真实路径，但不允许 LLM 擅自换接口。"""
    actual = (actual_path or "").split("?", 1)[0].strip()
    expected = re.escape(contract_path or "")
    expected = re.sub(r"\\\{[^}]+\\\}", r"[^/]+", expected)
    return bool(re.fullmatch(expected, actual))


def _default_status(endpoint: dict[str, Any], negative: bool) -> int:
    responses = endpoint.get("responses") if isinstance(endpoint.get("responses"), list) else []
    codes: list[int] = []
    for response in responses:
        try:
            codes.append(int(str(response.get("status") or "")))
        except (TypeError, ValueError):
            continue
    if negative:
        return next((code for code in codes if 400 <= code < 500), 400)
    return next((code for code in codes if 200 <= code < 300), 200)


def _selected_endpoints(all_endpoints: list[dict[str, Any]], endpoint_ids: Any) -> list[dict[str, Any]]:
    if not endpoint_ids:
        return all_endpoints
    if not isinstance(endpoint_ids, list):
        raise HTTPException(400, "endpoint_ids 必须是数组")
    wanted = {str(item) for item in endpoint_ids}
    selected = [item for item in all_endpoints if str(item.get("id")) in wanted]
    if len(selected) != len(wanted):
        raise HTTPException(400, "包含不属于该接口文档的端点")
    return selected


def _validate_generated_request(request: Any, endpoints: list[dict[str, Any]], negative: bool) -> dict[str, Any]:
    if not isinstance(request, dict):
        raise ApiSpecError("LLM 返回的 request 必须是对象")
    method = str(request.get("method") or "").upper()
    path = str(request.get("path") or "")
    endpoint = next(
        (item for item in endpoints
         if item.get("method") == method and _path_matches_contract(path, str(item.get("path") or ""))),
        None,
    )
    if endpoint is None:
        raise ApiSpecError(f"生成的接口不在契约白名单内：{method} {path}")
    headers = request.get("headers") if isinstance(request.get("headers"), dict) else {}
    for key, value in headers.items():
        if str(key).lower() == "authorization" and "{{" not in str(value):
            raise ApiSpecError("Authorization 只能引用运行时变量，不能由 LLM 编造静态凭证")
    expect = request.get("expect") if isinstance(request.get("expect"), dict) else {}
    normalized_expect = dict(expect)
    normalized_expect.setdefault("status", _default_status(endpoint, negative))
    return {
        "method": method,
        "path": path,
        "headers": headers,
        "body": request.get("body"),
        "expect": normalized_expect,
    }


async def _llm_generate_api_cases(
    endpoints: list[dict[str, Any]],
    requirement: Any | None = None,
) -> list[dict[str, Any]]:
    """M3-2：基于已归一化契约生成 API 用例与结构化 SMOKE 请求。"""
    from backend.core.llm import chat_completion

    # 契约优先：不再拼接「关联需求」上下文（需求统一在 CaseMind 侧）
    requirement_context = ""
    prompt = f"""你是 API 测试工程师。基于以下**真实接口契约**生成 API 测试用例。

只输出合法 JSON，不要解释、不要 markdown。格式：
{{"cases":[
  {{"title":"...","priority":"P1|P2|P3","kind":"positive|negative",
    "preconditions":"...","tags":["..."],
    "requests":[{{"method":"GET|POST|PUT|PATCH|DELETE","path":"/真实路径",
      "headers":{{}},"body":{{}},"expect":{{"status":200}}}}]}}
]}}

强约束：
- method 与 path 必须来自下方契约；路径参数可用具体示例值替代（如 /orders/123）
- 正向与负向用例都要覆盖；每个端点至少一条正向用例，能推断错误场景时补一条负向用例
- `expect.status` 必须使用契约响应中的状态码；无法确定时正向用 2xx、负向用 4xx
- 不要编造 Authorization、Cookie、Token 等静态凭证；若需要鉴权，可写 `{{{{token}}}}` 这类运行时变量占位
- headers/body/path 可以使用 `{{{{变量名}}}}` 占位，供执行器运行时替换
- requests 只写结构化 HTTP 请求，不写自然语言步骤
{requirement_context}
接口契约：
{json.dumps(endpoints, ensure_ascii=False, indent=2)}"""
    raw = await chat_completion(
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
    )
    try:
        payload = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError as exc:
        raise ApiSpecError(f"LLM 返回的 API 用例不是合法 JSON：{exc}") from exc
    cases = payload.get("cases") if isinstance(payload, dict) else None
    if not isinstance(cases, list) or not cases:
        raise ApiSpecError("LLM 返回了 0 条 API 用例")
    return [item for item in cases if isinstance(item, dict)]


@router.get("/api-specs")
async def list_api_specs(project_id: str = Query("")):
    """列出项目已导入的接口文档（包含轻量端点清单）。"""
    if not project_id.strip():
        raise HTTPException(400, "project_id 不能为空")
    async for db in get_db():
        rows = await Repository("api_specs", db).list(project_id=project_id.strip())
        return [_spec_to_dict(row) for row in sorted(rows, key=lambda item: item.created_at or "", reverse=True)]


@router.get("/api-specs/{spec_id}")
async def get_api_spec(spec_id: str):
    async for db in get_db():
        row = await Repository("api_specs", db).get(spec_id)
        if not row:
            raise HTTPException(404, "接口文档不存在")
        return _spec_to_dict(row, include_raw=True)


@router.post("/api-specs/import-content")
async def import_api_spec_content(payload: dict[str, Any]):
    """从粘贴的 JSON/YAML 文本导入契约。"""
    project_id = str(payload.get("project_id") or "").strip()
    content = payload.get("content")
    if not isinstance(content, str):
        raise HTTPException(400, "content 必须是 JSON 或 YAML 文本")
    return await _save_spec(
        project_id,
        content,
        name_override=str(payload.get("name") or ""),
        source_type="CONTENT",
    )


@router.post("/api-specs/import-file")
async def import_api_spec_file(
    project_id: str = Form(...),
    name: str = Form(""),
    file: UploadFile = File(...),
):
    """上传 OpenAPI/Swagger JSON/YAML 文件。"""
    suffix = (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else ""
    if suffix and suffix not in {"json", "yaml", "yml"}:
        raise HTTPException(400, "接口文档仅支持 .json / .yaml / .yml")
    raw = await file.read(MAX_SPEC_BYTES + 1)
    if len(raw) > MAX_SPEC_BYTES:
        raise HTTPException(400, "接口文档超过 5MB 限制")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(400, "接口文档必须使用 UTF-8 编码") from exc
    return await _save_spec(
        project_id.strip(),
        content,
        name_override=(name or file.filename or "").rsplit(".", 1)[0],
        source_type="UPLOAD",
    )


@router.post("/api-specs/import-url")
async def import_api_spec_url(payload: dict[str, Any]):
    """从 OpenAPI/Swagger URL 导入契约。"""
    project_id = str(payload.get("project_id") or "").strip()
    url = str(payload.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "url 不能为空")
    content = _download_url(url)
    return await _save_spec(
        project_id,
        content,
        name_override=str(payload.get("name") or ""),
        source_type="URL",
        source_url=url,
    )


@router.post("/api-specs/{spec_id}/generate-cases")
async def generate_api_cases(spec_id: str, payload: dict[str, Any]):
    """按接口契约生成 API 用例（结构化请求草稿，待人工确认）。

    请求的 path/body/断言由 LLM 依契约推断，属 AI 产物 → PENDING_CONFIRM。
    契约只保证端点存在，不保证推断出的请求可直接执行。
    """
    async for db in get_db():
        spec_repo = Repository("api_specs", db)
        spec = await spec_repo.get(spec_id)
        if not spec:
            raise HTTPException(404, "接口文档不存在")
        endpoints = _spec_to_dict(spec).get("endpoints", [])
        selected = _selected_endpoints(endpoints, payload.get("endpoint_ids"))
        if not selected:
            raise HTTPException(400, "接口文档没有可生成用例的端点")

        try:
            generated = await _llm_generate_api_cases(selected)
        except ApiSpecError as exc:
            raise HTTPException(502, f"API 用例生成失败：{exc}") from exc
        except Exception as exc:  # noqa: BLE001 - LLM 外部失败要显式反馈
            raise HTTPException(502, f"API 用例生成失败：{exc}") from exc

        case_repo = Repository("test_cases", db)
        step_repo = Repository("case_steps", db)
        existing = await case_repo.list(project_id=spec.project_id)
        sequence = max(
            (int(str(getattr(item, "case_id", "")).rsplit("_", 1)[-1])
             for item in existing
             if str(getattr(item, "case_id", "")).startswith("TC_API_")
             and str(getattr(item, "case_id", "")).rsplit("_", 1)[-1].isdigit()),
            default=0,
        )
        created: list[dict[str, Any]] = []
        validation_errors: list[str] = []
        for item in generated:
            negative = str(item.get("kind") or "").lower() == "negative"
            requests = item.get("requests")
            if not isinstance(requests, list):
                request = item.get("request")
                requests = [request] if isinstance(request, dict) else []
            if not requests:
                continue
            try:
                normalized_requests = [_validate_generated_request(req, selected, negative) for req in requests]
            except ApiSpecError as exc:
                validation_errors.append(str(exc))
                continue
            sequence += 1
            case_id = _uid()
            title = str(item.get("title") or f"API {normalized_requests[0]['method']} {normalized_requests[0]['path']}")[:512]
            endpoint_ids = [f"{req['method']} {req['path']}" for req in normalized_requests]
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            tags = list(dict.fromkeys(["API", "接口契约", *[str(tag) for tag in tags if str(tag)]]))[:20]
            case = await case_repo.create({
                "id": case_id,
                "project_id": spec.project_id,
                "case_id": f"TC_API_{sequence:04d}",
                "title": title,
                "category": f"{normalized_requests[0]['method']} API",
                "case_type": "API",
                "execution_engine": "SMOKE",
                "priority": str(item.get("priority") or ("P2" if negative else "P1"))[:16],
                "preconditions": str(item.get("preconditions") or "")[:2000],
                "review_status": "PENDING",
                # 请求由 LLM 依契约推断（path/body/断言都可能是猜的）→ AI 产物，
                # 进待确认区；契约只保证端点存在，不保证推断出的请求可直接执行。
                "automation_status": "PENDING_CONFIRM",
                "exec_source": "AI_DRAFT",
                "source": "API_CONTRACT",
                "source_ref": f"{spec.project_id}::api_spec::{spec.id}::{','.join(endpoint_ids)}"[:512],
                "tags_json": json.dumps(tags, ensure_ascii=False),
                "created_at": _now(),
                "updated_at": _now(),
            })
            for index, request in enumerate(normalized_requests, start=1):
                expect = request.get("expect") or {}
                await step_repo.create({
                    "id": _uid(),
                    "case_id": case_id,
                    "step_no": index,
                    "action": f"{request['method']} {request['path']}",
                    "expected": f"HTTP {expect.get('status', '')}",
                    "data": json.dumps(request, ensure_ascii=False),
                    "created_at": _now(),
                })
            # 执行步骤直接存在用例上（唯一执行源），不再产生独立的脚本实体
            await case_repo.update(case_id, {
                "exec_steps_json": json.dumps({"requests": normalized_requests}, ensure_ascii=False),
                # exec_source 与 automation_status 同口径：AI 推断 → AI_DRAFT
                "exec_source": "AI_DRAFT",
                "updated_at": _now(),
            })
            data = {
                "id": case.id,
                "case_id": case.case_id,
                "title": case.title,
                "case_type": "API",
                "execution_engine": "SMOKE",
                "automation_status": "PENDING_CONFIRM",
                "request_count": len(normalized_requests),
            }
            created.append(data)
        if not created:
            reason = validation_errors[0] if validation_errors else "LLM 返回的请求未通过契约校验"
            raise HTTPException(502, f"API 用例生成失败：{reason}")
        return {
            "spec_id": spec.id,
            "cases": created,
            "count": len(created),
            "message": f"已基于契约生成 {len(created)} 条 API 用例（请求草稿待确认），确认后即可执行",
        }


@router.delete("/api-specs/{spec_id}")
async def delete_api_spec(spec_id: str):
    async for db in get_db():
        deleted = await Repository("api_specs", db).delete(spec_id)
        if not deleted:
            raise HTTPException(404, "接口文档不存在")
        return {"ok": True, "id": spec_id}
