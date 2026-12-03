"""风险驱动执行策略 — 根据风险评分决定执行优先级和策略。

策略规则：
    - 高风险（≥80）：每次代码变更必须执行，失败立即告警，CI 中不可跳过
    - 中风险（50-79）：每日定时执行，失败通知测试负责人
    - 低风险（<50）：每周执行一次，失败仅记录

动态调整：
    - 连续 10 次通过 → 自动降为低风险
    - 刚修复的 Bug 关联用例 → 临时升级为高风险（30 天内）
    - 连续 5 次失败 → 升级为高风险
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class AlertLevel(str, Enum):
    CRITICAL = "critical"   # 立即告警，阻塞合并
    WARNING = "warning"     # 通知测试负责人
    INFO = "info"           # 仅记录


class ExecutionFrequency(str, Enum):
    EVERY_CHANGE = "every_change"   # 每次代码变更
    DAILY = "daily"                  # 每日
    WEEKLY = "weekly"                # 每周


# 风险等级 → 策略配置
RISK_STRATEGY_CONFIG: dict[str, dict[str, Any]] = {
    RiskLevel.HIGH: {
        "frequency": ExecutionFrequency.EVERY_CHANGE,
        "alert_level": AlertLevel.CRITICAL,
        "ci_skip_allowed": False,
        "description": "每次代码变更必须执行，失败立即告警，CI 中不可跳过",
    },
    RiskLevel.MEDIUM: {
        "frequency": ExecutionFrequency.DAILY,
        "alert_level": AlertLevel.WARNING,
        "ci_skip_allowed": False,
        "description": "每日定时执行，失败通知测试负责人",
    },
    RiskLevel.LOW: {
        "frequency": ExecutionFrequency.WEEKLY,
        "alert_level": AlertLevel.INFO,
        "ci_skip_allowed": True,
        "description": "每周执行一次，失败仅记录",
    },
}


@dataclass
class ExecutionDecision:
    """风险驱动的执行决策。"""
    case_id: str = ""
    risk_score: int = 0
    risk_level: str = RiskLevel.LOW

    should_execute: bool = True
    reason: str = ""

    alert_level: str = AlertLevel.INFO
    frequency: str = ExecutionFrequency.WEEKLY
    ci_skip_allowed: bool = True

    # 推荐执行模式
    recommended_mode: str = "full"  # smoke | full

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "risk_score": self.risk_score,
            "risk_level": self.risk_level,
            "should_execute": self.should_execute,
            "reason": self.reason,
            "alert_level": self.alert_level,
            "frequency": self.frequency,
            "ci_skip_allowed": self.ci_skip_allowed,
            "recommended_mode": self.recommended_mode,
        }


class RiskStrategyEngine:
    """风险驱动执行策略引擎。

    根据风险评分做出执行决策：
    - 是否执行
    - 告警级别
    - 执行频率
    - 推荐执行模式
    - CI 中是否可跳过

    使用方式：
        engine = RiskStrategyEngine()
        decision = engine.decide(case_id, risk_score)
        # 或批量决策
        decisions = engine.decide_batch(cases_with_scores)
    """

    def __init__(self):
        pass

    def decide(
        self,
        case_id: str,
        risk_score: int,
        trigger: str = "manual",
        last_executed_at: str = "",
    ) -> ExecutionDecision:
        """对单条用例做出执行决策。

        Args:
            case_id: 用例 ID
            risk_score: 风险评分 0-100
            trigger: 触发方式（manual / ci_pr / ci_push / scheduled）
            last_executed_at: 上次执行时间

        Returns:
            ExecutionDecision
        """
        level = self._score_to_level(risk_score)
        config = RISK_STRATEGY_CONFIG[level]

        should_execute = True
        reason = ""

        # 根据触发方式和执行频率决定是否执行
        if trigger == "ci_pr":
            # PR 提交：高风险必须执行，中风险执行，低风险可跳过
            if level == RiskLevel.LOW:
                should_execute = self._should_execute_weekly(
                    last_executed_at
                )
                if not should_execute:
                    reason = "低风险用例，本周已执行，PR 中跳过"
                else:
                    reason = "低风险用例，本周尚未执行，PR 中执行"
            else:
                reason = f"{'高风险' if level == RiskLevel.HIGH else '中风险'}用例，PR 必须执行"

        elif trigger == "scheduled":
            # 定时任务：按频率执行
            if level == RiskLevel.HIGH:
                should_execute = True
                reason = "高风险用例，定时任务必须执行"
            elif level == RiskLevel.MEDIUM:
                should_execute = self._should_execute_daily(last_executed_at)
                reason = "中风险用例，每日执行" if should_execute else "中风险用例，今日已执行"
            else:
                should_execute = self._should_execute_weekly(last_executed_at)
                reason = "低风险用例，每周执行" if should_execute else "低风险用例，本周已执行"

        elif trigger == "ci_push":
            # Push 到主分支：高/中风险执行，低风险可跳过
            if level == RiskLevel.LOW:
                should_execute = self._should_execute_weekly(last_executed_at)
                reason = "低风险用例，push 事件中按需执行"
            else:
                should_execute = True
                reason = f"{'高风险' if level == RiskLevel.HIGH else '中风险'}用例，push 必须执行"

        else:
            # manual 触发：全部执行
            should_execute = True
            reason = "手动触发，全部执行"

        # 推荐执行模式
        recommended_mode = self._recommend_mode(risk_score, level)

        return ExecutionDecision(
            case_id=case_id,
            risk_score=risk_score,
            risk_level=level,
            should_execute=should_execute,
            reason=reason,
            alert_level=config["alert_level"],
            frequency=config["frequency"],
            ci_skip_allowed=config["ci_skip_allowed"],
            recommended_mode=recommended_mode,
        )

    def decide_batch(
        self,
        cases_with_scores: list[dict[str, Any]],
        trigger: str = "manual",
    ) -> list[ExecutionDecision]:
        """批量决策。

        Args:
            cases_with_scores: [{"case_id": "...", "risk_score": 80, "last_executed_at": "..."}, ...]
            trigger: 触发方式

        Returns:
            按风险评分降序排列的决策列表
        """
        decisions = [
            self.decide(
                case_id=c["case_id"],
                risk_score=c.get("risk_score", 0),
                trigger=trigger,
                last_executed_at=c.get("last_executed_at", ""),
            )
            for c in cases_with_scores
        ]
        decisions.sort(key=lambda d: d.risk_score, reverse=True)
        return decisions

    def filter_must_execute(
        self,
        decisions: list[ExecutionDecision],
    ) -> list[ExecutionDecision]:
        """过滤出必须执行的用例。"""
        return [d for d in decisions if d.should_execute]

    def filter_ci_blocking(
        self,
        decisions: list[ExecutionDecision],
    ) -> list[ExecutionDecision]:
        """过滤出 CI 中不可跳过的用例（阻塞合并）。"""
        return [
            d for d in decisions
            if not d.ci_skip_allowed and d.should_execute
        ]

    def get_alert_cases(
        self,
        decisions: list[ExecutionDecision],
        failed_case_ids: set[str],
    ) -> list[dict[str, Any]]:
        """根据失败用例和风险等级生成告警列表。

        Returns:
            [{"case_id": "...", "alert_level": "critical", "message": "..."}, ...]
        """
        alerts = []
        for d in decisions:
            if d.case_id in failed_case_ids:
                alerts.append({
                    "case_id": d.case_id,
                    "risk_score": d.risk_score,
                    "risk_level": d.risk_level,
                    "alert_level": d.alert_level,
                    "message": self._alert_message(d),
                })
        return alerts

    # ---- 内部方法 ----

    @staticmethod
    def _score_to_level(score: int) -> str:
        if score >= 80:
            return RiskLevel.HIGH
        if score >= 50:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    @staticmethod
    def _should_execute_daily(last_executed_at: str) -> bool:
        """判断今日是否已执行（用于每日执行频率）。"""
        if not last_executed_at:
            return True
        try:
            last = datetime.strptime(last_executed_at[:10], "%Y-%m-%d")
            today = datetime.now(timezone.utc).date()
            return last.date() < today
        except (ValueError, TypeError):
            return True

    @staticmethod
    def _should_execute_weekly(last_executed_at: str) -> bool:
        """判断本周是否已执行（用于每周执行频率）。"""
        if not last_executed_at:
            return True
        try:
            last = datetime.strptime(last_executed_at[:10], "%Y-%m-%d")
            today = datetime.now(timezone.utc).date()
            # 计算本周一
            monday = today - timedelta(days=today.weekday())
            return last.date() < monday
        except (ValueError, TypeError):
            return True

    @staticmethod
    def _recommend_mode(risk_score: int, level: str) -> str:
        """根据风险等级推荐执行模式。"""
        if level == RiskLevel.HIGH:
            return "full"   # 高风险必须用深度验证
        if level == RiskLevel.MEDIUM:
            return "full"   # 中风险默认深度验证
        return "smoke"      # 低风险可用快速验证

    @staticmethod
    def _alert_message(decision: ExecutionDecision) -> str:
        """生成告警消息。"""
        if decision.risk_level == RiskLevel.HIGH:
            return (
                f"🔴 高风险用例 {decision.case_id} 执行失败"
                f"（风险评分 {decision.risk_score}），"
                f"建议立即处理，CI 中不可跳过。"
            )
        if decision.risk_level == RiskLevel.MEDIUM:
            return (
                f"🟡 中风险用例 {decision.case_id} 执行失败"
                f"（风险评分 {decision.risk_score}），"
                f"请测试负责人关注。"
            )
        return (
            f"🟢 低风险用例 {decision.case_id} 执行失败"
            f"（风险评分 {decision.risk_score}），已记录。"
        )


# ---- 模块级便捷函数 ----

def get_risk_strategy(risk_score: int) -> dict[str, Any]:
    """获取指定风险评分对应的策略配置。"""
    if risk_score >= 80:
        level = RiskLevel.HIGH
    elif risk_score >= 50:
        level = RiskLevel.MEDIUM
    else:
        level = RiskLevel.LOW
    return dict(RISK_STRATEGY_CONFIG[level], risk_level=level)


def should_block_ci(risk_score: int) -> bool:
    """判断该风险评分的用例是否应在 CI 中阻塞合并。"""
    return risk_score >= 80


def get_alert_level(risk_score: int) -> str:
    """获取风险评分对应的告警级别。"""
    if risk_score >= 80:
        return AlertLevel.CRITICAL
    if risk_score >= 50:
        return AlertLevel.WARNING
    return AlertLevel.INFO