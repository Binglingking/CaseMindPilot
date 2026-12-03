"""Bug 智能聚类引擎 — 多维聚类，将分散 Bug 按根因自动归类。

聚类维度（优先级从高到低）：
1. 错误信息相似度 — 相同错误文本 → 同一类
2. 页面/模块相似度 — 同一页面/模块 → 合并
3. 步骤模式相似度 — 相似操作步骤 → 合并
4. 时间邻近度 — 同一时间段出现 → 合并
5. AI 语义聚类 — LLM 分析描述判断同根因

聚类结果写入 bug_clusters 表，同时更新 bugs 表的 cluster_id。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class ClusterCandidate:
    """聚类候选组。"""
    bugs: list[Any] = field(default_factory=list)
    cluster_key: str = ""
    error_signature: str = ""
    module: str = ""
    severity: str = "MINOR"


class BugClusterEngine:
    """多维 Bug 聚类引擎。

    使用方式：
        engine = BugClusterEngine()
        clusters = await engine.cluster(project_id, bugs)
        # 结果自动写入 bug_clusters 表
    """

    def __init__(self):
        pass

    async def cluster(
        self,
        project_id: str,
        bugs: list[Any],
        use_ai: bool = True,
    ) -> list[dict[str, Any]]:
        """对 Bug 列表执行多维聚类。

        Args:
            project_id: 项目 ID
            bugs: Bug ORM 对象列表
            use_ai: 是否使用 AI 语义验证

        Returns:
            聚类结果列表
        """
        if len(bugs) < 2:
            return []

        # Step 1: 错误信息聚类（快速，基于文本相似度）
        raw_clusters = self._cluster_by_error_text(bugs)

        # Step 2: 模块聚类（同一模块的 Bug 合并）
        raw_clusters = self._merge_by_module(raw_clusters)

        # Step 3: 时间邻近度聚类
        raw_clusters = self._merge_by_time_proximity(raw_clusters)

        # Step 4: AI 语义聚类（对不确定的聚类用 LLM 确认）
        if use_ai:
            raw_clusters = await self._llm_verify_clusters(raw_clusters)

        # Step 5: 生成聚类摘要
        clusters = []
        for i, raw in enumerate(raw_clusters):
            if len(raw["bugs"]) < 2:
                continue  # 跳过单 Bug 聚类（不需要聚类）

            summary = await self._summarize_cluster(raw["bugs"])
            cluster_key = raw.get("cluster_key", f"cluster_{i}")
            severity = self._max_severity(raw["bugs"])

            clusters.append({
                "cluster_key": cluster_key,
                "bug_ids": [getattr(b, "id", "") for b in raw["bugs"]],
                "representative_bug_id": getattr(raw["bugs"][0], "id", ""),
                "root_cause_summary": summary,
                "severity": severity,
                "bug_count": len(raw["bugs"]),
                "error_signature": raw.get("error_signature", ""),
                "module": raw.get("module", ""),
            })

        return clusters

    def _cluster_by_error_text(self, bugs: list[Any]) -> list[dict[str, Any]]:
        """Step 1: 基于错误信息文本相似度聚类。"""
        clusters: list[dict[str, Any]] = []
        assigned: set[str] = set()

        for bug in bugs:
            bug_id = getattr(bug, "id", "")
            if bug_id in assigned:
                continue

            # 提取错误签名
            title = getattr(bug, "title", "") or ""
            desc = getattr(bug, "description", "") or ""
            error_sig = self._extract_error_signature(title, desc)
            module = self._extract_module(title, desc)

            # 查找匹配的聚类
            matched = False
            for cluster in clusters:
                if self._text_similarity(error_sig, cluster["error_signature"]) > 0.7:
                    cluster["bugs"].append(bug)
                    cluster["bug_count"] += 1
                    assigned.add(bug_id)
                    matched = True
                    break

            if not matched:
                clusters.append({
                    "bugs": [bug],
                    "bug_count": 1,
                    "cluster_key": self._make_cluster_key(error_sig),
                    "error_signature": error_sig,
                    "module": module,
                })
                assigned.add(bug_id)

        return clusters

    def _merge_by_module(self, clusters: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Step 2: 同一模块的聚类合并。"""
        merged: list[dict[str, Any]] = []
        used: set[int] = set()

        for i, cluster_i in enumerate(clusters):
            if i in used:
                continue
            module_i = cluster_i.get("module", "")

            for j, cluster_j in enumerate(clusters):
                if j <= i or j in used:
                    continue
                module_j = cluster_j.get("module", "")

                if module_i and module_j and module_i == module_j:
                    # 合并
                    cluster_i["bugs"].extend(cluster_j["bugs"])
                    cluster_i["bug_count"] += cluster_j["bug_count"]
                    used.add(j)

            merged.append(cluster_i)
            used.add(i)

        return merged

    def _merge_by_time_proximity(self, clusters: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Step 3: 时间邻近的聚类合并（同一小时内的 Bug）。"""
        merged: list[dict[str, Any]] = []
        used: set[int] = set()

        for i, cluster_i in enumerate(clusters):
            if i in used:
                continue
            time_i = self._get_cluster_time(cluster_i)

            for j, cluster_j in enumerate(clusters):
                if j <= i or j in used:
                    continue
                time_j = self._get_cluster_time(cluster_j)

                if time_i and time_j:
                    diff_hours = abs((time_i - time_j).total_seconds()) / 3600
                    if diff_hours <= 1.0:
                        cluster_i["bugs"].extend(cluster_j["bugs"])
                        cluster_i["bug_count"] += cluster_j["bug_count"]
                        used.add(j)

            merged.append(cluster_i)
            used.add(i)

        return merged

    async def _llm_verify_clusters(self, clusters: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Step 4: AI 语义验证 — 对不确定的聚类用 LLM 确认。"""
        # 仅对 bug_count > 1 的聚类进行 AI 验证
        verified: list[dict[str, Any]] = []

        for cluster in clusters:
            if len(cluster["bugs"]) <= 1:
                verified.append(cluster)
                continue

            # 对大型聚类，使用 LLM 验证是否应该拆分
            if len(cluster["bugs"]) >= 5:
                refined = await self._ai_refine_cluster(cluster["bugs"])
                if refined:
                    verified.extend(refined)
                    continue

            verified.append(cluster)

        return verified

    async def _ai_refine_cluster(self, bugs: list[Any]) -> list[dict[str, Any]] | None:
        """使用 LLM 分析一个聚类是否应该拆分。"""
        try:
            # model/base_url 不传：由 chat_completion 从 ATP settings 表补齐（用户配置优先）
            from backend.core.llm import chat_completion

            bug_descriptions = []
            for b in bugs[:10]:  # 最多分析 10 个
                bug_descriptions.append({
                    "title": getattr(b, "title", "")[:100],
                    "description": getattr(b, "description", "")[:200],
                    "severity": getattr(b, "severity", "MINOR"),
                })

            prompt = f"""你是一个 Bug 分析专家。请分析以下 Bug 是否属于同一根因。

Bug 列表：
{json.dumps(bug_descriptions, ensure_ascii=False, indent=2)}

任务：
1. 判断这些 Bug 是否属于同一根因
2. 如果不属于同一根因，按根因分组

返回 JSON：
{{"same_root_cause": true/false, "groups": [{{"bug_indices": [0,1,2], "root_cause": "根因描述"}}]}}

如果所有 Bug 都属同一根因，groups 中只包含一个组包含所有索引。
只返回 JSON，不要其他文本。"""

            resp = await chat_completion(
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
            data = json.loads(resp)

            if data.get("same_root_cause", True):
                return None  # 不需要拆分

            # 按 AI 分组拆分
            groups = data.get("groups", [])
            if len(groups) <= 1:
                return None

            result = []
            for g in groups:
                indices = g.get("bug_indices", [])
                group_bugs = [bugs[i] for i in indices if i < len(bugs)]
                if group_bugs:
                    result.append({
                        "bugs": group_bugs,
                        "bug_count": len(group_bugs),
                        "cluster_key": self._make_cluster_key(g.get("root_cause", "")),
                        "error_signature": g.get("root_cause", "")[:200],
                        "module": self._extract_module(
                            getattr(group_bugs[0], "title", ""),
                            getattr(group_bugs[0], "description", ""),
                        ),
                    })
            return result if result else None

        except Exception:
            return None

    async def _summarize_cluster(self, bugs: list[Any]) -> str:
        """Step 5: 生成聚类根因摘要。"""
        try:
            # model/base_url 不传：由 chat_completion 从 ATP settings 表补齐（用户配置优先）
            from backend.core.llm import chat_completion

            titles = [getattr(b, "title", "")[:100] for b in bugs[:5]]
            descriptions = [getattr(b, "description", "")[:200] for b in bugs[:5]]

            prompt = f"""你是一个测试分析专家。请为以下 Bug 聚类生成根因摘要。

Bug 标题列表：
{json.dumps(titles, ensure_ascii=False)}

Bug 描述列表：
{json.dumps(descriptions, ensure_ascii=False)}

请用一句话（不超过 50 字）总结这些 Bug 的共同根因。
只返回摘要文本，不要其他内容。"""

            resp = await chat_completion(
                messages=[{"role": "user", "content": prompt}],
            )
            return resp.strip()[:200]

        except Exception:
            # 回退：使用第一个 Bug 的标题作为摘要
            if bugs:
                title = getattr(bugs[0], "title", "")
                return f"聚类：{title[:80]}"
            return "未知聚类"

    # ---- 辅助方法 ----

    def _extract_error_signature(self, title: str, description: str) -> str:
        """提取错误签名 — 归一化后的错误信息核心。"""
        combined = f"{title} {description}".lower()

        # 移除时间戳、ID、URL 等动态内容
        combined = re.sub(r'\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}', '', combined)
        combined = re.sub(r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}', '', combined)
        combined = re.sub(r'https?://\S+', '', combined)
        combined = re.sub(r'\d+', 'N', combined)  # 数字归一化
        combined = re.sub(r'\s+', ' ', combined).strip()

        # 提取核心错误关键词
        keywords = [
            "timeout", "超时", "not found", "找不到", "未找到",
            "error", "错误", "exception", "异常", "fail", "失败",
            "assert", "断言", "select", "选择", "click", "点击",
            "element", "元素", "locator", "定位", "selector",
            "login", "登录", "auth", "认证", "permission", "权限",
            "network", "网络", "server", "服务器", "database", "数据库",
        ]
        found = [kw for kw in keywords if kw in combined]
        if found:
            return "|".join(found[:3])

        return combined[:100]

    def _extract_module(self, title: str, description: str) -> str:
        """从 Bug 标题/描述中提取模块名。"""
        combined = f"{title} {description}"

        # 常见模块关键词
        module_patterns = [
            r'(?:模块|页面|功能)[：:\s]*([^\s，,]{2,20})',
            r'([^\s，,]{2,10})(?:模块|页面|功能)',
            r'(?:登录|注册|支付|订单|购物车|用户|商品|搜索|设置|管理|首页)',
        ]
        for pattern in module_patterns:
            match = re.search(pattern, combined)
            if match:
                return match.group(0).strip()

        return ""

    def _text_similarity(self, text1: str, text2: str) -> float:
        """计算两个文本的相似度（Jaccard 词级）。"""
        if not text1 or not text2:
            return 0.0

        # 分词
        def tokenize(text: str) -> set[str]:
            # 中文按字符，英文按单词
            tokens: set[str] = set()
            # 英文单词
            tokens.update(re.findall(r'[a-z]+', text.lower()))
            # 中文单字
            tokens.update(re.findall(r'[一-鿿]', text))
            return tokens

        t1 = tokenize(text1)
        t2 = tokenize(text2)

        if not t1 or not t2:
            return 0.0

        intersection = len(t1 & t2)
        union = len(t1 | t2)
        return intersection / union if union > 0 else 0.0

    def _make_cluster_key(self, error_sig: str) -> str:
        """从错误签名生成聚类 key。"""
        # 取前 30 个字符，移除特殊字符
        clean = re.sub(r'[^a-z0-9一-鿿]', '', error_sig.lower())
        return clean[:30] or "unknown"

    def _max_severity(self, bugs: list[Any]) -> str:
        """获取聚类中最高严重度。"""
        severity_order = {"BLOCKER": 5, "CRITICAL": 4, "MAJOR": 3, "MINOR": 2, "TRIVIAL": 1}
        max_sev = "MINOR"
        max_val = 0
        for bug in bugs:
            sev = getattr(bug, "severity", "MINOR") or "MINOR"
            val = severity_order.get(sev, 0)
            if val > max_val:
                max_val = val
                max_sev = sev
        return max_sev

    def _get_cluster_time(self, cluster: dict[str, Any]) -> datetime | None:
        """获取聚类中 Bug 的最早创建时间。"""
        times = []
        for bug in cluster.get("bugs", []):
            created = getattr(bug, "created_at", "")
            if created:
                try:
                    times.append(datetime.strptime(created[:19], "%Y-%m-%dT%H:%M:%S"))
                except ValueError:
                    pass
        return min(times) if times else None


# ---- 数据库操作辅助函数 ----

async def save_clusters_to_db(
    project_id: str,
    clusters: list[dict[str, Any]],
) -> list[str]:
    """将聚类结果写入 bug_clusters 表并更新 bugs 的 cluster_id。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository
        from uuid import uuid4

        saved_ids: list[str] = []

        async with async_session_factory() as session:
            cluster_repo = Repository("bug_clusters", session)
            bug_repo = Repository("bugs", session)

            for cluster_data in clusters:
                cluster_id = str(uuid4())
                now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

                # 创建聚类记录
                await cluster_repo.create({
                    "id": cluster_id,
                    "project_id": project_id,
                    "cluster_key": cluster_data.get("cluster_key", ""),
                    "bug_ids_json": json.dumps(cluster_data.get("bug_ids", [])),
                    "representative_bug_id": cluster_data.get("representative_bug_id", ""),
                    "root_cause_summary": cluster_data.get("root_cause_summary", ""),
                    "severity": cluster_data.get("severity", "MAJOR"),
                    "status": "OPEN",
                    "created_at": now,
                    "updated_at": now,
                })

                # 更新每个 Bug 的 cluster_id
                for bug_id in cluster_data.get("bug_ids", []):
                    try:
                        await bug_repo.update(bug_id, {"cluster_id": cluster_id})
                    except Exception:
                        pass

                saved_ids.append(cluster_id)

        return saved_ids
    except Exception:
        return []


async def get_clusters_for_project(project_id: str) -> list[dict[str, Any]]:
    """获取项目的所有 Bug 聚类。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            repo = Repository("bug_clusters", session)
            clusters = await repo.list(project_id=project_id)

            result = []
            for c in clusters:
                bug_ids = json.loads(getattr(c, "bug_ids_json", "[]") or "[]")
                result.append({
                    "id": c.id,
                    "project_id": getattr(c, "project_id", ""),
                    "cluster_key": getattr(c, "cluster_key", ""),
                    "bug_ids": bug_ids,
                    "bug_count": len(bug_ids),
                    "representative_bug_id": getattr(c, "representative_bug_id", ""),
                    "root_cause_summary": getattr(c, "root_cause_summary", ""),
                    "severity": getattr(c, "severity", "MAJOR"),
                    "status": getattr(c, "status", "OPEN"),
                    "created_at": getattr(c, "created_at", ""),
                    "updated_at": getattr(c, "updated_at", ""),
                })
            return result
    except Exception:
        return []


async def get_cluster_detail(cluster_id: str) -> dict[str, Any] | None:
    """获取单个聚类详情，包含所有成员 Bug。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            cluster_repo = Repository("bug_clusters", session)
            cluster = await cluster_repo.get(cluster_id)
            if not cluster:
                return None

            bug_ids = json.loads(getattr(cluster, "bug_ids_json", "[]") or "[]")
            bug_repo = Repository("bugs", session)
            member_bugs = []
            for bid in bug_ids:
                bug = await bug_repo.get(bid)
                if bug:
                    member_bugs.append({
                        "id": bug.id,
                        "title": getattr(bug, "title", ""),
                        "description": getattr(bug, "description", ""),
                        "severity": getattr(bug, "severity", "MINOR"),
                        "bug_type": getattr(bug, "bug_type", "FUNCTIONAL"),
                        "status": getattr(bug, "status", "OPEN"),
                        "ai_confidence": getattr(bug, "ai_confidence", 75),
                        "created_at": getattr(bug, "created_at", ""),
                    })

            return {
                "id": cluster.id,
                "project_id": getattr(cluster, "project_id", ""),
                "cluster_key": getattr(cluster, "cluster_key", ""),
                "bug_ids": bug_ids,
                "bug_count": len(bug_ids),
                "representative_bug_id": getattr(cluster, "representative_bug_id", ""),
                "root_cause_summary": getattr(cluster, "root_cause_summary", ""),
                "severity": getattr(cluster, "severity", "MAJOR"),
                "status": getattr(cluster, "status", "OPEN"),
                "created_at": getattr(cluster, "created_at", ""),
                "updated_at": getattr(cluster, "updated_at", ""),
                "members": member_bugs,
            }
    except Exception:
        return None


async def assign_cluster(cluster_id: str, assignee: str) -> bool:
    """指派聚类负责人。"""
    try:
        from backend.db.engine import async_session_factory
        from backend.db.repository import Repository

        async with async_session_factory() as session:
            repo = Repository("bug_clusters", session)
            await repo.update(cluster_id, {
                "root_cause_summary": f"[指派给 {assignee}]",
                "updated_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
        return True
    except Exception:
        return False