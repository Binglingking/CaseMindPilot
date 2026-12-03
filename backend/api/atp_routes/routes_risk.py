"""风险驱动 API — /api/atp/risk（M7 实现）

提供风险评分计算、查询、仪表盘和策略查询功能。

所有端点需要 Feature Flag `enable_atp_risk_driven` 开启后才注册。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from ._helpers import _uid, _now

router = APIRouter()


@router.post("/risk/score")
async def trigger_risk_scoring(req: Request):
    """触发全项目风险评分计算。

    请求体：
        {
            "project_id": "项目ID"
        }

    流程：
        1. 获取项目所有用例
        2. 构建项目上下文（Bug 统计、覆盖率等）
        3. 逐条计算风险评分
        4. 写入 DB（test_cases.risk_score）
        5. 返回仪表盘数据
    """
    body = await req.json()
    project_id = body.get("project_id", "")

    if not project_id:
        raise HTTPException(400, "project_id is required")

    from backend.aitestpilot.risk_scorer import score_project

    try:
        dashboard = await score_project(project_id)
        return {
            "status": "ok",
            "project_id": project_id,
            "dashboard": dashboard.to_dict(),
            "available": True,
        }
    except Exception as e:
        raise HTTPException(500, f"风险评分计算失败：{e}")


@router.get("/risk/scores")
async def get_risk_scores(
    project_id: str = Query(..., description="项目 ID"),
    risk_level: str = Query("", description="按风险等级筛选：high/medium/low"),
    module: str = Query("", description="按模块筛选"),
    sort_by: str = Query("risk_score", description="排序字段：risk_score/priority"),
    limit: int = Query(100, description="返回数量上限"),
    req: Request = None,
):
    """获取项目的风险评分列表。

    支持按风险等级、模块筛选，按风险评分或优先级排序。
    """
    if not project_id:
        raise HTTPException(400, "project_id is required")

    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.risk_scorer import RiskScorer, risk_level as get_level

    async with async_session_factory() as session:
        case_repo = Repository("test_cases", session)
        bug_repo = Repository("bugs", session)

        cases = await case_repo.list(project_id=project_id)
        bugs = await bug_repo.list(project_id=project_id)

        if not cases:
            return {
                "scores": [],
                "total": 0,
                "available": True,
                "message": "该项目暂无用例",
            }

        # 构建上下文
        scorer = RiskScorer()
        ctx = await scorer._build_project_context(
            session=session,
            project_id=project_id,
            cases=cases,
            bugs=bugs,
        )

        # 逐条评分
        breakdowns = []
        for case in cases:
            bd = await scorer.score_case(case, ctx)
            breakdowns.append(bd)

        # 筛选
        if risk_level:
            breakdowns = [b for b in breakdowns if b.risk_level == risk_level]

        if module:
            breakdowns = [b for b in breakdowns if b.module == module]

        # 排序
        if sort_by == "priority":
            priority_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
            breakdowns.sort(key=lambda b: priority_order.get(b.priority, 99))
        else:
            breakdowns.sort(key=lambda b: b.total_score, reverse=True)

        # 截断
        breakdowns = breakdowns[:limit]

        return {
            "scores": [b.to_dict() for b in breakdowns],
            "total": len(breakdowns),
            "available": True,
        }


@router.get("/risk/scores/{case_id}")
async def get_case_risk_detail(
    case_id: str,
    project_id: str = Query(..., description="项目 ID"),
    req: Request = None,
):
    """获取单个用例的详细风险评分。

    返回完整的评分明细，包含四维分解和动态调整原因。
    """
    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.risk_scorer import RiskScorer

    async with async_session_factory() as session:
        case_repo = Repository("test_cases", session)
        bug_repo = Repository("bugs", session)

        case = await case_repo.get(case_id)
        if not case:
            raise HTTPException(404, "用例不存在")

        cases = await case_repo.list(project_id=project_id)
        bugs = await bug_repo.list(project_id=project_id)

        scorer = RiskScorer()
        ctx = await scorer._build_project_context(
            session=session,
            project_id=project_id,
            cases=cases,
            bugs=bugs,
        )

        breakdown = await scorer.score_case(case, ctx)

        # 同时返回策略信息
        from backend.aitestpilot.risk_strategy import RiskStrategyEngine

        engine = RiskStrategyEngine()
        decision = engine.decide(
            case_id=case_id,
            risk_score=breakdown.total_score,
        )

        return {
            "case_id": case_id,
            "breakdown": breakdown.to_dict(),
            "strategy": decision.to_dict(),
            "available": True,
        }


@router.get("/risk/dashboard")
async def get_risk_dashboard(
    project_id: str = Query(..., description="项目 ID"),
    req: Request = None,
):
    """获取项目风险仪表盘数据。

    返回：
    - 风险分布概览（高/中/低风险数量）
    - 平均风险评分
    - Top 10 高风险模块
    - Top 10 高风险用例
    """
    if not project_id:
        raise HTTPException(400, "project_id is required")

    from backend.aitestpilot.risk_scorer import score_project

    try:
        dashboard = await score_project(project_id)
        return {
            "project_id": project_id,
            "dashboard": dashboard.to_dict(),
            "available": True,
        }
    except Exception as e:
        raise HTTPException(500, f"仪表盘数据获取失败：{e}")


@router.get("/risk/strategy")
async def get_risk_strategy_info(
    risk_score: int = Query(..., description="风险评分 0-100"),
    req: Request = None,
):
    """查询指定风险评分对应的执行策略。

    返回：
    - 风险等级
    - 执行频率
    - 告警级别
    - CI 中是否可跳过
    """
    from backend.aitestpilot.risk_strategy import get_risk_strategy

    strategy = get_risk_strategy(risk_score)
    return {
        "risk_score": risk_score,
        "strategy": strategy,
        "available": True,
    }


@router.post("/risk/decisions")
async def get_execution_decisions(req: Request):
    """批量获取风险驱动的执行决策。

    请求体：
        {
            "project_id": "项目ID",
            "trigger": "manual|ci_pr|ci_push|scheduled",
            "case_ids": ["case_id_1", ...]  // 可选，不传则全项目
        }

    返回按风险评分降序排列的执行决策列表。
    """
    body = await req.json()
    project_id = body.get("project_id", "")
    trigger = body.get("trigger", "manual")
    case_ids = body.get("case_ids", [])

    if not project_id:
        raise HTTPException(400, "project_id is required")

    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.risk_strategy import RiskStrategyEngine

    async with async_session_factory() as session:
        case_repo = Repository("test_cases", session)

        if case_ids:
            cases = []
            for cid in case_ids:
                tc = await case_repo.get(cid)
                if tc:
                    cases.append(tc)
        else:
            cases = await case_repo.list(project_id=project_id)

        if not cases:
            return {"decisions": [], "available": True, "message": "暂无用例"}

        cases_with_scores = [
            {
                "case_id": getattr(c, "id", ""),
                "risk_score": getattr(c, "risk_score", 0) or 0,
                "last_executed_at": getattr(c, "last_passed_at", "") or "",
            }
            for c in cases
        ]

        engine = RiskStrategyEngine()
        decisions = engine.decide_batch(cases_with_scores, trigger=trigger)

        must_execute = engine.filter_must_execute(decisions)
        ci_blocking = engine.filter_ci_blocking(decisions)

        return {
            "decisions": [d.to_dict() for d in decisions],
            "summary": {
                "total": len(decisions),
                "must_execute": len(must_execute),
                "ci_blocking": len(ci_blocking),
                "trigger": trigger,
            },
            "available": True,
        }