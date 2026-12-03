"""UnitReviewer — 模块评审（bug单#9.1 / 9.2）。

对「AI 分模块」产出的模块草稿做独立评审：覆盖完整性、粒度、重叠、
依赖顺序、命名。输出结构化问题清单，供用户确认（可补充意见）后，
由 UnitSplitter 按 review 意见重新优化模块划分。
"""
from __future__ import annotations

import json
import logging

from backend.agents.base import AgentBase
from backend.core.llm import LLMConfig, chat, try_parse_json
from backend.schemas.batch import BatchKind, BatchUnit, UnitIssue, UnitReview


logger = logging.getLogger(__name__)


REVIEWER_PROMPT = (
    "你是资深测试架构师，负责评审一份 **模块拆分方案**（拆分结果将逐模块生成"
    "测试用例或 XMind 子脑图）。请从以下维度逐条检查并输出问题：\n\n"
    "====================\n"
    "评审维度\n"
    "====================\n"
    "1. **coverage 覆盖**：对照需求找遗漏的功能点 / 边界 / 异常场景；\n"
    "2. **granularity 粒度**：过粗（单模块预计用例远超上限）或过细（可合并的碎片模块）；\n"
    "3. **overlap 重叠**：模块之间范围交叉、职责不清；\n"
    "4. **dependency 依赖**：模块间存在顺序依赖导致无法独立生成；\n"
    "5. **naming 命名**：unit_id 重复/不规范、name 含义不清；\n"
    "6. **description 说明**：模块说明缺失或不足以指导生成。\n\n"
    "====================\n"
    "输出 JSON Schema（严格）\n"
    "====================\n"
    "{{\n"
    '  "summary": "≤120 字总体评价",\n'
    '  "overall_ok": false,\n'
    '  "issues": [\n'
    "    {{\n"
    '      "unit_id": "关联的模块 id；全局问题填空字符串",\n'
    '      "severity": "high | medium | low",\n'
    '      "type": "coverage | granularity | overlap | dependency | naming | other",\n'
    '      "comment": "问题描述（≤80字）",\n'
    '      "suggestion": "具体优化建议（≤80字）"\n'
    "    }}\n"
    "  ]\n"
    "}}\n\n"
    "====================\n"
    "输出约束\n"
    "====================\n"
    "1. 只输出一个合法 JSON 对象，禁止 Markdown 围栏、解释；\n"
    "2. overall_ok=true 表示方案合格、无需重新优化（此时 issues 可为空）；\n"
    "3. 问题按 severity 从高到低排序；无问题时 issues 为空数组；\n"
    "4. UTF-8、双引号、无尾随逗号。"
)


def _build_user_prompt(
    question: str,
    kind: BatchKind,
    units: list[BatchUnit],
    ref_text: str,
    retrieved_ctx: str,
    outline: str,
    extra_notes: str,
) -> str:
    target_kind = "测试用例" if kind == "testcase" else "XMind 节点"
    units_json = json.dumps(
        [{"unit_id": u.unit_id, "name": u.name, "description": u.description,
          "estimated_cases": u.estimated_cases} for u in units],
        ensure_ascii=False, indent=2,
    )
    parts = [
        f"生成目标类型：{target_kind}",
        f"\n===== 用户需求 =====\n{question}\n===== END =====",
        f"\n===== 待评审的模块拆分方案 =====\n{units_json}\n===== END =====",
    ]
    if outline:
        parts.append(f"\n===== 已确认的需求大纲（评审对照基准）=====\n{outline}\n===== END =====")
    if retrieved_ctx:
        parts.append(
            f"\n===== 项目检索上下文（参考定位，不要原文搬运）=====\n"
            f"{retrieved_ctx}\n===== END ====="
        )
    if ref_text:
        parts.append(
            f"\n===== 用户 @ 引用的文件 =====\n{ref_text}\n===== END ====="
        )
    if extra_notes:
        parts.append(f"\n===== 用户补充的评审关注点 =====\n{extra_notes}\n===== END =====")
    parts.append("\n请按规则输出模块评审结果 JSON。")
    return "\n".join(parts)


def _parse_review(raw: str) -> UnitReview:
    data = try_parse_json(raw)
    if not isinstance(data, dict):
        return UnitReview(summary="", overall_ok=True, issues=[])
    issues_raw = data.get("issues") or []
    issues: list[UnitIssue] = []
    if isinstance(issues_raw, list):
        for it in issues_raw:
            if not isinstance(it, dict):
                continue
            sev = str(it.get("severity") or "medium").lower()
            if sev not in ("high", "medium", "low"):
                sev = "medium"
            issues.append(UnitIssue(
                unit_id=str(it.get("unit_id") or ""),
                severity=sev,  # type: ignore[arg-type]
                type=str(it.get("type") or "other"),
                comment=str(it.get("comment") or "")[:200],
                suggestion=str(it.get("suggestion") or "")[:200],
            ))
    return UnitReview(
        summary=str(data.get("summary") or "")[:300],
        overall_ok=bool(data.get("overall_ok")),
        issues=issues,
    )


class UnitReviewer(AgentBase):
    name = "unit_reviewer"

    def run(
        self,
        question: str,
        kind: BatchKind,
        units: list[BatchUnit],
        llm_cfg: LLMConfig,
        *,
        ref_text: str = "",
        retrieved_ctx: str = "",
        outline: str = "",
        extra_notes: str = "",
    ) -> UnitReview:
        user = _build_user_prompt(question, kind, units, ref_text, retrieved_ctx, outline, extra_notes)
        try:
            raw = chat(
                messages=[
                    {"role": "system", "content": REVIEWER_PROMPT},
                    {"role": "user", "content": user},
                ],
                cfg=llm_cfg,
                temperature=0.2,
                json_mode=True,
            )
        except Exception as e:
            logger.exception("[unit_reviewer] LLM 调用失败")
            # 评审失败不阻塞流程：返回"通过"评审，用户可直接继续生成
            return UnitReview(
                summary=f"AI 评审调用失败，可跳过评审直接生成：{e!r}",
                overall_ok=True,
                issues=[],
            )
        review = _parse_review(raw)
        if review.issues:
            order = {"high": 0, "medium": 1, "low": 2}
            review.issues.sort(key=lambda i: order.get(i.severity, 1))
        return review
