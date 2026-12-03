"""智能根因分析引擎 — 多维度推理，从失败诊断到根因定位。

分析维度：
1. 测试结果维度：哪些用例失败、失败模式
2. 时间维度：首次失败时间、上次通过时间
3. 代码维度：最近 Git 变更（diff）、变更文件
4. 环境维度：是否所有环境都失败
5. 数据维度：是否与特定测试数据有关
6. 历史维度：历史上是否出现过类似失败

输出：
- 根因分类：code_bug / env_issue / data_issue / script_issue / flaky
- 嫌疑代码：最可能出问题的文件/函数
- 证据链：为什么判断是这个根因
- 修复建议：给开发的具体建议
- 影响范围：有多少用例受此根因影响
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class RootCauseReport:
    """根因分析报告。"""
    run_id: str = ""
    category: str = ""  # code_bug | env_issue | data_issue | script_issue | flaky
    confidence: float = 0.0
    suspect_files: list[str] = field(default_factory=list)
    suspect_functions: list[str] = field(default_factory=list)
    evidence_chain: list[str] = field(default_factory=list)
    fix_suggestion: str = ""
    affected_scope: dict[str, Any] = field(default_factory=dict)
    similar_failures: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "category": self.category,
            "confidence": self.confidence,
            "suspect_files": self.suspect_files,
            "suspect_functions": self.suspect_functions,
            "evidence_chain": self.evidence_chain,
            "fix_suggestion": self.fix_suggestion,
            "affected_scope": self.affected_scope,
            "similar_failures": self.similar_failures,
            "created_at": self.created_at,
        }


class RootCauseAnalyzer:
    """多维度根因分析引擎。

    使用方式：
        analyzer = RootCauseAnalyzer(git_client=git_client)
        report = await analyzer.analyze(run, failed_results, cases)
    """

    CATEGORIES = {
        "code_bug": {
            "label": "代码缺陷",
            "indicators": ["assertion", "error", "exception", "traceback", "stack", "code"],
        },
        "env_issue": {
            "label": "环境问题",
            "indicators": ["timeout", "network", "connection", "dns", "proxy", "certificate", "ssl"],
        },
        "data_issue": {
            "label": "数据问题",
            "indicators": ["data", "null", "undefined", "empty", "missing", "not found", "database"],
        },
        "script_issue": {
            "label": "脚本问题",
            "indicators": ["selector", "locator", "element", "wait", "click", "navigate", "page"],
        },
        "flaky": {
            "label": "偶发不稳定",
            "indicators": ["intermittent", "flaky", "sometimes", "occasionally", "retry", "unstable"],
        },
    }

    def __init__(self, git_client: Any | None = None):
        self.git = git_client

    async def analyze(
        self,
        run: Any,
        failed_results: list[Any],
        cases: list[Any],
        use_ai: bool = True,
    ) -> RootCauseReport:
        """对失败的执行运行根因分析。

        Args:
            run: TestRun ORM 对象
            failed_results: 失败的 TestResult 列表
            cases: 相关 TestCase 列表
            use_ai: 是否使用 AI 推理

        Returns:
            RootCauseReport
        """
        now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

        if not failed_results:
            return RootCauseReport(
                run_id=getattr(run, "id", ""),
                category="none",
                confidence=1.0,
                evidence_chain=["没有失败的用例"],
                fix_suggestion="无需修复",
                created_at=now,
            )

        # 1. 收集多维度信号
        signals = await self._collect_signals(run, failed_results, cases)

        # 2. Git 变更信息（可选）
        git_changes = None
        if self.git:
            try:
                git_changes = await self.git.get_recent_changes(
                    since=signals.get("last_pass_time", ""),
                )
                signals["git_changes"] = git_changes
            except Exception:
                signals["git_changes"] = None

        # 3. 查找历史相似失败
        similar = self._find_similar_failures(failed_results, signals)

        # 4. 基于规则的初步分类
        rule_based = self._rule_based_classify(signals, failed_results)

        # 5. AI 推理（如果可用）
        if use_ai:
            try:
                ai_report = await self._ai_analyze(signals, failed_results, git_changes, similar)
                if ai_report and ai_report.confidence > rule_based.confidence:
                    ai_report.similar_failures = similar
                    ai_report.created_at = now
                    return ai_report
            except Exception:
                pass

        rule_based.similar_failures = similar
        rule_based.created_at = now
        return rule_based

    async def _collect_signals(
        self,
        run: Any,
        failed_results: list[Any],
        cases: list[Any],
    ) -> dict[str, Any]:
        """收集多维度信号。"""
        run_id = getattr(run, "id", "")
        project_id = getattr(run, "project_id", "")

        # 测试结果维度
        error_patterns: list[str] = []
        error_messages: list[str] = []
        all_console_logs: list[str] = []

        for r in failed_results:
            diagnosis = json.loads(getattr(r, "ai_diagnosis_json", "{}") or "{}")
            logs = getattr(r, "console_logs", "") or ""
            all_console_logs.append(logs)

            cat = diagnosis.get("category", "")
            if cat:
                error_patterns.append(cat)
            root = diagnosis.get("root_cause", "")
            if root:
                error_messages.append(root)

        # 时间维度
        last_pass_time = self._find_last_pass_time(run_id, failed_results)

        # 环境维度
        env = json.loads(getattr(run, "env_json", "{}") or "{}")
        trigger = getattr(run, "triggered_by", "manual") or "manual"

        # 用例维度
        case_map = {getattr(c, "id", ""): c for c in cases}
        failed_case_types = []
        for r in failed_results:
            cid = getattr(r, "case_id", "")
            tc = case_map.get(cid)
            if tc:
                failed_case_types.append(getattr(tc, "case_type", "FUNCTIONAL"))

        return {
            "run_id": run_id,
            "project_id": project_id,
            "trigger": trigger,
            "env": env,
            "failed_count": len(failed_results),
            "error_patterns": error_patterns,
            "error_messages": error_messages,
            "console_logs": "\n".join(all_console_logs),
            "failed_case_types": failed_case_types,
            "last_pass_time": last_pass_time,
            "started_at": getattr(run, "started_at", ""),
            "finished_at": getattr(run, "finished_at", ""),
            "execution_mode": getattr(run, "execution_mode", "full"),
        }

    def _find_last_pass_time(
        self, run_id: str, failed_results: list[Any]
    ) -> str:
        """查找上次通过时间。"""
        # 从失败结果中找线索
        for r in failed_results:
            created = getattr(r, "created_at", "")
            if created:
                return created
        return ""

    def _find_similar_failures(
        self,
        failed_results: list[Any],
        signals: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """查找历史相似失败。"""
        similar = []
        error_patterns = signals.get("error_patterns", [])

        # 当前执行的失败聚集本身就是相似证据
        if len(failed_results) > 1:
            common_pattern = self._most_common(error_patterns)
            similar.append({
                "type": "same_run_cluster",
                "count": len(failed_results),
                "pattern": common_pattern,
                "description": f"本次执行中有 {len(failed_results)} 个用例失败，共同模式：{common_pattern}",
            })

        return similar

    def _rule_based_classify(
        self,
        signals: dict[str, Any],
        failed_results: list[Any],
    ) -> RootCauseReport:
        """基于规则的根因分类。"""
        error_messages = " ".join(signals.get("error_messages", [])).lower()
        console_logs = signals.get("console_logs", "").lower()
        combined = f"{error_messages} {console_logs}"

        # 计分分类
        scores: dict[str, int] = {}
        for category, info in self.CATEGORIES.items():
            score = 0
            for indicator in info["indicators"]:
                if indicator in combined:
                    score += 1
            scores[category] = score

        # 选最高分
        best_category = max(scores, key=scores.get)
        max_score = scores[best_category]

        # 如果最高分太低，标记为不确定
        if max_score == 0:
            best_category = "script_issue"
            confidence = 0.3
        else:
            total = sum(scores.values())
            confidence = min(0.9, max_score / max(total, 1) + 0.2)

        # 构建证据链
        evidence = []
        for indicator in self.CATEGORIES[best_category]["indicators"]:
            if indicator in combined:
                evidence.append(f"在错误信息/日志中发现关键词: {indicator}")

        # 受影响的用例
        affected_case_ids = [getattr(r, "case_id", "") for r in failed_results]

        return RootCauseReport(
            run_id=signals.get("run_id", ""),
            category=best_category,
            confidence=round(confidence, 2),
            suspect_files=[],
            suspect_functions=[],
            evidence_chain=evidence or ["基于错误模式推测"],
            fix_suggestion=self._generate_suggestion(best_category, signals),
            affected_scope={
                "failed_case_count": signals.get("failed_count", 0),
                "affected_case_ids": affected_case_ids[:10],
                "failed_case_types": signals.get("failed_case_types", []),
            },
        )

    async def _ai_analyze(
        self,
        signals: dict[str, Any],
        failed_results: list[Any],
        git_changes: Any | None,
        similar: list[dict[str, Any]],
    ) -> RootCauseReport | None:
        """使用 AI 进行深度根因分析。"""
        try:
            # model/base_url 不传：由 chat_completion 从 ATP settings 表补齐（用户配置优先）
            from backend.core.llm import chat_completion

            # 构建失败摘要
            error_summary = []
            for r in failed_results[:5]:
                diagnosis = json.loads(getattr(r, "ai_diagnosis_json", "{}") or "{}")
                error_summary.append({
                    "case_id": getattr(r, "case_id", ""),
                    "status": getattr(r, "status", ""),
                    "error": diagnosis.get("root_cause", "")[:200],
                    "logs": (getattr(r, "console_logs", "") or "")[:300],
                })

            git_info = ""
            if git_changes:
                git_info = f"\n## 最近代码变更\n{json.dumps(git_changes[:5] if isinstance(git_changes, list) else [], ensure_ascii=False, indent=2)}"

            similar_info = ""
            if similar:
                similar_info = f"\n## 历史相似失败\n{json.dumps(similar, ensure_ascii=False, indent=2)}"

            prompt = f"""你是一个资深测试架构师和调试专家。请对以下测试失败进行根因分析。

