"""自愈引擎 API — /api/atp/self-healing（M1 实现）

提供选择器指纹收集、手动自愈触发、自愈事件查询和统计功能。

所有端点需要 Feature Flag `enable_atp_self_healing` 开启后才注册。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()


@router.get("/self-healing/stats")
async def healing_stats(
    project_id: str = Query(""),
    req: Request = None,
):
    """自愈成功率统计。

    返回总体自愈事件数、成功率、按策略分布。
    """
    from backend.aitestpilot.self_healing import get_healing_stats
    return await get_healing_stats(project_id)


@router.get("/self-healing/events")
async def healing_events(
    case_id: str = Query(""),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    req: Request = None,
):
    """自愈事件历史（脚本实体已下线，按 case_id 过滤）。"""
    from backend.aitestpilot.self_healing import get_healing_events
    events = await get_healing_events(
        case_id=case_id,
        limit=limit,
        offset=offset,
    )
    return {"events": events, "total": len(events), "limit": limit, "offset": offset}


@router.post("/self-healing/collect-fingerprints")
async def collect_fingerprints(req: Request):
    """为指定用例收集选择器指纹。

    请求体：
        {
            "case_id": "用例ID",
            "base_url": "目标页面URL（可选，默认从项目设置读取）"
        }

    流程：
        1. 读取用例的执行步骤（唯一执行源）
        2. 在目标页面执行一次选择器扫描（不执行用例逻辑）
        3. 将收集到的指纹写入 test_cases
    """
    body = await req.json()
    case_id = body.get("case_id", "")
    if not case_id:
        raise HTTPException(400, "case_id is required")

    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.selector_fingerprint import (
        SelectorFingerprintBuilder,
        fingerprints_to_json,
    )

    async with async_session_factory() as session:
        # 获取用例
        case_repo = Repository("test_cases", session)
        test_case = await case_repo.get(case_id)
        if not test_case:
            raise HTTPException(404, "Case not found")

        # 执行步骤是唯一执行源：没有执行步骤的用例属「仅人工」，无元素可采集
        from backend.aitestpilot.exec_steps import load_exec_steps, steps_as_descriptions
        exec_steps, _err = load_exec_steps(test_case)
        if not exec_steps:
            raise HTTPException(400, "该用例没有执行步骤（仅人工用例），无法采集元素指纹")

        steps_data = [
            {
                "step_no": item["step_no"],
                "action": item["action"],
                "expected": item.get("expected", ""),
                "selector": (item.get("element") or {}).get("selector", ""),
            }
            for item in steps_as_descriptions(exec_steps)
        ]
        for original, described in zip(exec_steps, steps_data):
            described["selector"] = str((original.get("element") or {}).get("selector") or "")

        # 获取项目 base_url
        base_url = body.get("base_url", "")
        if not base_url:
            project_repo = Repository("projects", session)
            # M1-1：按项目名查环境配置（atp_projects 是环境配置表，主键不是项目名）
            project = await project_repo.find_by(project_name=test_case.project_id)
            if project:
                base_url = getattr(project, "base_url", "") or "about:blank"

    # 在 Playwright 中收集指纹
    try:
        from playwright.async_api import async_playwright

        fingerprints = []
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            try:
                if base_url and base_url != "about:blank":
                    await page.goto(base_url, timeout=15000, wait_until="domcontentloaded")

                builder = SelectorFingerprintBuilder()
                fingerprints = await builder.collect_from_script_steps(
                    page, steps_data, base_url
                )
            finally:
                await browser.close()

        # 写回数据库
        fps_json = fingerprints_to_json(fingerprints)

        async with async_session_factory() as session:
            await Repository("test_cases", session).update(case_id, {
                "selector_fingerprints_json": fps_json,
                "updated_at": _now(),
            })

        return {
            "case_id": case_id,
            "fingerprints_collected": len(fingerprints),
            "fingerprints": [fp.to_dict() for fp in fingerprints],
        }

    except ImportError:
        # Playwright 未安装，返回模拟结果
        mock_fingerprints = _build_mock_fingerprints(steps_data)
        return {
            "case_id": case_id,
            "fingerprints_collected": len(mock_fingerprints),
            "fingerprints": mock_fingerprints,
            "warning": "Playwright 未安装，返回模拟指纹。安装 Playwright 后重新收集。",
        }
    except Exception as e:
        raise HTTPException(500, f"Fingerprint collection failed: {str(e)[:200]}")


@router.post("/self-healing/heal")
async def trigger_healing(req: Request):
    """手动触发单条用例的自愈。

    请求体：
        {
            "case_id": "用例ID",
            "run_id": "执行ID（可选）",
            "failed_selector": "失效的选择器",
            "step_index": 0
        }

    流程：
        1. 加载用例的已有指纹
        2. 在目标页面执行三层自愈
        3. 记录自愈事件
        4. 更新指纹库
    """
    body = await req.json()
    case_id = body.get("case_id", "")
    failed_selector = body.get("failed_selector", "")
    step_index = body.get("step_index", 0)

    if not case_id:
        raise HTTPException(400, "case_id is required")
    if not failed_selector:
        raise HTTPException(400, "failed_selector is required")

    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository
    from backend.aitestpilot.selector_fingerprint import fingerprints_from_json
    from backend.aitestpilot.self_healing import (
        SelfHealingEngine,
        record_healing_event,
        update_fingerprints_in_db,
    )

    async with async_session_factory() as session:
        case_repo = Repository("test_cases", session)
        test_case = await case_repo.get(case_id)
        if not test_case:
            raise HTTPException(404, "Case not found")

        # 加载已有指纹
        fps_json = getattr(test_case, "selector_fingerprints_json", "{}") or "{}"
        fingerprints = fingerprints_from_json(fps_json)

        # 获取 base_url
        base_url = body.get("base_url", "")
        if not base_url:
            project_repo = Repository("projects", session)
            # M1-1：按项目名查环境配置（atp_projects 主键不是项目名，误用 uuid 必 404）
            project = await project_repo.find_by(project_name=test_case.project_id)
            if project:
                base_url = getattr(project, "base_url", "") or "about:blank"

    # 执行自愈
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            try:
                if base_url and base_url != "about:blank":
                    await page.goto(base_url, timeout=15000, wait_until="domcontentloaded")

                engine = SelfHealingEngine()
                outcome = await engine.heal(
                    page=page,
                    fingerprints=fingerprints,
                    failed_selector=failed_selector,
                    case_id=case_id,
                    step_index=step_index,
                )
            finally:
                await browser.close()

        # 记录自愈事件
        await record_healing_event(
            case_id=case_id,
            original_selector=failed_selector,
            healed_selector=outcome.healed_selector,
            strategy=outcome.strategy,
            success=outcome.success,
            ai_reasoning=outcome.ai_reasoning,
        )

        # 更新指纹库
        if outcome.success:
            updated_fps = engine.update_fingerprints_after_heal(
                fingerprints=fingerprints,
                failed_selector=failed_selector,
                healed_selector=outcome.healed_selector,
                strategy=outcome.strategy,
                step_index=step_index,
            )
            await update_fingerprints_in_db(
                case_id=case_id,
                fingerprints=updated_fps,
            )

        return {
            "case_id": case_id,
            "success": outcome.success,
            "strategy": outcome.strategy,
            "original_selector": outcome.original_selector,
            "healed_selector": outcome.healed_selector,
            "layer": outcome.layer,
            "attempt_count": outcome.attempt_count,
            "duration_ms": outcome.duration_ms,
            "ai_reasoning": outcome.ai_reasoning,
        }

    except ImportError:
        raise HTTPException(500, "Playwright 未安装，无法执行自愈。请安装 Playwright 运行时。")
    except Exception as e:
        raise HTTPException(500, f"Self-healing failed: {str(e)[:200]}")


def _build_mock_fingerprints(steps: list[dict]) -> list[dict]:
    """构建模拟指纹（Playwright 不可用时使用）。"""
    mock = []
    for i, step in enumerate(steps):
        action = step.get("action", "")
        selector = step.get("selector", "")
        primary = selector or f"mock-selector-{i+1}"
        mock.append({
            "step_index": step.get("step_no", i + 1),
            "primary_selector": primary,
            "candidates": [
                {"selector": primary, "strategy": "css", "stability": "medium"},
                {"selector": f"text=\"{action[:30]}\"", "strategy": "text", "stability": "medium"},
                {"selector": f"//*[contains(text(),'{action[:20]}')]", "strategy": "xpath", "stability": "lowest"},
            ],
            "element_semantic": f"模拟元素: {action[:50]}",
            "tag_name": "button",
            "nearby_text": action[:50],
            "page_context": "模拟页面上下文",
            "created_at": _now(),
        })
    return mock


# ---- 红线 1（2026-09-21）：自愈建议的人工确认闸门 ----
#
# 自愈只写入候选 + pending_review，不再静默改写主定位器。下面的端点把「建议」
# 暴露出来给审核 UI，并在人工确认后才允许提升为主定位器；拒绝则丢弃建议。


@router.get("/self-healing/pending")
async def pending_healing_suggestions(
    case_id: str = Query(""),
    req: Request = None,
):
    """列出某用例下所有待人工确认的自愈建议（before/after 由 UI 展示）。"""
    from backend.aitestpilot.selector_fingerprint import fingerprints_from_json

    async for db in get_db():
        case = await Repository("test_cases", db).get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        fingerprints = fingerprints_from_json(
            getattr(case, "selector_fingerprints_json", "") or "{}"
        )
        items = [
            {
                "step_index": fp.step_index,
                "primary_selector": fp.primary_selector,
                "healed_from": fp.healed_from,
                "healed_to": fp.healed_to,
                "healed_at": fp.healed_at,
                "candidates": [c.selector for c in fp.candidates if c.healed_from],
            }
            for fp in fingerprints
            if fp.pending_review
        ]
        return {"case_id": case_id, "items": items, "total": len(items)}


@router.post("/self-healing/confirm")
async def confirm_healing_suggestion(req: Request):
    """人工确认/拒绝自愈建议。

    请求体：``{"case_id": str, "step_index": int, "accept": bool,
    "selector": str(可选，accept 时替代 healed_to)}``

    accept=False 时丢弃建议候选并清除待确认标记，主定位器保持不变。
    """
    from backend.aitestpilot.selector_fingerprint import (
        fingerprints_from_json,
        fingerprints_to_json,
    )
    from backend.aitestpilot.self_healing import confirm_healed_fingerprint

    try:
        body = await req.json()
    except Exception:
        body = {}
    case_id = str(body.get("case_id") or "").strip()
    if not case_id:
        raise HTTPException(400, "case_id 不能为空")
    step_index = int(body.get("step_index") or 0)
    accept = bool(body.get("accept", True))

    async for db in get_db():
        repo = Repository("test_cases", db)
        case = await repo.get(case_id)
        if not case:
            raise HTTPException(404, "Case not found")
        fingerprints = fingerprints_from_json(
            getattr(case, "selector_fingerprints_json", "") or "{}"
        )
        target = next(
            (fp for fp in fingerprints if fp.pending_review and (
                fp.step_index == step_index if step_index else True
            )),
            None,
        )
        if target is None:
            raise HTTPException(404, "没有待确认的自愈建议")

        if accept:
            confirm_healed_fingerprint(target, str(body.get("selector") or ""))
        else:
            # 拒绝：移除 healed_* 标记的候选，避免下次又冒出来
            target.candidates = [c for c in target.candidates if not c.healed_from]
            target.pending_review = False
            target.healed_from = target.healed_to = target.healed_at = ""

        await repo.update(case_id, {
            "selector_fingerprints_json": fingerprints_to_json(fingerprints),
            "updated_at": _now(),
        })
        return {
            "case_id": case_id,
            "accepted": accept,
            "primary_selector": target.primary_selector,
            "remaining_pending": sum(1 for fp in fingerprints if fp.pending_review),
        }
