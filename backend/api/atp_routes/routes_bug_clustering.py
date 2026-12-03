"""Bug 聚类 API — /api/atp/bugs/clusters（M3 实现）

提供 Bug 聚类触发、查询、详情和指派功能。

所有端点需要 Feature Flag `enable_atp_bug_clustering` 开启后才注册。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from ._helpers import _uid, _now

router = APIRouter()


@router.get("/bugs/clusters")
async def list_clusters(
    project_id: str = Query(...),
    req: Request = None,
):
    """查看聚类结果列表。

    返回所有聚类及其 Bug 数量、严重程度、根因摘要。
    """
    from backend.aitestpilot.bug_cluster import get_clusters_for_project
    clusters = await get_clusters_for_project(project_id)
    return {
        "clusters": clusters,
        "total": len(clusters),
        "available": True,
    }


@router.get("/bugs/clusters/{cluster_id}")
async def get_cluster(
    cluster_id: str,
    req: Request = None,
):
    """查看单个聚类详情。

    包含所有成员 Bug 的完整信息。
    """
    from backend.aitestpilot.bug_cluster import get_cluster_detail
    detail = await get_cluster_detail(cluster_id)
    if not detail:
        raise HTTPException(404, "Cluster not found")
    return detail


@router.post("/bugs/cluster")
async def trigger_clustering(req: Request):
    """触发 Bug 聚类。

    请求体：
        {
            "project_id": "项目ID",
            "use_ai": true  // 是否使用 AI 语义验证（可选，默认 true）
        }

    流程：
        1. 获取项目中所有未聚类的 Bug
        2. 执行 5 维聚类分析
        3. 将结果写入 bug_clusters 表
        4. 更新 bugs 表的 cluster_id
    """
    body = await req.json()
    project_id = body.get("project_id", "")
    if not project_id:
        raise HTTPException(400, "project_id is required")

    use_ai = body.get("use_ai", True)

    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.bug_cluster import BugClusterEngine, save_clusters_to_db

    async with async_session_factory() as session:
        bug_repo = Repository("bugs", session)
        # 获取所有未聚类的 Bug
        all_bugs = await bug_repo.list(project_id=project_id)
        unclustered = [
            b for b in all_bugs
            if not getattr(b, "cluster_id", None)
        ]

        if len(unclustered) < 2:
            return {
                "clusters_created": 0,
                "message": f"只有 {len(unclustered)} 个未聚类 Bug，至少需要 2 个才能聚类",
                "available": True,
            }

    # 执行聚类
    engine = BugClusterEngine()
    clusters = await engine.cluster(project_id, unclustered, use_ai=use_ai)

    if not clusters:
        return {
            "clusters_created": 0,
            "message": "未发现可聚类的 Bug 组",
            "available": True,
        }

    # 保存到数据库
    saved_ids = await save_clusters_to_db(project_id, clusters)

    return {
        "clusters_created": len(saved_ids),
        "cluster_ids": saved_ids,
        "bugs_processed": sum(c["bug_count"] for c in clusters),
        "clusters": clusters,
        "available": True,
    }


@router.put("/bugs/clusters/{cluster_id}/assign")
async def assign_cluster(
    cluster_id: str,
    req: Request,
):
    """指派聚类负责人。

    请求体：
        {
            "assignee": "负责人姓名"
        }
    """
    body = await req.json()
    assignee = body.get("assignee", "")
    if not assignee:
        raise HTTPException(400, "assignee is required")

    from backend.aitestpilot.bug_cluster import assign_cluster as do_assign
    success = await do_assign(cluster_id, assignee)
    if not success:
        raise HTTPException(404, "Cluster not found or assign failed")

    return {
        "cluster_id": cluster_id,
        "assignee": assignee,
        "status": "ASSIGNED",
    }