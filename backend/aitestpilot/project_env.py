"""M2-1 项目环境配置（URL 一等化）。

以 CaseMind 项目名为关联键读取 ``atp_projects`` 的环境配置，在执行器统一注入
run 环境——表单/chat/CI/v1 全部 run 创建路径共用这一条代码路径，无需每个
端点各写一遍；表单显式传的 env 仍然逐键覆盖单次值。

凭证与登录用例（``credentials_json`` / ``login_case_id``，M2-3 消费）是**运行
时**数据：只经 :func:`load_project_config` 暴露给 Worker，绝不写进
``run.env_json``（run 详情/回放里不落凭证）。
"""
from __future__ import annotations

import json
from typing import Any

# 允许注入 run.env_json 的配置键（凭证/登录用例刻意排除）
_INJECTABLE_KEYS = ("base_url", "browser", "headless", "viewport", "timeout_seconds")


async def load_project_config(session: Any, project_id: str) -> dict[str, Any]:
    """按 CaseMind 项目名读环境配置；未配置返回 {}（调用方走默认值）。"""
    from backend.db.repository import Repository

    if not project_id:
        return {}
    repo = Repository("projects", session)
    row = await repo.find_by(project_name=project_id)
    if not row:
        return {}
    return row_to_config(row)


def row_to_config(row: Any) -> dict[str, Any]:
    """ORM 行 → 环境配置 dict；历史行/缺列全部安全降级到默认值。"""
    try:
        credentials = json.loads(getattr(row, "credentials_json", "") or "{}")
    except Exception:  # noqa: BLE001 - 凭证只影响登录注入，坏数据不阻断执行
        credentials = {}
    if not isinstance(credentials, dict):
        credentials = {}
    return {
        "base_url": getattr(row, "base_url", "") or "",
        "browser": getattr(row, "browser", "") or "chromium",
        "headless": bool(getattr(row, "headless", True)),
        "viewport": {
            "width": int(getattr(row, "viewport_w", None) or 1440),
            "height": int(getattr(row, "viewport_h", None) or 900),
        },
        "timeout_seconds": int(getattr(row, "timeout_seconds", None) or 30),
        "max_retries": int(getattr(row, "max_retries", None) or 1),
        "credentials": credentials,
        "login_case_id": getattr(row, "login_case_id", "") or "",
    }


def merge_run_env(config: dict[str, Any], run_env: dict[str, Any] | None) -> dict[str, Any]:
    """合并项目配置与 run 级 env：run 显式值优先，凭证永不入 run env。"""
    merged: dict[str, Any] = dict(run_env or {})
    if config:
        for key in _INJECTABLE_KEYS:
            value = config.get(key)
            if value in (None, ""):
                continue
            if key == "viewport":
                # run 级已带 viewport（dict）则不覆盖
                if not isinstance(merged.get("viewport"), dict) or not merged["viewport"]:
                    merged["viewport"] = value
                continue
            # 命中键存在且非空才视为"显式单次值"——headless=False 因此不会被覆盖
            if key not in merged or merged[key] in (None, ""):
                merged[key] = value
    # base_url 尾斜杠归一化（项目配置与 run 单次值统一处理）：
    # 脚本 f"{BASE_URL}/login" 会拼出 //login，实测导致路由漂移
    if merged.get("base_url"):
        merged["base_url"] = str(merged["base_url"]).rstrip("/")
    return merged


def config_max_retries(config: dict[str, Any]) -> int | None:
    """配置里的 max_retries；缺失/非法返回 None（调用方保留 run 现值）。0 = 不重试。"""
    try:
        value = int(config.get("max_retries"))
    except (TypeError, ValueError):
        return None
    return max(0, value)