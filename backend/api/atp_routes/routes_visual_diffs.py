"""视觉差异 API — /api/atp/visual-diffs

修复清单#14：原 POST /visual-diffs/compare 依赖已删除的旧版 JSON-file 实现模块
（aitestpilot/visual.py，import 即 ImportError），lazy import 必抛后被
except ImportError 吞成「PIL 未安装」的假提示。前端从未调用该端点，直接删除；
像素级视觉对比若后续要做，应在执行链路内实现而非复活旧 FS-store 代码。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Query, Request

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()


@router.get("/visual-diffs")
async def list_visual_diffs(case_id: str = Query(None), req: Request = None):
    """获取视觉差异列表。"""
    async for db in get_db():
        result_repo = Repository("test_results", db)
        rows = await result_repo.list()
        diffs = []
        for r in rows:
            vd = json.loads(getattr(r, "visual_diff_json", "{}") or "{}")
            if vd and vd.get("trace_url"):
                if case_id and r.case_id != case_id:
                    continue
                diffs.append({
                    "id": r.id, "run_id": r.run_id, "case_id": r.case_id,
                    "status": r.status,
                    "visual_diff": vd,
                    "created_at": r.created_at,
                })
        return diffs