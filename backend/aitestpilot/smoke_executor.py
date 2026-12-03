"""Smoke 模式执行器 — API 级快速验证，不启动浏览器。

只执行**结构化 API 步骤**（修复清单#7：不再从中文步骤文本里正则猜路径——
「进入登录页面 → GET /登录页面」这类猜测产物不可信）。

结构化步骤格式（SMOKE 脚本 code 列为 {"requests": [...]}，case_steps 同 schema）：
    {
        "method": "POST",
        "path": "/api/login",
        "headers": {"Authorization": "Bearer xxx"},   # 可选
        "body": {"user": "a"},                        # 可选，JSON 请求体
        "expect": {
            "status": 200,             # 可选，默认 200
            "contains": "token",       # 可选，响应文本包含
            "json_path": "data.token", # 可选，点号路径取 JSON 字段（数组用 0 下标）
            "equals": "abc"            # 可选，配合 json_path 比较值
        }
    }

非结构化步骤（无 method/path）→ 该步骤 SKIPPED 并说明原因，绝不猜测。
全部步骤不可执行 → run 级 SKIPPED（不判通过）。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any


ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


@dataclass
class SmokeResult:
    """API 级快速验证结果。"""
    status: str  # "PASSED" | "FAILED" | "SKIPPED"
    duration_ms: int
    step_results: list[dict[str, Any]] = field(default_factory=list)
    console_logs: str = ""
    error: str = ""
    mode: str = "smoke"
    attempts: int = 1
    # M3-3：run 级变量上下文（捕获的 token / id 等）；调用方可跨用例继续使用
    variables: dict[str, Any] = field(default_factory=dict)


def parse_smoke_spec(code: str) -> list[dict[str, Any]]:
    """解析 SMOKE 脚本的 JSON spec → 结构化请求步骤列表。

    接受 {"requests": [...]} 或直接 [...]。字段非法时抛 ValueError。
    """
    try:
        data = json.loads(code or "")
    except json.JSONDecodeError as e:
        raise ValueError(f"Smoke 脚本不是合法 JSON：{e}") from e
    if isinstance(data, dict):
        data = data.get("requests", [])
    if not isinstance(data, list):
        raise ValueError("Smoke 脚本结构应为 {\"requests\": [...]} 或请求数组")
    return data


def _request_summary(method: str, path: str, headers: Any, body: Any) -> dict[str, Any]:
    """步骤请求摘要：method/path/headers/body 原文（报告按用户要求不脱敏）。"""
    return {
        "method": method,
        "path": path,
        "headers": dict(headers) if isinstance(headers, dict) else {},
        "body": body if body is not None else None,
    }


def _response_summary(response: Any, duration_ms: int) -> dict[str, Any]:
    """步骤响应摘要：状态码、耗时与响应片段。"""
    try:
        text = response.text
    except Exception:  # noqa: BLE001
        text = ""
    return {
        "status": getattr(response, "status_code", 0),
        "duration_ms": duration_ms,
        "body": text[:1000],
    }


def _is_structured(step: dict[str, Any]) -> bool:
    return isinstance(step, dict) and bool(step.get("method")) and bool(step.get("path"))


_TEMPLATE_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def _lookup_variable(context: dict[str, Any], expression: str):
    """读取 ``{{token}}`` / ``{{credentials.token}}`` 形式的运行时变量。"""
    current: Any = context
    for part in str(expression or "").strip().split("."):
        if not part:
            continue
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return _MISSING
        else:
            return _MISSING
    return current


def _render_value(value: Any, context: dict[str, Any]) -> Any:
    """递归替换请求 path/header/body/expect 中的 ``{{变量}}``。

    当整个字符串只有一个占位符时，保留变量原始类型（例如数字 ID / JSON 对象）；
    嵌入文本时转为字符串。未定义变量显式报错，不让请求带着字面量占位符发出。
    """
    if isinstance(value, dict):
        return {str(key): _render_value(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [_render_value(item, context) for item in value]
    if not isinstance(value, str) or "{{" not in value:
        return value
    exact = _TEMPLATE_RE.fullmatch(value)
    if exact:
        resolved = _lookup_variable(context, exact.group(1))
        if resolved is _MISSING:
            raise ValueError(f"运行时变量未定义：{exact.group(1)}")
        return resolved

    def replace(match: re.Match) -> str:
        resolved = _lookup_variable(context, match.group(1))
        if resolved is _MISSING:
            raise ValueError(f"运行时变量未定义：{match.group(1)}")
        if isinstance(resolved, (dict, list)):
            return json.dumps(resolved, ensure_ascii=False)
        return str(resolved)

    return _TEMPLATE_RE.sub(replace, value)


def _capture_response(response: Any, capture: Any, context: dict[str, Any]) -> list[str]:
    """把响应 JSON 的字段捕获进 run 级上下文，返回成功写入的变量名。

    语法：``{"token": "$.data.token", "order_id": "$.data.id"}``。
    单个字段捕获失败只跳过该字段；请求与其余断言继续按原口径处理。
    """
    if not isinstance(capture, dict) or not capture:
        return []
    try:
        payload = response.json()
    except ValueError:
        return []
    names: list[str] = []
    for name, path in capture.items():
        if not isinstance(name, str) or not isinstance(path, str):
            continue
        value = _resolve_json_path(payload, path)
        if value is _MISSING:
            continue
        context[name] = value
        names.append(name)
    return names


class SmokeModeExecutor:
    """API 级快速验证执行器。

    使用方式：
        executor = SmokeModeExecutor()
        result = await executor.execute(
            steps=structured_steps,
            base_url="https://example.com",
        )
    transport 参数用于测试注入 httpx.MockTransport；生产留空走真实网络。
    """

    def __init__(self, timeout_seconds: int = 10):
        self.timeout_seconds = timeout_seconds

    async def execute(
        self,
        steps: list[dict[str, Any]],
        base_url: str = "",
        case_title: str = "",
        transport: Any = None,
        variables: dict[str, Any] | None = None,
    ) -> SmokeResult:
        """执行 Smoke 模式验证。

        Args:
            steps: 结构化 API 步骤列表（见模块 docstring）
            base_url: 目标 API 基础 URL
            case_title: 用例标题
            transport: 可选 httpx transport（测试注入 MockTransport）

        Returns:
            SmokeResult
        """
        started = time.perf_counter()
        # 传入的 dict 就是 run 级共享上下文，原地更新以支持「登录 → token → 业务接口」。
        context = variables if isinstance(variables, dict) else {}
        step_results: list[dict[str, Any]] = []
        logs: list[str] = []

        if not base_url or base_url == "about:blank":
            return SmokeResult(
                status="SKIPPED",
                duration_ms=int((time.perf_counter() - started) * 1000),
                step_results=[],
                console_logs="Smoke 模式跳过：未配置 base_url",
                error="base_url 未配置（创建执行时请在 env.base_url 填写被测系统地址）",
                mode="smoke",
            )

        try:
            import httpx
        except ImportError:
            return SmokeResult(
                status="SKIPPED",
                duration_ms=int((time.perf_counter() - started) * 1000),
                step_results=[],
                console_logs="Smoke 模式跳过：httpx 未安装",
                error="httpx 未安装",
                mode="smoke",
            )

        async with httpx.AsyncClient(
            base_url=base_url,
            timeout=self.timeout_seconds,
            follow_redirects=True,
            transport=transport,
        ) as client:
            for step_index, step in enumerate(steps, start=1):
                action = str(step.get("action", "") or step.get("title", "")) if isinstance(step, dict) else ""
                expected = str(step.get("expected", step.get("expected_result", ""))) if isinstance(step, dict) else ""

                if not _is_structured(step):
                    # 修复清单#7：不猜测路径——非结构化步骤显式跳过
                    reason = "非结构化 API 步骤（缺少 method/path），Smoke 模式不猜测请求；请为用例生成 Smoke 脚本或使用 Full 模式"
                    step_results.append({
                        "step_no": step_index,
                        "action": action,
                        "expected_result": expected,
                        "status": "SKIPPED",
                        "detail": reason,
                    })
                    logs.append(f"[Step {step_index}] SKIPPED: {reason}")
                    continue

                try:
                    rendered_step = _render_value(step, context)
                    request = self._build_request(rendered_step)
                except ValueError as e:
                    step_results.append({
                        "step_no": step_index,
                        "action": action,
                        "expected_result": expected,
                        "status": "SKIPPED",
                        "detail": f"步骤结构无效：{e}",
                    })
                    logs.append(f"[Step {step_index}] SKIPPED: {e}")
                    continue

                method, path, body, headers = request
                try:
                    request_started = time.perf_counter()
                    response = await client.request(
                        method, path, json=body if body is not None else None,
                        headers=headers or None,
                    )
                    duration_ms = int((time.perf_counter() - request_started) * 1000)
                    expect = rendered_step.get("expect") or {}
                    ok, assert_detail = self._assert_response(response, expect, duration_ms)
                    captures = _capture_response(response, rendered_step.get("capture"), context)
                    log_msg = f"[Step {step_index}] {method} {path} → HTTP {response.status_code}"
                    log_msg += " ✅" if ok else f" ❌（{assert_detail}）"
                    logs.append(log_msg)
                    step_results.append({
                        "step_no": step_index,
                        "action": action or f"{method} {path}",
                        "expected_result": expected,
                        "status": "PASSED" if ok else "FAILED",
                        "detail": f"{method} {path} → HTTP {response.status_code}；{assert_detail}",
                        "response_body": response.text[:500],
                        "duration_ms": duration_ms,
                        # 只记录变量名，不把 token 等响应敏感值写进执行轨迹
                        "captured": captures,
                        # 报告要「每一步的全部参数」：请求/响应摘要按原文记录（不脱敏）
                        "request_summary": _request_summary(method, path, headers, body),
                        "response_summary": _response_summary(response, duration_ms),
                        "assert_detail": assert_detail,
                    })
                except Exception as e:  # noqa: BLE001 - 单步请求异常不能终止整个 run
                    logs.append(f"[Step {step_index}] {method} {path} → ERROR: {e}")
                    step_results.append({
                        "step_no": step_index,
                        "action": action or f"{method} {path}",
                        "expected_result": expected,
                        "status": "FAILED",
                        "detail": f"请求异常: {str(e)[:200]}",
                        "request_summary": _request_summary(method, path, headers, body),
                    })

        duration_ms = int((time.perf_counter() - started) * 1000)

        executed = [r for r in step_results if r.get("status") != "SKIPPED"]
        if not executed:
            return SmokeResult(
                status="SKIPPED",
                duration_ms=duration_ms,
                step_results=step_results,
                console_logs="\n".join(logs) or "Smoke 模式：没有可执行的 API 步骤",
                error="没有可执行的 API 步骤，建议使用 Full 模式",
                mode="smoke",
                variables=dict(context),
            )

        overall_passed = all(r.get("status") == "PASSED" for r in executed) if executed else False
        return SmokeResult(
            status="PASSED" if overall_passed else "FAILED",
            duration_ms=duration_ms,
            step_results=step_results,
            console_logs="\n".join(logs),
            error="" if overall_passed else "部分 API 调用验证失败",
            mode="smoke",
            variables=dict(context),
        )

    def _build_request(self, step: dict[str, Any]) -> tuple[str, str, Any, dict]:
        method = str(step.get("method", "")).upper().strip()
        if method not in ALLOWED_METHODS:
            raise ValueError(f"不支持的 HTTP 方法：{method}")
        path = str(step.get("path", "")).strip()
        if not path.startswith("/"):
            path = "/" + path
        body = step.get("body")
        headers = step.get("headers") if isinstance(step.get("headers"), dict) else None
        return method, path, body, headers

    def _assert_response(self, response: Any, expect: dict[str, Any], duration_ms: int = 0) -> tuple[bool, str]:
        """按 expect 断言响应。返回 (是否通过, 断言说明)。"""
        details: list[str] = []
        ok = True

        expected_status = expect.get("status", 200)
        try:
            expected_status = int(expected_status)
        except (TypeError, ValueError):
            expected_status = 200
        if response.status_code != expected_status:
            ok = False
        details.append(f"状态码 {response.status_code} 期望 {expected_status}")

        excluded_status = expect.get("not_status")
        if excluded_status is not None:
            try:
                excluded_status = int(excluded_status)
            except (TypeError, ValueError):
                excluded_status = None
            if excluded_status is not None:
                status_ok = response.status_code != excluded_status
                if not status_ok:
                    ok = False
                details.append(f"状态码 {'≠' if status_ok else '=='} 禁止值 {excluded_status}")

        contains = expect.get("contains")
        if contains:
            hit = str(contains) in response.text
            if not hit:
                ok = False
            details.append(f"包含「{contains}」{'命中' if hit else '未命中'}")

        not_contains = expect.get("not_contains")
        if not_contains:
            absent = str(not_contains) not in response.text
            if not absent:
                ok = False
            details.append(f"不包含「{not_contains}」{'命中' if absent else '未命中'}")

        regex = expect.get("regex")
        if regex:
            try:
                hit = bool(re.search(str(regex), response.text))
            except re.error:
                hit = False
            if not hit:
                ok = False
            details.append(f"正则「{regex}」{'命中' if hit else '未命中'}")

        expected_headers = expect.get("headers") if isinstance(expect.get("headers"), dict) else {}
        for header_name, expected_value in expected_headers.items():
            actual_value = response.headers.get(str(header_name))
            hit = actual_value == str(expected_value)
            if not hit:
                ok = False
            details.append(f"响应头 {header_name} {'==' if hit else '≠'} {expected_value!r}")

        max_duration = expect.get("max_duration_ms")
        if max_duration is not None:
            try:
                max_duration = int(max_duration)
            except (TypeError, ValueError):
                max_duration = None
            if max_duration is not None:
                hit = duration_ms <= max_duration
                if not hit:
                    ok = False
                details.append(f"耗时 {duration_ms}ms {'≤' if hit else '>'} {max_duration}ms")

        json_path = expect.get("json_path")
        if json_path:
            try:
                payload = response.json()
            except ValueError:
                ok = False
                details.append("JSON 路径断言失败：响应不是合法 JSON")
            else:
                value = _resolve_json_path(payload, str(json_path))
                if value is _MISSING:
                    ok = False
                    details.append(f"JSON 路径 {json_path} 不存在")
                elif "equals" in expect:
                    equal = value == expect.get("equals")
                    if not equal:
                        ok = False
                    details.append(f"JSON {json_path} {'==' if equal else '≠'} {expect.get('equals')!r}")
                elif "not_equals" in expect:
                    unequal = value != expect.get("not_equals")
                    if not unequal:
                        ok = False
                    details.append(f"JSON {json_path} {'≠' if unequal else '=='} {expect.get('not_equals')!r}")
                else:
                    details.append(f"JSON 路径 {json_path} 存在")

        return ok, "；".join(details)

    def is_eligible(self, steps: list[dict[str, Any]], case_type: str = "FUNCTIONAL") -> bool:
        """判断用例是否适合 Smoke 模式：非 VISUAL 且至少一个结构化 API 步骤。"""
        if case_type == "VISUAL":
            return False
        return any(_is_structured(s) for s in steps if isinstance(s, dict))


def _resolve_json_path(payload: Any, path: str):
    """极简点号路径解析：a.b.0.c → payload["a"]["b"][0]["c"]。找不到返回哨兵。"""
    current = payload
    path = (path or "").strip()
    if path.startswith("$"):
        path = path[1:]
    path = path.lstrip(".")
    for part in path.split("."):
        part = part.strip()
        if not part:
            continue
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return _MISSING
        else:
            return _MISSING
    return current


_MISSING = object()

# 兼容旧导入名（db_executor 引用）
def worker_outcome_from_smoke(smoke: SmokeResult, steps: list[dict[str, Any]]) -> dict[str, Any]:
    """将 SmokeResult 转换为兼容 WorkerOutcome 的字典格式。

    用于在 db_executor 中统一处理 smoke 和 full 模式的结果。
    """
    return {
        "status": smoke.status,
        "duration_ms": smoke.duration_ms,
        "step_results": smoke.step_results,
        "screenshots": [],
        "console_logs": smoke.console_logs,
        "mode": smoke.mode,
        "error": smoke.error,
        "attempts": smoke.attempts,
    }
