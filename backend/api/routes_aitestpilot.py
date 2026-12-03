"""
AITestPilot API routes — 聚合入口，挂载于 /api/atp/

所有子路由模块在 backend/api/atp_routes/ 下，按领域拆分。
此文件负责：
1. 挂载基础路由（项目、用例、执行、Bug、报告、资产、回归、基线、对话、视觉对比），
   每请求运行时校验 enable_aitestpilot 总开关（修复清单#10——此前无条件挂载、开关无效）
2. 挂载新功能路由（自愈、Bug 聚类、根因分析、风险驱动、CI/CD），
   每请求运行时校验各自的 feature flag——改 flag 即生效，无需重启

No auth/audit — platform operates on project_id explicitly.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.atp_routes import (
    routes_projects, routes_cases,
    routes_runs, routes_bugs, routes_reports, routes_assets,
    routes_regression, routes_baselines, routes_chat,
    routes_visual_diffs, routes_settings,
    routes_self_healing, routes_bug_clustering,
    routes_root_cause, routes_risk, routes_ci,
    routes_api_specs,
    routes_ui_library,
    routes_ui_flows,
    routes_suites,
)
from backend.api.atp_routes._helpers import _load_features, _flag_gate, _require_atp_enabled

router = APIRouter(prefix="/atp")


# ---- Health / Features (保留在聚合入口，开放访问：前端读 flag、运维探活依赖) ----

@router.get("/features")
async def get_features():
    """Return feature flags (shared with CaseMind frontend)."""
    return _load_features()


@router.get("/health")
async def health():
    return {"status": "ok", "module": "aitestpilot"}


@router.get("/version")
async def version():
    return {"app": "CaseMindPilot", "version": "0.1.0"}


# ---- 基础路由（每请求运行时校验总开关）----

_atp_gate = [Depends(_require_atp_enabled)]

router.include_router(routes_projects.router, dependencies=_atp_gate)
router.include_router(routes_cases.router, dependencies=_atp_gate)
router.include_router(routes_runs.router, dependencies=_atp_gate)
router.include_router(routes_bugs.router, dependencies=_atp_gate)
router.include_router(routes_reports.router, dependencies=_atp_gate)
router.include_router(routes_assets.router, dependencies=_atp_gate)
router.include_router(routes_regression.router, dependencies=_atp_gate)
router.include_router(routes_baselines.router, dependencies=_atp_gate)
router.include_router(routes_chat.router, dependencies=_atp_gate)
router.include_router(routes_settings.router, dependencies=_atp_gate)
router.include_router(routes_visual_diffs.router, dependencies=_atp_gate)
# M3-1 接口契约导入 / 浏览（OpenAPI 3 / Swagger 2）
router.include_router(routes_api_specs.router, dependencies=_atp_gate)
# M5-1 页面探索 + 元素库（录制/编排/执行的接地基础）
router.include_router(routes_ui_library.router, dependencies=_atp_gate)
# M5-2/3/4 UI 编排流程（录制 → 结构化步骤 → 编译为确定性脚本）
router.include_router(routes_ui_flows.router, dependencies=_atp_gate)
# 用例集（批量执行主单位，执行记录按集归属）
router.include_router(routes_suites.router, dependencies=_atp_gate)


# ---- 新功能路由（每请求运行时校验各自 flag，改 flag 免重启）----

router.include_router(routes_self_healing.router,
                      dependencies=_atp_gate + [Depends(_flag_gate("enable_atp_self_healing"))])
router.include_router(routes_bug_clustering.router,
                      dependencies=_atp_gate + [Depends(_flag_gate("enable_atp_bug_clustering"))])
router.include_router(routes_root_cause.router,
                      dependencies=_atp_gate + [Depends(_flag_gate("enable_atp_root_cause"))])
router.include_router(routes_risk.router,
                      dependencies=_atp_gate + [Depends(_flag_gate("enable_atp_risk_driven"))])
router.include_router(routes_ci.router,
                      dependencies=_atp_gate + [Depends(_flag_gate("enable_atp_ci_integration"))])

# M4 API v1 路由由 main.py 直接挂载于 /api/v1（同样带运行时闸门）
