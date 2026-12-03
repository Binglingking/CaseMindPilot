"""回归推荐 API — /api/atp/regression"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request

from backend.aitestpilot.db_executor import get_runner
from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()


@router.post("/regression/recommend")
async def regression_recommend(req: Request):
    """返回回归测试推荐 — 多因子评分算法。"""
    body = await req.json()
    project_id = body.get("project_id", "")
    async for db in get_db():
        case_repo = Repository("test_cases", db)
        bug_repo = Repository("bugs", db)
        cases = await case_repo.list(project_id=project_id)
        bugs = await bug_repo.list(project_id=project_id)

        # 计算历史失败用例
        failed_case_ids: set[str] = set()
        for bug in bugs:
            related = json.loads(getattr(bug, "related_case_ids_json", "[]") or "[]")
            for cid in related:
                failed_case_ids.add(cid)

        recs = []
        for tc in cases:
            priority = getattr(tc, "priority", "P2") or "P2"
            priority_weight = {"P0": 40, "P1": 25, "P2": 15, "P3": 5}.get(priority, 10)
            failure_weight = 35 if tc.id in failed_case_ids else 0
            hit_count = getattr(tc, "hit_count", 0) or 0
            golden_weight = 15 if hit_count >= 3 else 10 if hit_count >= 1 else 0
            history_weight = min(hit_count * 2, 10)
            score = priority_weight + failure_weight + golden_weight + history_weight

            reasons = []
            if priority_weight: reasons.append(f"优先级贡献 {priority_weight}")
            if failure_weight: reasons.append("存在历史失败或关联 Bug")
            if golden_weight: reasons.append("命中金牌或高频资产")
            if history_weight: reasons.append(f"执行命中贡献 {history_weight}")

            recs.append({
                "case_id": tc.id, "title": tc.title,
                "score": score,
                "reason": "；".join(reasons) if reasons else "基础回归候选",
                "score_parts": {
                    "priority": priority_weight, "history_failure": failure_weight,
                    "golden_asset": golden_weight, "execution_hits": history_weight,
                },
                "estimated_seconds": 12 + 3 * 4,
            })

        recs = sorted(recs, key=lambda x: x["score"], reverse=True)[:20]
        return {"recommendations": recs}


@router.post("/regression/execute")
async def execute_regression(req: Request):
    """M4-5：将选中的回归推荐用例创建为运行任务。"""
    body = await req.json()
    project_id = str(body.get("project_id") or "")
    case_ids = body.get("case_ids")
    if not project_id:
        raise HTTPException(400, "project_id 不能为空")
    if not isinstance(case_ids, list) or not case_ids:
        raise HTTPException(400, "至少选择一条回归用例")
    case_ids = list(dict.fromkeys(str(item) for item in case_ids if str(item)))
    async for db in get_db():
        cases = await Repository("test_cases", db).list(project_id=project_id)
        available = {item.id for item in cases}
        missing = [item for item in case_ids if item not in available]
        if missing:
            raise HTTPException(400, f"选中的用例不存在：{', '.join(missing)}")
        run = await Repository("test_runs", db).create({
            "id": _uid(),
            "project_id": project_id,
            "name": str(body.get("name") or f"回归执行（{len(case_ids)} 条）")[:256],
            "trigger_type": "REGRESSION",
            "triggered_by": "regression",
            "case_ids_json": json.dumps(case_ids),
            # M2-1 执行器统一注入项目环境；凭证不落 run 记录。
            "env_json": "{}",
            "status": "QUEUED",
            "summary_json": "{}",
            "progress_json": json.dumps({"current": 0, "total": len(case_ids), "percent": 0, "message": "回归执行排队中"}),
            "created_at": _now(),
        })
        get_runner().enqueue(run.id)
        return {"id": run.id, "project_id": project_id, "case_ids": case_ids, "status": "QUEUED"}
