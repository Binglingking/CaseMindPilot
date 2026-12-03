"""智能模式选择器 — 根据用例特征和上下文自动选择执行模式。

决策规则（优先级从高到低）：
1. 视觉型用例 → 始终 Full
2. 有视觉断言 → 始终 Full
3. 用户手动指定 → 以用户指定为准
4. CI PR 触发 → Smoke（快速反馈）
5. 高风险用例（risk_score ≥ 8）→ 始终 Full
6. 最近 3 次都通过 → Smoke（已验证稳定）
7. 默认 → Full
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ExecutionContext:
    """执行上下文，包含影响模式选择的所有因素。"""
    trigger: str = "manual"  # manual | ci_pr | ci_push | scheduled | release
    user_specified_mode: str = ""  # 用户手动指定的模式（空=自动选择）
    project_default_mode: str = "full"  # 项目默认模式


class ExecutionModeSelector:
    """智能模式选择器。

    使用方式：
        selector = ExecutionModeSelector()
        mode = selector.select(case, context)
        # mode: "smoke" | "full"
    """

    # 高风险阈值
    HIGH_RISK_THRESHOLD = 8
    # 连续通过次数阈值
    CONSECUTIVE_PASS_THRESHOLD = 3

    def select(self, case: Any, context: ExecutionContext | None = None) -> str:
        """根据用例特征和上下文选择执行模式。

        Args:
            case: TestCase ORM 对象
            context: 执行上下文

        Returns:
            "smoke" 或 "full"
        """
        ctx = context or ExecutionContext()

        # 0. 用户手动指定 → 优先使用
        if ctx.user_specified_mode in ("smoke", "full"):
            return ctx.user_specified_mode

        # 1. 视觉型用例 → 必须 Full
        case_type = getattr(case, "case_type", "FUNCTIONAL") or "FUNCTIONAL"
        if case_type == "VISUAL":
            return "full"

        # 2. 有视觉断言 → 必须 Full
        visual_assertions = getattr(case, "visual_assertions", None)
        if visual_assertions:
            if isinstance(visual_assertions, list):
                if len(visual_assertions) > 0:
                    return "full"
            elif isinstance(visual_assertions, str):
                import json
                try:
                    parsed = json.loads(visual_assertions)
                    if isinstance(parsed, list) and len(parsed) > 0:
                        return "full"
                except (json.JSONDecodeError, TypeError):
                    pass

        # 3. CI PR 触发 → Smoke（快速反馈）
        if ctx.trigger == "ci_pr":
            return "smoke"

        # 4. 高风险用例 → 始终 Full
        risk_score = getattr(case, "risk_score", 0) or 0
        if risk_score >= self.HIGH_RISK_THRESHOLD:
            return "full"

        # 5. 最近 3 次 Smoke 都通过的 → 这次用 Smoke
        consecutive_pass = getattr(case, "consecutive_pass_count", 0) or 0
        if consecutive_pass >= self.CONSECUTIVE_PASS_THRESHOLD:
            return "smoke"

        # 6. 默认 Full
        return "full"

    def select_batch(
        self,
        cases: list[Any],
        context: ExecutionContext | None = None,
    ) -> dict[str, list[str]]:
        """批量选择模式，返回按模式分组的用例 ID 列表。

        Returns:
            {"smoke": ["case_id_1", ...], "full": ["case_id_2", ...]}
        """
        result: dict[str, list[str]] = {"smoke": [], "full": []}
        for case in cases:
            mode = self.select(case, context)
            case_id = getattr(case, "id", "")
            result[mode].append(case_id)
        return result

    def should_use_smoke(self, case: Any, context: ExecutionContext | None = None) -> bool:
        """便捷方法：判断是否应该使用 Smoke 模式。"""
        return self.select(case, context) == "smoke"

    def get_mode_description(self, mode: str) -> str:
        """获取模式的描述信息。"""
        descriptions = {
            "smoke": "Smoke 模式（API 级快速验证）：不启动浏览器，通过 HTTP 请求验证核心 API 是否正常。",
            "full": "Full 模式（深度验证）：启动真实浏览器，执行完整交互流程和视觉对比。",
            "auto": "自动模式：根据用例特征和上下文智能选择 Smoke 或 Full 模式。",
        }
        return descriptions.get(mode, f"未知模式：{mode}")

    def get_mode_stats(self, cases: list[Any], context: ExecutionContext | None = None) -> dict[str, Any]:
        """获取模式选择的统计信息。"""
        grouped = self.select_batch(cases, context)
        total = len(cases)
        smoke_count = len(grouped["smoke"])
        full_count = len(grouped["full"])
        return {
            "total": total,
            "smoke_count": smoke_count,
            "full_count": full_count,
            "smoke_ratio": round(smoke_count / total * 100, 1) if total > 0 else 0,
            "full_ratio": round(full_count / total * 100, 1) if total > 0 else 0,
        }