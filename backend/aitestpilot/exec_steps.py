"""用例执行步骤的读取与规范化（Web 动作步骤 / API 请求规格）。

执行步骤存在 ``test_cases.exec_steps_json``，是自动化执行的**唯一执行源**：
  - Web 用例（execution_engine=DOM）：动作步骤数组（沿用 action_catalog）
  - API 用例（execution_engine=SMOKE）：结构化请求数组

没有执行步骤的用例属「仅人工」，不参与自动化执行。
"""
from __future__ import annotations

import json
from typing import Any


def load_exec_steps(case: Any) -> tuple[Any, str]:
    """读取执行步骤；返回 (steps, error)。无步骤时 steps 为 None 并给出原因。"""
    raw = getattr(case, "exec_steps_json", "") or ""
    if not raw.strip():
        return None, "该用例没有执行步骤（仅人工用例），不参与自动化执行"
    try:
        parsed = json.loads(raw)
    except Exception as e:  # noqa: BLE001 - 坏数据按无步骤处理，但说明原因
        return None, f"执行步骤不是合法 JSON，已跳过：{e}"
    if isinstance(parsed, dict):
        requests = parsed.get("requests")
        if isinstance(requests, list) and requests:
            return requests, ""
        return None, "执行步骤为空"
    if isinstance(parsed, list) and parsed:
        return parsed, ""
    return None, "执行步骤为空"


def as_request_steps(steps: Any) -> list[dict[str, Any]]:
    """把执行步骤规整为结构化请求列表（非请求型返回空列表）。"""
    if not isinstance(steps, list):
        return []
    out: list[dict[str, Any]] = []
    for item in steps:
        if isinstance(item, dict) and item.get("method") and item.get("path"):
            out.append(item)
    return out


def steps_as_descriptions(steps: Any) -> list[dict[str, Any]]:
    """把执行步骤转成文本步骤形态，用于与描述步骤对照展示。"""
    if not isinstance(steps, list):
        return []
    out: list[dict[str, Any]] = []
    for index, item in enumerate(steps, start=1):
        if not isinstance(item, dict):
            continue
        if item.get("method"):
            out.append({"step_no": index, "action": f"{item['method']} {item.get('path', '')}",
                        "expected": json.dumps(item.get("expect") or {}, ensure_ascii=False)})
            continue
        element = item.get("element") or {}
        target = element.get("name") or element.get("stable_key") or element.get("selector") or ""
        out.append({
            "step_no": index,
            "action": f"{item.get('action', '')} {target}".strip(),
            "expected": item.get("expected", "") or "",
        })
    return out


def patch_steps_selector(steps: Any, failed: str, healed: str) -> list[dict[str, Any]] | None:
    """在内存副本里把失效定位器替换为自愈结果（供本次重试使用，不落库）。

    只改与 ``failed`` 匹配的元素选择器；没有任何匹配时返回 None，让调用方放弃重试。
    """
    if not isinstance(steps, list) or not failed:
        return None
    changed = False
    patched: list[dict[str, Any]] = []
    for step in steps:
        if not isinstance(step, dict):
            patched.append(step)
            continue
        if step.get("action") == failed:
            step = {**step, "action": healed}
            changed = True
        element = step.get("element")
        if isinstance(element, dict) and element.get("selector") == failed:
            step = {**step, "element": {**element, "selector": healed}}
            changed = True
        patched.append(step)
    return patched if changed else None
