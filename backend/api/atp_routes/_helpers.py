"""AITestPilot 路由公共辅助函数。

所有子路由模块通过 ``from ._helpers import _uid, _now, ...`` 引用。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import Depends, HTTPException


def _uid() -> str:
    return str(uuid4())


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_features() -> dict:
    """读取 feature flags（Redis L1 → 文件 L2）。"""
    try:
        from backend.services import feature_store
        return feature_store.load_features().model_dump()
    except Exception:
        pass
    return {}


def _is_atp_enabled() -> bool:
    return _load_features().get("enable_aitestpilot", False)


async def _require_atp_enabled():
    """总开关运行时校验（修复清单#10）：模块关闭时所有 /api/atp 业务路由 403。

    作为路由依赖每请求求值——翻转开关立即生效，无需重启（此前 import 时
    条件挂载 + `_is_atp_enabled` 死代码，开关形同虚设）。
    """
    if not _is_atp_enabled():
        raise HTTPException(
            403, "AITestPilot 模块未启用：请先开启 enable_aitestpilot 总开关。")


def _flag_gate(flag: str):
    """按 feature flag 生成运行时依赖——替代 import 时的 if 条件挂载（改 flag 免重启）。"""
    async def _gate():
        if not _load_features().get(flag, False):
            raise HTTPException(403, f"该功能未启用（feature flag: {flag}）。")
    return _gate


def _ensure_casemind_project(project_name: str) -> None:
    """M1-1：按 CaseMind 项目名校验项目存在性（只读）。

    ATP 侧 ``atp_projects`` 是「项目环境配置表」，只有配置过测试环境的项目才有行；
    而 CaseMind 项目名才是全局事实主键。此前 v1/CI/自愈三处误用 uuid 主键去查这张
    表，导致未配置环境（或压根没配置）的项目一律 404——v1 需求创建接口实际不可用。
    这里统一查 CaseMind 项目（DB + 目录兜底），失败抛 404。
    """
    name = (project_name or "").strip()
    if not name:
        raise HTTPException(400, "project_id 不能为空")
    from backend.core.project import project_manager

    known = {str(p.get("name", "")) for p in project_manager.list_projects()}
    if name not in known:
        raise HTTPException(404, f"项目「{name}」不存在（请先在项目管理中创建）")


def _run_to_dict(r) -> dict:
    """将 TestRun ORM 对象序列化为字典（消除 routes_runs 和 routes_api_v1 重复）。"""
    import json
    return {
        "id": r.id, "project_id": r.project_id, "name": r.name,
        "case_ids": json.loads(r.case_ids_json or "[]"),
        "env": json.loads(r.env_json or "{}"),
        "status": r.status,
        "summary": json.loads(r.summary_json or "{}"),
        "progress": json.loads(r.progress_json or '{"current":0,"total":0,"percent":0,"message":""}'),
        "execution_mode": getattr(r, "execution_mode", "full") or "full",
        "triggered_by": getattr(r, "triggered_by", "manual") or "manual",
        # 归属用例集（临时「选用例执行」为空串：该 run 不属于任何集）
        "suite_id": getattr(r, "suite_id", "") or "",
        "created_at": r.created_at, "started_at": r.started_at, "finished_at": r.finished_at,
    }
