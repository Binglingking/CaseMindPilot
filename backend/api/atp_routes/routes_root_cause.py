"""根因分析 API — /api/atp/runs/{run_id}/root-cause（M6 实现）

提供根因分析触发、结果查询和反馈功能。

所有端点需要 Feature Flag `enable_atp_root_cause` 开启后才注册。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request

from ._helpers import _uid, _now

router = APIRouter()


@router.post("/runs/{run_id}/analyze-root-cause")
async def trigger_root_cause_analysis(run_id: str, req: Request):
    """触发根因分析。

    流程：
        1. 获取 run 的失败结果
        2. 收集多维度信号（测试结果、时间、Git 变更等）
        3. 执行规则 + AI 推理
        4. 将结果写入 run 的 summary_json
    """
    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.root_cause import RootCauseAnalyzer, save_root_cause_report
    from backend.aitestpilot.git_client import GitClient

    async with async_session_factory() as session:
        run_repo = Repository("test_runs", session)
        run = await run_repo.get(run_id)
        if not run:
            raise HTTPException(404, "Run not found")

        # 获取失败的结果
        result_repo = Repository("test_results", session)
        all_results = await result_repo.list(run_id=run_id)
        failed_results = [r for r in all_results if getattr(r, "status", "") == "FAILED"]

        if not failed_results:
            return {
                "run_id": run_id,
                "analysis": {
                    "category": "none",
                    "confidence": 1.0,
                    "evidence_chain": ["没有失败的用例，无需分析"],
                    "fix_suggestion": "",
                },
                "available": True,
            }

        # 获取关联用例
        case_repo = Repository("test_cases", session)
        case_ids = list(set(getattr(r, "case_id", "") for r in failed_results))
        cases = []
        for cid in case_ids:
            tc = await case_repo.get(cid)
            if tc:
                cases.append(tc)

        # 尝试 Git 集成
        git_client = None
        try:
            import os
            repo_path = os.getcwd()
            git_client = GitClient(repo_path)
            if not await git_client.is_available():
                git_client = None
        except Exception:
            pass

        # 执行分析
        analyzer = RootCauseAnalyzer(git_client=git_client)
        report = await analyzer.analyze(run, failed_results, cases, use_ai=True)

        # 保存结果
        await save_root_cause_report(run_id, report)

        return {
            "run_id": run_id,
            "analysis": report.to_dict(),
            "available": True,
        }


@router.get("/runs/{run_id}/root-cause")
async def get_root_cause(run_id: str, req: Request = None):
    """获取根因分析结果。

    如果尚未分析，返回提示。
    """
    from backend.aitestpilot.root_cause import get_root_cause_report

    report = await get_root_cause_report(run_id)
    if report:
        return {
            "run_id": run_id,
            "analysis": report,
            "available": True,
        }

    return {
        "run_id": run_id,
        "analysis": None,
        "available": False,
        "message": "尚未执行根因分析，请先 POST /runs/{run_id}/analyze-root-cause",
    }


@router.post("/runs/{run_id}/root-cause/feedback")
async def submit_root_cause_feedback(run_id: str, req: Request):
    """提交根因分析准确性反馈。

    请求体：
        {
            "accuracy": 1-5,    // 1=完全不准确, 5=非常准确
            "comment": "反馈意见"
        }
    """
    body = await req.json()
    accuracy = body.get("accuracy", 0)
    comment = body.get("comment", "")

    if not isinstance(accuracy, int) or accuracy < 1 or accuracy > 5:
        raise HTTPException(400, "accuracy must be an integer between 1 and 5")

    from backend.aitestpilot.root_cause import submit_root_cause_feedback as do_feedback

    success = await do_feedback(run_id, accuracy, comment)
    if not success:
        raise HTTPException(404, "Run not found or feedback submission failed")

    return {
        "run_id": run_id,
        "accuracy": accuracy,
        "status": "submitted",
        "message": "反馈已提交，感谢！",
    }