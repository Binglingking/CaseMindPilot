"""风险评分引擎 — 4 维加权模型，为每个测试用例计算风险评分。

评分公式：
    risk_score = business_importance × 40% + change_risk × 30%
               + defect_density × 20% + coverage_gap × 10%

动态调整：
    - 连续 10 次通过 → 自动降级（-10 分）
    - 最近修复的 Bug 关联用例 → 临时升级（+15 分，30 天内有效）
    - 连续 5 次失败 → 升级（+10 分）

评分范围：0-100，映射到三个风险等级：
    - 高风险（≥80）：每次代码变更必须执行
    - 中风险（50-79）：每日定时执行
    - 低风险（<50）：每周执行
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any


# ---- 风险等级常量 ----

RISK_HIGH = "high"
RISK_MEDIUM = "medium"
RISK_LOW = "low"

RISK_THRESHOLD_HIGH = 80
RISK_THRESHOLD_MEDIUM = 50


def risk_level(score: int) -> str:
    if score >= RISK_THRESHOLD_HIGH:
        return RISK_HIGH
    if score >= RISK_THRESHOLD_MEDIUM:
        return RISK_MEDIUM
    return RISK_LOW


# ---- 优先级 → 业务重要性映射 ----

PRIORITY_BUSINESS_SCORE: dict[str, int] = {
    "P0": 10,
    "P1": 7,
    "P2": 4,
    "P3": 2,
}


@dataclass
class RiskBreakdown:
    """单条用例的风险评分明细。"""
    case_id: str = ""
    case_title: str = ""
    total_score: int = 0
    risk_level: str = RISK_LOW

    # 四维分数（0-10 原始分）
    business_importance: float = 0.0
    change_risk: float = 0.0
    defect_density: float = 0.0
    coverage_gap: float = 0.0

    # 动态调整
    dynamic_adjustment: int = 0
    adjustment_reason: str = ""

    # 元信息
    module: str = ""
    priority: str = "P1"
    consecutive_pass: int = 0
    consecutive_fail: int = 0
    bug_count: int = 0
    total_cases_in_module: int = 0
    coverage_rate: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "case_title": self.case_title,
            "total_score": self.total_score,
            "risk_level": self.risk_level,
            "breakdown": {
                "business_importance": {
                    "score": self.business_importance,
                    "weight": 0.4,
                    "detail": f"优先级 {self.priority} → {self.business_importance:.0f} 分",
                },
                "change_risk": {
                    "score": self.change_risk,
                    "weight": 0.3,
                    "detail": self._change_risk_detail(),
                },
                "defect_density": {
                    "score": self.defect_density,
                    "weight": 0.2,
                    "detail": f"模块 {self.module} 历史 Bug {self.bug_count} 个 / {self.total_cases_in_module} 条用例",
                },
                "coverage_gap": {
                    "score": self.coverage_gap,
                    "weight": 0.1,
                    "detail": f"覆盖率 {self.coverage_rate:.0%}",
                },
            },
            "dynamic": {
                "adjustment": self.dynamic_adjustment,
                "reason": self.adjustment_reason,
            },
            "consecutive_pass": self.consecutive_pass,
            "consecutive_fail": self.consecutive_fail,
            "module": self.module,
            "priority": self.priority,
        }

    def _change_risk_detail(self) -> str:
        if self.change_risk >= 8:
            return "近期有大量代码变更（含 DB 变更或核心逻辑）"
        if self.change_risk >= 5:
            return "近期有小量代码变更"
        return "近期无代码变更"


@dataclass
class RiskDashboard:
    """项目级风险仪表盘数据。"""
    project_id: str = ""
    total_cases: int = 0
    scored_cases: int = 0
    high_risk_count: int = 0
    medium_risk_count: int = 0
    low_risk_count: int = 0
    average_score: float = 0.0
    top_risk_modules: list[dict[str, Any]] = field(default_factory=list)
    top_risk_cases: list[dict[str, Any]] = field(default_factory=list)
    risk_trend: list[dict[str, Any]] = field(default_factory=list)
    generated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "summary": {
                "total_cases": self.total_cases,
                "scored_cases": self.scored_cases,
                "high_risk": self.high_risk_count,
                "medium_risk": self.medium_risk_count,
                "low_risk": self.low_risk_count,
                "average_score": round(self.average_score, 1),
            },
            "top_risk_modules": self.top_risk_modules,
            "top_risk_cases": self.top_risk_cases,
            "risk_trend": self.risk_trend,
            "generated_at": self.generated_at,
        }


class RiskScorer:
    """风险评分引擎。

    使用方式：
        scorer = RiskScorer()
        # 单条评分
        breakdown = await scorer.score_case(case, project_context)
        # 全项目评分
        dashboard = await scorer.score_project(project_id)
    """

    # 权重配置
    WEIGHTS = {
        "business_importance": 0.4,
        "change_risk": 0.3,
        "defect_density": 0.2,
        "coverage_gap": 0.1,
    }

    # 动态调整阈值
    CONSECUTIVE_PASS_DOWNGRADE = 10      # 连续 N 次通过 → 降级
    CONSECUTIVE_FAIL_UPGRADE = 5          # 连续 N 次失败 → 升级
    DOWNGRADE_AMOUNT = -10                # 降级幅度
    UPGRADE_AMOUNT = 10                   # 升级幅度
    RECENT_FIX_UPGRADE = 15               # 最近修复关联升级
    RECENT_FIX_DAYS = 30                  # 修复后 N 天内保持升级

    WINDOW_DAYS = 90  # 历史数据窗口（只看最近 90 天）

    def __init__(self):
        pass

    async def score_case(
        self,
        test_case: Any,
        project_context: dict[str, Any] | None = None,
    ) -> RiskBreakdown:
        """对单条用例计算风险评分。

        Args:
            test_case: TestCase ORM 对象
            project_context: 项目级上下文（可选，包含 bug 统计、覆盖率等）

        Returns:
            RiskBreakdown 评分明细
        """
        ctx = project_context or {}

        case_id = getattr(test_case, "id", "")
        case_title = getattr(test_case, "title", "")
        priority = getattr(test_case, "priority", "P1") or "P1"
        module = getattr(test_case, "category", "") or "未分类"
        consecutive_pass = getattr(test_case, "consecutive_pass_count", 0) or 0
        consecutive_fail = getattr(test_case, "consecutive_fail_count", 0) or 0

        # 1. 业务重要性（40%）
        business_importance = self._calc_business_importance(priority)

        # 2. 变更风险（30%）
        change_risk = self._calc_change_risk(ctx)

        # 3. 缺陷密度（20%）
        bug_count = ctx.get("module_bug_counts", {}).get(module, 0)
        total_cases = ctx.get("module_case_counts", {}).get(module, 1) or 1
        defect_density = self._calc_defect_density(bug_count, total_cases)

        # 4. 覆盖缺口（10%）
        coverage_rate = ctx.get("coverage_rate", 0.8)
        coverage_gap = self._calc_coverage_gap(coverage_rate)

        # 加权总分
        raw_score = (
            business_importance * self.WEIGHTS["business_importance"]
            + change_risk * self.WEIGHTS["change_risk"]
            + defect_density * self.WEIGHTS["defect_density"]
            + coverage_gap * self.WEIGHTS["coverage_gap"]
        )

        # 原始分映射到 0-100（各维度原始分 0-10 → 加权后 0-10 → 乘 10 到 0-100）
        total_score = int(raw_score * 10)

        # 动态调整
        adjustment, reason = self._calc_dynamic_adjustment(
            consecutive_pass=consecutive_pass,
            consecutive_fail=consecutive_fail,
            ctx=ctx,
            case_id=case_id,
        )
        total_score = max(0, min(100, total_score + adjustment))

        return RiskBreakdown(
            case_id=case_id,
            case_title=case_title,
            total_score=total_score,
            risk_level=risk_level(total_score),
            business_importance=business_importance,
            change_risk=change_risk,
            defect_density=defect_density,
            coverage_gap=coverage_gap,
            dynamic_adjustment=adjustment,
            adjustment_reason=reason,
            module=module,
            priority=priority,
            consecutive_pass=consecutive_pass,
            consecutive_fail=consecutive_fail,
            bug_count=bug_count,
            total_cases_in_module=total_cases,
            coverage_rate=coverage_rate,
        )

    async def score_project(self, project_id: str) -> RiskDashboard:
        """对项目所有用例进行风险评分，返回仪表盘数据。

        此方法读取 DB，计算项目级上下文，然后逐条评分。
        """
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        async with async_session_factory() as session:
            case_repo = Repository("test_cases", session)
            bug_repo = Repository("bugs", session)

            cases = await case_repo.list(project_id=project_id)
            bugs = await bug_repo.list(project_id=project_id)

            if not cases:
                return RiskDashboard(
                    project_id=project_id,
                    generated_at=now,
                )

            # 构建项目上下文
            ctx = await self._build_project_context(
                session=session,
                project_id=project_id,
                cases=cases,
                bugs=bugs,
            )

            # 逐条评分
            breakdowns: list[RiskBreakdown] = []
            for case in cases:
                bd = await self.score_case(case, ctx)
                breakdowns.append(bd)

                # 同步写入 DB
                await case_repo.update(case.id, {"risk_score": bd.total_score})

            return self._build_dashboard(project_id, breakdowns, now)

    # ---- 各维度计算 ----

    def _calc_business_importance(self, priority: str) -> float:
        """计算业务重要性分数（0-10）。"""
        return float(PRIORITY_BUSINESS_SCORE.get(priority, 4))

    def _calc_change_risk(self, ctx: dict[str, Any]) -> float:
        """计算变更风险分数（0-10）。

        数据来源：
        - ctx["has_recent_changes"]: bool
        - ctx["change_size"]: int (行数)
        - ctx["has_core_logic_change"]: bool
        - ctx["has_db_schema_change"]: bool
        """
        score = 0.0
        if ctx.get("has_recent_changes"):
            score += 3.0
        if ctx.get("change_size", 0) > 200:
            score += 2.0
        if ctx.get("has_core_logic_change"):
            score += 2.0
        if ctx.get("has_db_schema_change"):
            score += 3.0

        # 没有变更信息时给默认分（中性）
        if not ctx.get("has_recent_changes") and score == 0:
            return 2.0  # 默认低风险

        return min(10.0, score)

    def _calc_defect_density(self, bug_count: int, total_cases: int) -> float:
        """计算缺陷密度分数（0-10）。

        density = bug_count / total_cases
        高密度（>0.5）→ 10 分
        中密度（0.2-0.5）→ 7 分
        低密度（<0.2）→ 4 分
        无 Bug → 2 分
        """
        if total_cases == 0:
            return 2.0

        density = bug_count / total_cases
        if density > 0.5:
            return 10.0
        if density > 0.2:
            return 7.0
        if density > 0:
            return 4.0
        return 2.0

    def _calc_coverage_gap(self, coverage_rate: float) -> float:
        """计算覆盖缺口分数（0-10）。

        覆盖率 < 60% → 10 分（高风险）
        覆盖率 60-80% → 7 分（中风险）
        覆盖率 > 80% → 4 分（低风险）
        """
        if coverage_rate < 0.6:
            return 10.0
        if coverage_rate < 0.8:
            return 7.0
        return 4.0

    def _calc_dynamic_adjustment(
        self,
        consecutive_pass: int,
        consecutive_fail: int,
        ctx: dict[str, Any],
        case_id: str,
    ) -> tuple[int, str]:
        """计算动态调整分。

        Returns:
            (adjustment, reason) 调整值和原因说明
        """
        adjustment = 0
        reasons: list[str] = []

        # 连续通过 → 降级
        if consecutive_pass >= self.CONSECUTIVE_PASS_DOWNGRADE:
            adjustment += self.DOWNGRADE_AMOUNT
            reasons.append(f"连续 {consecutive_pass} 次通过，自动降级 {self.DOWNGRADE_AMOUNT} 分")

        # 连续失败 → 升级
        if consecutive_fail >= self.CONSECUTIVE_FAIL_UPGRADE:
            adjustment += self.UPGRADE_AMOUNT
            reasons.append(f"连续 {consecutive_fail} 次失败，自动升级 +{self.UPGRADE_AMOUNT} 分")

        # 最近修复的 Bug 关联 → 临时升级
        recently_fixed_bug_case_ids = ctx.get("recently_fixed_bug_case_ids", set())
        if case_id in recently_fixed_bug_case_ids:
            adjustment += self.RECENT_FIX_UPGRADE
            reasons.append(f"最近 {self.RECENT_FIX_DAYS} 天内有修复的 Bug 关联，临时升级 +{self.RECENT_FIX_UPGRADE} 分")

        reason = "；".join(reasons) if reasons else "无动态调整"
        return adjustment, reason

    # ---- 项目上下文构建 ----

    async def _build_project_context(
        self,
        session: Any,
        project_id: str,
        cases: list[Any],
        bugs: list[Any],
    ) -> dict[str, Any]:
        """构建项目级上下文，供评分使用。"""
        ctx: dict[str, Any] = {}

        # 模块级 Bug 计数
        module_bug_counts: dict[str, int] = {}
        for bug in bugs:
            if getattr(bug, "status", "") != "CLOSED":
                # 从 Bug 的关联用例推断模块
                related = json.loads(getattr(bug, "related_case_ids_json", "[]") or "[]")
                for cid in related:
                    for case in cases:
                        if getattr(case, "id", "") == cid:
                            mod = getattr(case, "category", "") or "未分类"
                            module_bug_counts[mod] = module_bug_counts.get(mod, 0) + 1
                            break
        ctx["module_bug_counts"] = module_bug_counts

        # 模块级用例计数
        module_case_counts: dict[str, int] = {}
        for case in cases:
            mod = getattr(case, "category", "") or "未分类"
            module_case_counts[mod] = module_case_counts.get(mod, 0) + 1
        ctx["module_case_counts"] = module_case_counts

        # 覆盖率（从 CaseMind 获取，或使用默认值）
        ctx["coverage_rate"] = await self._fetch_coverage(session, project_id)

        # 变更风险（从 Git 获取，或使用默认值）
        ctx["has_recent_changes"] = False
        ctx["change_size"] = 0
        ctx["has_core_logic_change"] = False
        ctx["has_db_schema_change"] = False

        # 最近修复的 Bug 关联用例
        recently_fixed: set[str] = set()
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.RECENT_FIX_DAYS)
        for bug in bugs:
            bug_status = getattr(bug, "status", "")
            bug_created = getattr(bug, "created_at", "")
            if bug_status in ("RESOLVED", "CLOSED", "FIXED"):
                try:
                    created_dt = datetime.strptime(bug_created, "%Y-%m-%dT%H:%M:%SZ")
                    if created_dt >= cutoff:
                        related = json.loads(getattr(bug, "related_case_ids_json", "[]") or "[]")
                        recently_fixed.update(related)
                except (ValueError, TypeError):
                    pass
        ctx["recently_fixed_bug_case_ids"] = recently_fixed

        return ctx

    async def _fetch_coverage(self, session: Any, project_id: str) -> float:
        """从 CaseMind 获取项目覆盖率，不可用时返回默认值。"""
        try:
            # 尝试从 ATP 报告表获取覆盖率数据
            from backend.db.repository import Repository
            report_repo = Repository("reports", session)
            reports = await report_repo.list(project_id=project_id)

            if reports:
                # 取最近报告的覆盖率
                latest = reports[-1]
                coverage_json = getattr(latest, "coverage_json", "{}") or "{}"
                coverage = json.loads(coverage_json)
                rate = coverage.get("mapping_rate", 0)
                if rate:
                    return rate / 100.0

            # 需求测试点映射已随需求管理下线：改用「可执行用例占比」作为覆盖率代理，
            # 反映该项目的自动化真实覆盖能力（仅人工用例不计入）。
            case_repo = Repository("test_cases", session)
            cases = [c for c in await case_repo.list(project_id=project_id)
                     if (getattr(c, "case_type", "") or "").upper() in ("WEB", "API")]
            if cases:
                executable = sum(
                    1 for c in cases
                    if (getattr(c, "automation_status", "") or "") in ("READY", "VERIFIED", "FAILED")
                )
                return executable / len(cases)
        except Exception:
            pass

        return 0.75  # 默认 75% 覆盖率

    # ---- 仪表盘构建 ----

    def _build_dashboard(
        self,
        project_id: str,
        breakdowns: list[RiskBreakdown],
        now: str,
    ) -> RiskDashboard:
        """构建风险仪表盘数据。"""
        high = [b for b in breakdowns if b.risk_level == RISK_HIGH]
        medium = [b for b in breakdowns if b.risk_level == RISK_MEDIUM]
        low = [b for b in breakdowns if b.risk_level == RISK_LOW]

        avg_score = (
            sum(b.total_score for b in breakdowns) / len(breakdowns)
            if breakdowns else 0
        )

        # Top 风险模块
        module_scores: dict[str, list[int]] = {}
        for b in breakdowns:
            mod = b.module or "未分类"
            module_scores.setdefault(mod, []).append(b.total_score)

        top_modules = sorted(
            [
                {
                    "module": mod,
                    "avg_score": round(sum(scores) / len(scores), 1),
                    "case_count": len(scores),
                    "high_risk_count": sum(1 for s in scores if s >= RISK_THRESHOLD_HIGH),
                }
                for mod, scores in module_scores.items()
            ],
            key=lambda x: x["avg_score"],
            reverse=True,
        )[:10]

        # Top 风险用例
        top_cases = sorted(breakdowns, key=lambda b: b.total_score, reverse=True)[:10]
        top_case_dicts = [
            {
                "case_id": b.case_id,
                "case_title": b.case_title,
                "risk_score": b.total_score,
                "risk_level": b.risk_level,
                "module": b.module,
                "priority": b.priority,
            }
            for b in top_cases
        ]

        return RiskDashboard(
            project_id=project_id,
            total_cases=len(breakdowns),
            scored_cases=len(breakdowns),
            high_risk_count=len(high),
            medium_risk_count=len(medium),
            low_risk_count=len(low),
            average_score=avg_score,
            top_risk_modules=top_modules,
            top_risk_cases=top_case_dicts,
            generated_at=now,
        )


# ---- 模块级便捷函数 ----

async def score_project(project_id: str) -> RiskDashboard:
    """便捷函数：对项目进行全量风险评分。"""
    scorer = RiskScorer()
    return await scorer.score_project(project_id)


async def score_single_case(
    test_case: Any,
    project_context: dict[str, Any] | None = None,
) -> RiskBreakdown:
    """便捷函数：对单条用例进行风险评分。"""
    scorer = RiskScorer()
    return await scorer.score_case(test_case, project_context)


async def update_risk_scores_after_run(
    project_id: str,
    case_results: list[dict[str, Any]],
) -> int:
    """执行完成后更新用例的风险评分。

    Args:
        project_id: 项目 ID
        case_results: [{"case_id": "...", "status": "PASSED|FAILED"}, ...]

    Returns:
        更新的用例数
    """
    from backend.db.engine import async_session_factory
    from backend.db.repository import Repository

    async with async_session_factory() as session:
        case_repo = Repository("test_cases", session)

        updated = 0
        for cr in case_results:
            case_id = cr.get("case_id", "")
            status = cr.get("status", "")

            tc = await case_repo.get(case_id)
            if not tc:
                continue

            current_pass = getattr(tc, "consecutive_pass_count", 0) or 0
            current_fail = getattr(tc, "consecutive_fail_count", 0) or 0

            if status == "PASSED":
                new_pass = current_pass + 1
                new_fail = 0
                await case_repo.update(case_id, {
                    "consecutive_pass_count": new_pass,
                    "consecutive_fail_count": new_fail,
                    "last_passed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
            else:
                new_pass = 0
                new_fail = current_fail + 1
                await case_repo.update(case_id, {
                    "consecutive_pass_count": new_pass,
                    "consecutive_fail_count": new_fail,
                })

            updated += 1

        # 全量重算风险评分
        if updated > 0:
            scorer = RiskScorer()
            await scorer.score_project(project_id)

        return updated