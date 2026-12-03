"""自愈引擎主逻辑 — 协调三层自愈流程。

架构：
    Layer 1: 候选选择器回退（从指纹库按优先级尝试）
    Layer 2: AI 视觉推理（LLM 分析截图+DOM）
    Layer 3: 人工介入队列（保留完整上下文）

自愈成功后：
    → 记录 healing_events 表
    → 更新 selector_fingerprints（加入新选择器）
    → 同类型修复累积 3 次 → 标记为可模板化
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.aitestpilot.selector_fingerprint import (
    SelectorCandidate,
    SelectorFingerprint,
    fingerprints_from_json,
    fingerprints_to_json,
)
from backend.aitestpilot.visual_healer import (
    HealResult,
    VisualSelectorHealer,
    capture_dom_snapshot,
)


# ---- 候选选择器优先级映射 ----
STRATEGY_PRIORITY_ORDER = {
    "data_testid": 0,
    "aria": 1,
    "text": 2,
    "css": 3,
    "xpath": 4,
}


@dataclass
class HealingOutcome:
    """单次自愈操作的完整结果。"""
    success: bool
    strategy: str  # candidate_fallback | ai_visual | ai_dom_only | manual_required
    original_selector: str
    healed_selector: str
    ai_reasoning: str = ""
    layer: int = 1  # 1 | 2 | 3
    attempt_count: int = 0  # 尝试的候选选择器数量
    duration_ms: int = 0


class SelfHealingEngine:
    """用例自愈引擎。

    使用方式：
        engine = SelfHealingEngine()
        outcome = await engine.heal(
            page=playwright_page,
            fingerprints=existing_fingerprints,
            failed_selector="button.login-btn",
            case_id="...",
        )
        if outcome.success:
            # 用 outcome.healed_selector 重试执行
    """

    def __init__(self, timeout_seconds: int = 15):
        self.timeout_seconds = timeout_seconds
        self.visual_healer = VisualSelectorHealer(timeout_seconds=timeout_seconds)

    async def heal(
        self,
        page: Any,
        fingerprints: list[SelectorFingerprint],
        failed_selector: str,
        case_id: str = "",
        step_index: int = 0,
    ) -> HealingOutcome:
        """对失败的选择器执行自愈流程。

        Args:
            page: Playwright Page 对象
            fingerprints: 该用例/步骤的已有选择器指纹列表
            failed_selector: 失效的选择器
            case_id: 用例 ID（用于记录事件）
            step_index: 步骤序号

        Returns:
            HealingOutcome，包含成功/失败状态和新选择器
        """
        started = time.perf_counter()

        # 找到失败步骤对应的指纹
        target_fp = self._find_fingerprint(fingerprints, failed_selector, step_index)

        # ---- Layer 1: 候选选择器回退 ----
        if target_fp and target_fp.candidates:
            outcome = await self._layer1_candidate_fallback(
                page, target_fp, failed_selector
            )
            if outcome.success:
                outcome.duration_ms = int((time.perf_counter() - started) * 1000)
                return outcome

        # ---- Layer 2: AI 视觉推理 ----
        outcome = await self._layer2_ai_visual(
            page, target_fp, failed_selector
        )
        if outcome.success:
            outcome.duration_ms = int((time.perf_counter() - started) * 1000)
            return outcome

        # ---- Layer 3: 人工介入 ----
        outcome = HealingOutcome(
            success=False,
            strategy="manual_required",
            original_selector=failed_selector,
            healed_selector="",
            ai_reasoning=outcome.ai_reasoning or "所有自愈策略均失败，需人工介入",
            layer=3,
            attempt_count=outcome.attempt_count,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return outcome

    async def _layer1_candidate_fallback(
        self,
        page: Any,
        fingerprint: SelectorFingerprint,
        failed_selector: str,
    ) -> HealingOutcome:
        """Layer 1: 按优先级尝试候选选择器。"""

        # 按优先级排序候选选择器
        sorted_candidates = sorted(
            fingerprint.candidates,
            key=lambda c: STRATEGY_PRIORITY_ORDER.get(c.strategy, 99),
        )

        attempt_count = 0
        for candidate in sorted_candidates:
            # 跳过当前已失效的选择器
            if candidate.selector == failed_selector:
                continue

            attempt_count += 1
            try:
                locator = page.locator(candidate.selector).first
                count = await locator.count()
                if count > 0:
                    # 验证元素可见
                    try:
                        await locator.wait_for(state="visible", timeout=2000)
                        return HealingOutcome(
                            success=True,
                            strategy=f"candidate_fallback:{candidate.strategy}",
                            original_selector=failed_selector,
                            healed_selector=candidate.selector,
                            ai_reasoning=f"候选选择器回退成功：{candidate.strategy} 策略",
                            layer=1,
                            attempt_count=attempt_count,
                        )
                    except Exception:
                        # 元素存在但不可见，继续尝试下一个
                        continue
            except Exception:
                continue

        return HealingOutcome(
            success=False,
            strategy="candidate_fallback",
            original_selector=failed_selector,
            healed_selector="",
            ai_reasoning=f"所有 {attempt_count} 个候选选择器均失败",
            layer=1,
            attempt_count=attempt_count,
        )

    async def _layer2_ai_visual(
        self,
        page: Any,
        fingerprint: SelectorFingerprint | None,
        failed_selector: str,
    ) -> HealingOutcome:
        """Layer 2: AI 视觉推理。"""

        try:
            # 捕获 DOM 快照
            dom_snapshot = await capture_dom_snapshot(page)

            # 捕获截图（可选，取决于模型是否支持视觉）
            screenshot_base64 = None
            try:
                screenshot_bytes = await page.screenshot(type="png", full_page=False)
                import base64
                screenshot_base64 = base64.b64encode(screenshot_bytes).decode("utf-8")
            except Exception:
                pass  # 截图失败不影响纯文本推理

            # 准备元素描述
            if fingerprint:
                element_desc = fingerprint.element_semantic
                tag_name = fingerprint.tag_name
                nearby_text = fingerprint.nearby_text
                page_context = fingerprint.page_context
            else:
                element_desc = f"选择器为 {failed_selector} 的元素"
                tag_name = ""
                nearby_text = ""
                page_context = ""

            # 调用 AI 视觉推理
            heal_result = await self.visual_healer.heal(
                dom_snapshot=dom_snapshot,
                original_element_desc=element_desc,
                original_selector=failed_selector,
                tag_name=tag_name,
                nearby_text=nearby_text,
                page_context=page_context,
                screenshot_base64=screenshot_base64,
            )

            if heal_result.success:
                # 验证 AI 返回的选择器是否有效
                try:
                    locator = page.locator(heal_result.selector).first
                    count = await locator.count()
                    if count > 0:
                        return HealingOutcome(
                            success=True,
                            strategy=heal_result.strategy,
                            original_selector=failed_selector,
                            healed_selector=heal_result.selector,
                            ai_reasoning=heal_result.reasoning,
                            layer=2,
                        )
                except Exception:
                    pass

                # AI 找到了选择器但页面验证失败
                return HealingOutcome(
                    success=False,
                    strategy="ai_visual",
                    original_selector=failed_selector,
                    healed_selector="",
                    ai_reasoning=f"AI 建议选择器 {heal_result.selector} 在页面验证失败",
                    layer=2,
                )

            return HealingOutcome(
                success=False,
                strategy="ai_visual",
                original_selector=failed_selector,
                healed_selector="",
                ai_reasoning=heal_result.reasoning,
                layer=2,
            )

        except Exception as e:
            return HealingOutcome(
                success=False,
                strategy="ai_visual",
                original_selector=failed_selector,
                healed_selector="",
                ai_reasoning=f"AI 视觉推理异常：{str(e)[:200]}",
                layer=2,
            )

    def _find_fingerprint(
        self,
        fingerprints: list[SelectorFingerprint],
        selector: str,
        step_index: int = 0,
    ) -> SelectorFingerprint | None:
        """从指纹列表中查找匹配的指纹。"""
        # 精确匹配选择器
        for fp in fingerprints:
            if fp.primary_selector == selector:
                return fp
            for c in fp.candidates:
                if c.selector == selector:
                    return fp

        # 按步骤序号匹配
        if step_index > 0:
            for fp in fingerprints:
                if fp.step_index == step_index:
                    return fp

        return None

    def update_fingerprints_after_heal(
        self,
        fingerprints: list[SelectorFingerprint],
        failed_selector: str,
        healed_selector: str,
        strategy: str,
        step_index: int = 0,
    ) -> list[SelectorFingerprint]:
        """自愈成功后更新指纹库。

        红线（2026-09-21 调研结论）：自愈**不得静默改写主定位器**。业界普遍的
        失败模式是「自愈把测试悄悄修到错误元素上，于是继续绿灯但校验的是错的东西」
        （mask drift）。因此这里只做两件事：

          1. 把愈合后的选择器作为**建议候选**写入 candidates；
          2. 在指纹上标记 ``pending_review``，主定位器保持脚本原始表达式不动
             ——既保证 ``_find_fingerprint`` 继续可命中，也保证人工确认前
             后续运行仍按原路径执行并在需要时再次触发自愈。

        人工确认入口见 :func:`confirm_healed_fingerprint`。
        """
        now = datetime.utcnow().isoformat()
        target_fp = self._find_fingerprint(fingerprints, failed_selector, step_index)

        if target_fp:
            # 将新选择器插入候选列表最前面
            new_candidate = SelectorCandidate(
                selector=healed_selector,
                strategy=strategy,
                stability="high",
                healed_from=failed_selector,
            )
            # 去重
            existing_selectors = {c.selector for c in target_fp.candidates}
            if healed_selector not in existing_selectors:
                target_fp.candidates.insert(0, new_candidate)
            # 静默改写主定位器的行为已移除：主定位器保持脚本原始表达式
            target_fp.pending_review = True
            target_fp.healed_from = failed_selector
            target_fp.healed_to = healed_selector
            target_fp.healed_at = now
            target_fp.created_at = now
        else:
            # 创建新指纹
            new_fp = SelectorFingerprint(
                step_index=step_index,
                primary_selector=healed_selector,
                candidates=[
                    SelectorCandidate(
                        selector=healed_selector,
                        strategy=strategy,
                        stability="high",
                        healed_from=failed_selector,
                    )
                ],
                element_semantic=f"自愈修复：{failed_selector} → {healed_selector}",
                created_at=now,
                pending_review=True,
                healed_from=failed_selector,
                healed_to=healed_selector,
                healed_at=now,
            )
            fingerprints.append(new_fp)

        return fingerprints


def confirm_healed_fingerprint(
    fingerprint: SelectorFingerprint,
    selector: str = "",
) -> SelectorFingerprint:
    """人工确认自愈建议：把 healed_to（或显式 selector）提为主选择器。

    这是**唯一**允许改写 ``primary_selector`` 的入口——由审核 UI 在人工看过
    before/after 之后调用。确认后清空待确认标记，并保留 healed_* 字段作为审计痕迹。
    """
    target = (selector or fingerprint.healed_to or "").strip()
    if not target:
        return fingerprint
    fingerprint.primary_selector = target
    fingerprint.pending_review = False
    fingerprint.created_at = datetime.utcnow().isoformat()
    # 被采纳的建议升为首选候选，后续运行优先用新定位器
    for candidate in fingerprint.candidates:
        if candidate.selector == target:
            candidate.stability = "highest"
            break
    return fingerprint


# ---- 数据库操作辅助函数 ----

async def record_healing_event(
    case_id: str,
    original_selector: str,
    healed_selector: str,
    strategy: str,
    success: bool,
    ai_reasoning: str = "",
) -> str | None:
    """记录自愈事件到 healing_events 表。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository
        from uuid import uuid4

        async with async_session_factory() as session:
            repo = Repository("healing_events", session)
            event = await repo.create({
                "id": str(uuid4()),
                "case_id": case_id,
                "script_id": "",
                "original_selector": original_selector,
                "healed_selector": healed_selector,
                "healing_strategy": strategy,
                "success": 1 if success else 0,
                "ai_reasoning": ai_reasoning[:1000],
                "created_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
            return event.id
    except Exception:
        return None


async def update_fingerprints_in_db(
    case_id: str,
    fingerprints: list[SelectorFingerprint],
) -> bool:
    """将更新后的指纹写回用例（脚本实体已下线，指纹只挂在用例上）。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        fps_json = fingerprints_to_json(fingerprints)

        async with async_session_factory() as session:
            case_repo = Repository("test_cases", session)
            await case_repo.update(case_id, {
                "selector_fingerprints_json": fps_json,
                "updated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            })

        return True
    except Exception:
        return False


async def get_healing_stats(project_id: str = "") -> dict[str, Any]:
    """获取自愈统计信息。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            repo = Repository("healing_events", session)
            events = await repo.list(project_id=project_id) if project_id else []

            if not events and project_id:
                events = await repo.list()

            total = len(events)
            if total == 0:
                return {
                    "total_events": 0,
                    "success_count": 0,
                    "failure_count": 0,
                    "success_rate": 0.0,
                    "by_strategy": {},
                    "available": True,
                }

            success_count = sum(1 for e in events if getattr(e, "success", 0) == 1)
            by_strategy: dict[str, int] = {}
            for e in events:
                strategy = getattr(e, "healing_strategy", "unknown")
                by_strategy[strategy] = by_strategy.get(strategy, 0) + 1

            return {
                "total_events": total,
                "success_count": success_count,
                "failure_count": total - success_count,
                "success_rate": round((success_count / total) * 100, 2),
                "by_strategy": by_strategy,
                "available": True,
            }
    except Exception:
        return {
            "total_events": 0,
            "success_count": 0,
            "failure_count": 0,
            "success_rate": 0.0,
            "by_strategy": {},
            "available": False,
        }


async def get_healing_events(
    case_id: str = "",
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """获取自愈事件列表。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            repo = Repository("healing_events", session)
            events = await repo.list(case_id=case_id) if case_id else await repo.list()

            result = []
            for e in events[offset:offset + limit]:
                result.append({
                    "id": e.id,
                    "case_id": getattr(e, "case_id", ""),
                    "script_id": getattr(e, "script_id", ""),
                    "original_selector": getattr(e, "original_selector", ""),
                    "healed_selector": getattr(e, "healed_selector", ""),
                    "healing_strategy": getattr(e, "healing_strategy", ""),
                    "success": bool(getattr(e, "success", 0)),
                    "ai_reasoning": getattr(e, "ai_reasoning", ""),
                    "created_at": getattr(e, "created_at", ""),
                })
            return result
    except Exception:
        return []


def is_selector_error(error_message: str) -> bool:
    """判断执行错误是否与选择器失效相关。"""
    if not error_message:
        return False
    error_lower = error_message.lower()
    selector_error_markers = [
        "selector",
        "locator",
        "element not found",
        "no element",
        "timeout",
        "waiting for",
        "strict mode violation",
        "resolve",
        "找不到",
        "未找到",
        "元素不存在",
        "选择器",
    ]
    return any(marker in error_lower for marker in selector_error_markers)