## 执行信息
- 触发方式：{signals.get('trigger', 'manual')}
- 执行模式：{signals.get('execution_mode', 'full')}
- 失败用例数：{signals.get('failed_count', 0)}
- 失败用例类型：{signals.get('failed_case_types', [])}

## 失败用例详情
{json.dumps(error_summary, ensure_ascii=False, indent=2)}
{git_info}{similar_info}

## 任务
请分析以上失败的根本原因，返回 JSON：
{{
    "category": "code_bug|env_issue|data_issue|script_issue|flaky",
    "confidence": 0.0-1.0,
    "evidence_chain": ["证据1", "证据2"],
    "suspect_files": ["嫌疑文件路径"],
    "suspect_functions": ["嫌疑函数名"],
    "fix_suggestion": "具体的修复建议",
    "affected_scope": {{"description": "影响范围描述"}}
}}

只返回 JSON，不要其他文本。"""

            resp = await chat_completion(
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
            data = json.loads(resp)

            return RootCauseReport(
                run_id=signals.get("run_id", ""),
                category=data.get("category", "script_issue"),
                confidence=round(float(data.get("confidence", 0.5)), 2),
                suspect_files=data.get("suspect_files", []),
                suspect_functions=data.get("suspect_functions", []),
                evidence_chain=data.get("evidence_chain", []),
                fix_suggestion=data.get("fix_suggestion", ""),
                affected_scope={
                    "description": data.get("affected_scope", {}).get("description", ""),
                    "failed_case_count": signals.get("failed_count", 0),
                },
            )
        except Exception:
            return None

    def _generate_suggestion(self, category: str, signals: dict[str, Any]) -> str:
        """生成修复建议。"""
        suggestions = {
            "code_bug": "建议开发检查最近代码变更，重点排查错误信息中提到的文件/函数。使用 git bisect 定位引入缺陷的 commit。",
            "env_issue": "建议检查测试环境配置：网络连通性、服务可用性、环境变量、证书有效期。确认 CI/CD 环境与本地环境一致。",
            "data_issue": "建议检查测试数据：数据库连接、测试数据是否存在、数据格式是否正确。确认测试数据未被其他用例修改。",
            "script_issue": "建议检查测试脚本：选择器是否过期、页面结构是否变更、等待时间是否充足。可使用自愈引擎修复选择器。",
            "flaky": "建议增加重试机制和等待时间，检查是否存在竞态条件。可使用同步点（waitForSelector/waitForResponse）替代固定延迟。",
        }
        return suggestions.get(category, "请人工分析失败原因。")

    def _most_common(self, items: list[str]) -> str:
        """返回列表中最常见的元素。"""
        if not items:
            return "unknown"
        counts: dict[str, int] = {}
        for item in items:
            counts[item] = counts.get(item, 0) + 1
        return max(counts, key=counts.get)


# ---- 数据库操作辅助函数 ----

async def save_root_cause_report(
    run_id: str,
    report: RootCauseReport,
) -> str | None:
    """将根因分析结果写入 run 的 summary_json 扩展字段。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            repo = Repository("test_runs", session)
            run = await repo.get(run_id)
            if not run:
                return None

            summary = json.loads(getattr(run, "summary_json", "{}") or "{}")
            summary["root_cause"] = report.to_dict()
            await repo.update(run_id, {
                "summary_json": json.dumps(summary, ensure_ascii=False),
            })
            return run_id
    except Exception:
        return None


async def get_root_cause_report(run_id: str) -> dict[str, Any] | None:
    """获取根因分析结果。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            repo = Repository("test_runs", session)
            run = await repo.get(run_id)
            if not run:
                return None

            summary = json.loads(getattr(run, "summary_json", "{}") or "{}")
            return summary.get("root_cause")
    except Exception:
        return None


async def submit_root_cause_feedback(
    run_id: str,
    accuracy: int,
    comment: str = "",
) -> bool:
    """提交根因分析准确性反馈。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            repo = Repository("test_runs", session)
            run = await repo.get(run_id)
            if not run:
                return False

            summary = json.loads(getattr(run, "summary_json", "{}") or "{}")
            rc = summary.get("root_cause", {})
            rc["feedback"] = {
                "accuracy": accuracy,
                "comment": comment[:500],
                "submitted_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            summary["root_cause"] = rc
            await repo.update(run_id, {
                "summary_json": json.dumps(summary, ensure_ascii=False),
            })
            return True
    except Exception:
        return False