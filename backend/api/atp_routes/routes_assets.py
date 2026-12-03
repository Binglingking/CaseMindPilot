"""资产库 + 相似度匹配 API — /api/atp/assets"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()


def _asset_quality_score(case: Any) -> int:
    """计算资产质量分。"""
    score = 40
    if getattr(case, "review_status", "") == "APPROVED":
        score += 15
    if getattr(case, "automation_status", "") == "VERIFIED":
        score += 20
    hit_count = getattr(case, "hit_count", 0) or 0
    score += min(hit_count * 5, 20)
    if hit_count >= 3:
        score += 10
    return min(score, 100)


def _extract_keywords(text: str) -> list[str]:
    """CJK 感知的关键词提取。"""
    normalized = "".join(
        ch.lower() if ch.isalnum() or "一" <= ch <= "鿿" else " "
        for ch in text
    )
    words = [word for word in normalized.split() if len(word) >= 2]
    cjk_text = "".join(ch for ch in text if "一" <= ch <= "鿿")
    cjk_bigrams = [cjk_text[i:i+2] for i in range(max(len(cjk_text) - 1, 0))]
    cjk_trigrams = [cjk_text[i:i+3] for i in range(max(len(cjk_text) - 2, 0))]
    seen: set[str] = set()
    result: list[str] = []
    for word in cjk_bigrams + cjk_trigrams + words:
        if word not in seen:
            seen.add(word)
            result.append(word)
    return result


@router.get("/assets")
async def list_assets(project_id: str = Query(...), req: Request = None):
    """列出已验证的用例资产（可复用的测试用例）。"""
    async for db in get_db():
        repo = Repository("test_cases", db)
        rows = await repo.list(project_id=project_id, automation_status="VERIFIED")
        return [{
            "id": r.id, "title": r.title, "case_type": r.case_type,
            "priority": r.priority, "hit_count": r.hit_count,
            "review_status": r.review_status,
            "automation_status": r.automation_status,
            "source": r.source,
            "tags": json.loads(getattr(r, "tags_json", "[]") or "[]"),
            "is_golden": (r.hit_count or 0) >= 3,
            "quality_score": _asset_quality_score(r),
        } for r in rows]


@router.post("/assets/promote")
async def promote_asset(req: Request):
    """将用例提升为已验证资产（VERIFIED 状态）。"""
    body = await req.json()
    async for db in get_db():
        repo = Repository("test_cases", db)
        case = await repo.get(body["case_id"])
        if not case:
            raise HTTPException(404, "Case not found")
        new_hit = (case.hit_count or 0) + 1
        await repo.update(body["case_id"], {
            "automation_status": "VERIFIED",
            "hit_count": new_hit,
            "updated_at": _now(),
        })
        return {"ok": True, "hit_count": new_hit, "is_golden": new_hit >= 3}


@router.post("/assets/similar")
async def find_similar_assets(req: Request):
    """查找与给定文本相似的已验证资产（CJK 感知关键词匹配）。"""
    body = await req.json()
    async for db in get_db():
        repo = Repository("test_cases", db)
        rows = await repo.list(project_id=body.get("project_id", ""), automation_status="VERIFIED")
        query_text = body.get("text", "")
        query_keywords = set(_extract_keywords(query_text))
        if not query_keywords:
            return {"assets": []}

        scored = []
        for r in rows:
            title = getattr(r, "title", "") or ""
            tags = json.loads(getattr(r, "tags_json", "[]") or "[]")
            asset_text = f"{title} {' '.join(tags)}"
            asset_keywords = set(_extract_keywords(asset_text))
            overlap = query_keywords & asset_keywords
            if not overlap:
                continue
            hit_count = getattr(r, "hit_count", 0) or 0
            score = len(overlap) * 10 + _asset_quality_score(r) + (20 if hit_count >= 3 else 0)
            scored.append((score, r))

        scored.sort(key=lambda x: x[0], reverse=True)
        limit = body.get("limit", 5)
        return {
            "assets": [{
                "id": r.id, "title": r.title, "case_type": r.case_type,
                "priority": r.priority, "hit_count": r.hit_count,
                "quality_score": _asset_quality_score(r),
                "is_golden": (r.hit_count or 0) >= 3,
                "tags": json.loads(getattr(r, "tags_json", "[]") or "[]"),
            } for _, r in scored[:limit]]
        }