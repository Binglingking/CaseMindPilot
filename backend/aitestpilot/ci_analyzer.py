"""CI 变更影响分析引擎 — 分析代码变更，映射到受影响的测试用例。

核心流程：
    代码变更（Git diff / 文件列表）
        ↓
    文件路径 → 模块映射（基于路径模式匹配）
        ↓
    模块 → 用例映射（基于 test_cases.category）
        ↓
    风险评分排序（高风险优先）
        ↓
    输出：受影响用例列表 + 推荐执行策略

使用方式：
    analyzer = CIAnalyzer()
    impact = await analyzer.analyze(project_id, changed_files)
    # 或从 git diff 直接分析
    impact = await analyzer.analyze_from_git(project_id, repo_path)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


# ---- 文件路径 → 模块名映射规则 ----

# 规则按优先级排序，第一个匹配的生效
PATH_TO_MODULE_RULES: list[tuple[re.Pattern, str]] = [
    # 精确目录匹配
    (re.compile(r"src/payment|payment/|checkout/", re.I), "支付"),
    (re.compile(r"src/auth|auth/|login/|signin/|sso/", re.I), "登录/认证"),
    (re.compile(r"src/order|order/|orders/", re.I), "订单"),
    (re.compile(r"src/cart|cart/|shopping/", re.I), "购物车"),
    (re.compile(r"src/user|user/|profile/|account/", re.I), "用户中心"),
    (re.compile(r"src/product|product/|goods/|item/", re.I), "商品"),
    (re.compile(r"src/search|search/|filter/", re.I), "搜索/筛选"),
    (re.compile(r"src/coupon|coupon/|discount/|promo/", re.I), "优惠券"),
    (re.compile(r"src/notification|notification/|notice/|push/", re.I), "通知"),
    (re.compile(r"src/admin|admin/|dashboard/|manage/", re.I), "后台管理"),
    (re.compile(r"src/report|report/|analytics/|stats/", re.I), "报表/统计"),
    (re.compile(r"src/setting|setting/|config/", re.I), "设置/配置"),
    (re.compile(r"src/api/|api/|backend/", re.I), "接口/API"),
    (re.compile(r"src/db/|db/|migration/|schema/", re.I), "数据库"),
    (re.compile(r"src/.*\.css|src/.*\.scss|src/.*\.less|style/|theme/", re.I), "样式/UI"),
    (re.compile(r"src/component|component/|ui/|widget/", re.I), "组件"),
    (re.compile(r"src/util|util/|helper/|common/|lib/", re.I), "公共库"),
    # 前端路由变更
    (re.compile(r"router/|route/|navigation/", re.I), "路由/导航"),
    # 测试文件自身变更
    (re.compile(r"test/|spec/|__tests__/", re.I), "测试"),
    # 配置文件变更
    (re.compile(r"\.json$|\.yaml$|\.yml$|\.toml$|\.env|Dockerfile|Makefile", re.I), "配置/部署"),
]


@dataclass
class ChangeImpact:
    """变更影响分析结果。"""
    project_id: str = ""
    changed_files: list[str] = field(default_factory=list)
    affected_modules: list[str] = field(default_factory=list)
    affected_case_ids: list[str] = field(default_factory=list)
    affected_case_count: int = 0
    total_case_count: int = 0

    # 推荐执行策略
    recommended_mode: str = "smoke"  # smoke | full | risk-based
    recommended_case_ids: list[str] = field(default_factory=list)

    # 变更摘要
    change_summary: str = ""
    risk_assessment: str = ""

    # 按风险分组的用例
    high_risk_cases: list[dict[str, Any]] = field(default_factory=list)
    medium_risk_cases: list[dict[str, Any]] = field(default_factory=list)
    low_risk_cases: list[dict[str, Any]] = field(default_factory=list)

    # 元信息
    analyzed_at: str = ""
    git_commit_sha: str = ""
    git_branch: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "changed_files": self.changed_files[:20],
            "changed_file_count": len(self.changed_files),
            "affected_modules": self.affected_modules,
            "affected_module_count": len(self.affected_modules),
            "affected_case_count": self.affected_case_count,
            "total_case_count": self.total_case_count,
            "affected_ratio": (
                round(self.affected_case_count / self.total_case_count * 100, 1)
                if self.total_case_count > 0 else 0
            ),
            "recommended_mode": self.recommended_mode,
            "recommended_case_ids": self.recommended_case_ids,
            "recommended_case_count": len(self.recommended_case_ids),
            "change_summary": self.change_summary,
            "risk_assessment": self.risk_assessment,
            "risk_breakdown": {
                "high": len(self.high_risk_cases),
                "medium": len(self.medium_risk_cases),
                "low": len(self.low_risk_cases),
            },
            "high_risk_cases": self.high_risk_cases[:5],
            "git_commit_sha": self.git_commit_sha,
            "git_branch": self.git_branch,
            "analyzed_at": self.analyzed_at,
        }


class CIAnalyzer:
    """CI 变更影响分析引擎。

    使用方式：
        analyzer = CIAnalyzer()
        impact = await analyzer.analyze(project_id, changed_files)
    """

    # 变更量阈值
    LARGE_CHANGE_THRESHOLD = 50   # 超过 50 个文件变更 → 全量执行
    MEDIUM_CHANGE_THRESHOLD = 10  # 10-50 个文件 → 增量执行

    def __init__(self):
        self._module_case_cache: dict[str, dict[str, list[str]]] = {}

    async def analyze(
        self,
        project_id: str,
        changed_files: list[str],
        git_commit_sha: str = "",
        git_branch: str = "",
    ) -> ChangeImpact:
        """分析代码变更对测试用例的影响。

        Args:
            project_id: 项目 ID
            changed_files: 变更的文件路径列表
            git_commit_sha: Git commit SHA（可选）
            git_branch: Git 分支名（可选）

        Returns:
            ChangeImpact 影响分析结果
        """
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        if not changed_files:
            return ChangeImpact(
                project_id=project_id,
                change_summary="无代码变更文件，建议至少执行 Smoke 验证",
                risk_assessment="低风险",
                analyzed_at=now,
                git_commit_sha=git_commit_sha,
                git_branch=git_branch,
            )

        # 1. 文件路径 → 模块映射
        affected_modules = self._map_files_to_modules(changed_files)

        # 2. 模块 → 用例映射
        affected_cases = await self._map_modules_to_cases(project_id, affected_modules)

        # 3. 获取全量用例统计
        all_cases = await self._get_all_cases(project_id)

        # 4. 按风险分组
        high_risk, medium_risk, low_risk = self._group_by_risk(affected_cases)

        # 5. 确定推荐执行策略
        recommended_mode, recommended_ids = self._determine_strategy(
            changed_files=changed_files,
            affected_cases=affected_cases,
            all_cases=all_cases,
            high_risk=high_risk,
            medium_risk=medium_risk,
            low_risk=low_risk,
        )

        # 6. 生成摘要
        change_summary = self._generate_summary(
            changed_files=changed_files,
            affected_modules=affected_modules,
            affected_cases=affected_cases,
            all_cases=all_cases,
        )

        risk_assessment = self._assess_risk(
            changed_files=changed_files,
            high_risk=high_risk,
            medium_risk=medium_risk,
        )

        return ChangeImpact(
            project_id=project_id,
            changed_files=changed_files,
            affected_modules=list(affected_modules),
            affected_case_ids=[c.get("case_id", "") for c in affected_cases],
            affected_case_count=len(affected_cases),
            total_case_count=len(all_cases),
            recommended_mode=recommended_mode,
            recommended_case_ids=recommended_ids,
            change_summary=change_summary,
            risk_assessment=risk_assessment,
            high_risk_cases=high_risk[:10],
            medium_risk_cases=medium_risk[:10],
            low_risk_cases=low_risk[:10],
            analyzed_at=now,
            git_commit_sha=git_commit_sha,
            git_branch=git_branch,
        )

    async def analyze_from_git(
        self,
        project_id: str,
        repo_path: str = "",
        since: str = "",
    ) -> ChangeImpact:
        """从 Git 仓库直接分析变更影响。

        Args:
            project_id: 项目 ID
            repo_path: Git 仓库路径
            since: 起始时间或 commit

        Returns:
            ChangeImpact
        """
        changed_files: list[str] = []
        commit_sha = ""
        branch = ""

        try:
            from backend.aitestpilot.git_client import GitClient

            git = GitClient(repo_path)
            if await git.is_available():
                changed_files = await git.get_changed_files(since=since)
                # 获取当前分支
                branch_result = await git._run("rev-parse", "--abbrev-ref", "HEAD")
                branch = branch_result or ""
                # 获取最新 commit
                sha_result = await git._run("rev-parse", "HEAD")
                commit_sha = sha_result[:8] if sha_result else ""
        except Exception:
            pass

        return await self.analyze(
            project_id=project_id,
            changed_files=changed_files,
            git_commit_sha=commit_sha,
            git_branch=branch,
        )

    # ---- 文件 → 模块映射 ----

    def _map_files_to_modules(self, files: list[str]) -> set[str]:
        """将变更文件路径映射到受影响的模块名。"""
        modules: set[str] = set()
        for f in files:
            module = self._classify_file(f)
            if module:
                modules.add(module)
        return modules

    def _classify_file(self, file_path: str) -> str:
        """将单个文件路径分类到模块名。"""
        for pattern, module in PATH_TO_MODULE_RULES:
            if pattern.search(file_path):
                return module
        # 默认：根据顶级目录推断
        parts = file_path.replace("\\", "/").split("/")
        if len(parts) > 1:
            return parts[0]
        return "其他"

    # ---- 模块 → 用例映射 ----

    async def _map_modules_to_cases(
        self, project_id: str, modules: set[str]
    ) -> list[dict[str, Any]]:
        """查找受影响的测试用例。"""
        if not modules:
            return []

        try:
            from backend.db.engine import async_session_factory
            from backend.db.repository import Repository

            async with async_session_factory() as session:
                case_repo = Repository("test_cases", session)
                all_cases = await case_repo.list(project_id=project_id)

                affected = []
                for case in all_cases:
                    category = getattr(case, "category", "") or ""
                    tags = json.loads(getattr(case, "tags_json", "[]") or "[]")

                    # 匹配分类或标签
                    for mod in modules:
                        if mod in category or mod in tags or self._fuzzy_match(mod, category):
                            affected.append({
                                "case_id": getattr(case, "id", ""),
                                "case_title": getattr(case, "title", ""),
                                "module": category,
                                "priority": getattr(case, "priority", "P1") or "P1",
                                "risk_score": getattr(case, "risk_score", 0) or 0,
                                "case_type": getattr(case, "case_type", "FUNCTIONAL") or "FUNCTIONAL",
                            })
                            break

                return affected
        except Exception:
            return []

    async def _get_all_cases(self, project_id: str) -> list[dict[str, Any]]:
        """获取项目所有用例（用于统计）。"""
        try:
            from backend.db.engine import async_session_factory
            from backend.db.repository import Repository

            async with async_session_factory() as session:
                case_repo = Repository("test_cases", session)
                cases = await case_repo.list(project_id=project_id)
                return [
                    {
                        "case_id": getattr(c, "id", ""),
                        "risk_score": getattr(c, "risk_score", 0) or 0,
                    }
                    for c in cases
                ]
        except Exception:
            return []

    @staticmethod
    def _fuzzy_match(module: str, category: str) -> bool:
        """模糊匹配模块名和用例分类。"""
        if not module or not category:
            return False
        # 任一方向包含
        return module.lower() in category.lower() or category.lower() in module.lower()

    # ---- 风险分组 ----

    @staticmethod
    def _group_by_risk(
        cases: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """按风险评分分组。"""
        high = [c for c in cases if c.get("risk_score", 0) >= 80]
        medium = [c for c in cases if 50 <= c.get("risk_score", 0) < 80]
        low = [c for c in cases if c.get("risk_score", 0) < 50]
        return high, medium, low

    # ---- 策略决策 ----

    def _determine_strategy(
        self,
        changed_files: list[str],
        affected_cases: list[dict[str, Any]],
        all_cases: list[dict[str, Any]],
        high_risk: list[dict[str, Any]],
        medium_risk: list[dict[str, Any]],
        low_risk: list[dict[str, Any]],
    ) -> tuple[str, list[str]]:
        """确定推荐执行策略和用例列表。

        Returns:
            (recommended_mode, recommended_case_ids)
        """
        file_count = len(changed_files)

        # 规则 1：大量变更 → 全量 Full 模式
        if file_count >= self.LARGE_CHANGE_THRESHOLD:
            all_ids = [c.get("case_id", "") for c in all_cases]
            return "full", all_ids

        # 规则 2：涉及数据库 schema → 全量 Full 模式
        if self._has_db_changes(changed_files):
            all_ids = [c.get("case_id", "") for c in all_cases]
            return "full", all_ids

        # 规则 3：中等变更 → 高风险 + 中风险 Full，低风险 Smoke
        if file_count >= self.MEDIUM_CHANGE_THRESHOLD:
            ids = [c.get("case_id", "") for c in high_risk + medium_risk]
            # 加上低风险用例（Smoke 模式）
            ids.extend(c.get("case_id", "") for c in low_risk)
            return "risk-based", ids if ids else [c.get("case_id", "") for c in affected_cases]

        # 规则 4：少量变更 → 受影响用例（高+中风险 Full，低风险 Smoke）
        if affected_cases:
            # 高风险必须执行
            must_ids = [c.get("case_id", "") for c in high_risk]
            # 中风险也执行
            should_ids = [c.get("case_id", "") for c in medium_risk]
            # 低风险可选
            optional_ids = [c.get("case_id", "") for c in low_risk[:5]]
            return "smoke", must_ids + should_ids + optional_ids

        # 规则 5：无匹配用例 → 至少执行 Smoke 验证
        all_ids = [c.get("case_id", "") for c in all_cases]
        return "smoke", all_ids[:20]  # 最多 20 条 Smoke

    @staticmethod
    def _has_db_changes(files: list[str]) -> bool:
        """检查是否涉及数据库变更。"""
        db_patterns = [
            r"migration/", r"schema/", r"\.sql$", r"alembic/",
            r"models?\.py$", r"db/", r"database/",
        ]
        for f in files:
            for pattern in db_patterns:
                if re.search(pattern, f, re.I):
                    return True
        return False

    # ---- 摘要生成 ----

    def _generate_summary(
        self,
        changed_files: list[str],
        affected_modules: set[str],
        affected_cases: list[dict[str, Any]],
        all_cases: list[dict[str, Any]],
    ) -> str:
        """生成变更摘要。"""
        parts = [f"本次变更涉及 {len(changed_files)} 个文件"]

        if affected_modules:
            parts.append(f"影响 {len(affected_modules)} 个模块：{', '.join(sorted(affected_modules)[:5])}")

        if affected_cases:
            ratio = round(len(affected_cases) / max(len(all_cases), 1) * 100, 1)
            parts.append(f"关联 {len(affected_cases)} 条用例（占全量 {ratio}%）")
        else:
            parts.append("未找到直接关联的测试用例，建议执行 Smoke 验证")

        return "；".join(parts)

    def _assess_risk(
        self,
        changed_files: list[str],
        high_risk: list[dict[str, Any]],
        medium_risk: list[dict[str, Any]],
    ) -> str:
        """评估变更风险等级。"""
        if self._has_db_changes(changed_files):
            return "高风险：涉及数据库 schema 变更，建议全量回归"
        if len(changed_files) >= self.LARGE_CHANGE_THRESHOLD:
            return "高风险：大规模代码变更，建议全量回归"
        if len(high_risk) > 0:
            return f"中高风险：{len(high_risk)} 条高风险用例受影响"
        if len(changed_files) >= self.MEDIUM_CHANGE_THRESHOLD:
            return "中风险：中等规模变更，建议执行受影响用例"
        return "低风险：少量变更，建议执行 Smoke 验证"


# ---- 模块级便捷函数 ----

async def analyze_ci_impact(
    project_id: str,
    changed_files: list[str],
    git_commit_sha: str = "",
    git_branch: str = "",
) -> ChangeImpact:
    """便捷函数：分析 CI 变更影响。"""
    analyzer = CIAnalyzer()
    return await analyzer.analyze(
        project_id=project_id,
        changed_files=changed_files,
        git_commit_sha=git_commit_sha,
        git_branch=git_branch,
    )


async def analyze_ci_impact_from_git(
    project_id: str,
    repo_path: str = "",
    since: str = "",
) -> ChangeImpact:
    """便捷函数：从 Git 仓库分析变更影响。"""
    analyzer = CIAnalyzer()
    return await analyzer.analyze_from_git(
        project_id=project_id,
        repo_path=repo_path,
        since=since,
    )