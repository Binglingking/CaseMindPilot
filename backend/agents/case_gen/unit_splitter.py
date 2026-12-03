"""UnitSplitter — split a user requirement into independent generation units.

Splits the question + reference docs + retrieved chunks into ≤N small,
low-coupling units, each estimated to produce ≤50 test cases (or one
focused xmind sub-tree). Used by the batch generation flow to avoid the
LLM single-call output token cap.
"""
from __future__ import annotations

import json
import logging
import uuid

from backend.agents.base import AgentBase
from backend.core.llm import LLMConfig, chat, try_parse_json
from backend.schemas.batch import BatchKind, BatchUnit, SplitDraft


logger = logging.getLogger(__name__)


DEFAULT_TARGET_CASES_PER_UNIT = 50
MIN_UNITS = 1
MAX_UNITS = 20


SPLITTER_PROMPT = (
    "你是资深需求拆分专家。任务：把用户的生成请求拆分成若干个 **相互独立、内部高内聚** 的生成单元，"
    "每个单元后续会单独调用 LLM 生成测试用例或 XMind 子脑图。\n\n"
    "====================\n"
    "拆分原则（必须遵守）\n"
    "====================\n"
    "1. **独立性**：每个单元是一个相对独立的功能点或业务场景；单元之间字段/流程交叉尽量少；\n"
    "2. **粒度**：每个单元最终生成的用例数预估 ≤ {target} 条；过细要合并，过粗要拆分；\n"
    "3. **覆盖**：所有单元的集合必须覆盖输入需求的全部主要功能点，**不得遗漏**；\n"
    "4. **命名**：unit_id 用稳定的英文 / 拼音短名（snake_case，≤24 字符），name 用 ≤16 字中文；\n"
    "5. **范围**：单元数量根据需求复杂度自适应；少则 {min_units}，多则 {max_units}；\n"
    "6. **description**：≤80 字，写清本单元要覆盖的范围与关键场景，让下游 generator 能据此聚焦。\n\n"
    "====================\n"
    "输出 JSON Schema（严格）\n"
    "====================\n"
    "{{\n"
    '  "units": [\n'
    "    {{\n"
    '      "unit_id": "snake_case_id",\n'
    '      "name": "中文短名",\n'
    '      "description": "本单元要覆盖的范围",\n'
    '      "estimated_cases": 30\n'
    "    }}\n"
    "  ],\n"
    '  "rationale": "≤120 字，说明拆分依据"\n'
    "}}\n\n"
    "====================\n"
    "输出约束\n"
    "====================\n"
    "1. 只输出一个合法 JSON 对象，禁止 Markdown 围栏、解释、前言结语；\n"
    "2. unit_id 全局唯一，禁止重复；\n"
    "3. estimated_cases 为正整数，≤ {target}；\n"
    "4. UTF-8、双引号、无尾随逗号。"
)


def _build_user_prompt(
    question: str,
    ref_text: str,
    retrieved_ctx: str,
    kind: BatchKind,
    *,
    outline: str = "",
    review_text: str = "",
    previous_units: list[BatchUnit] | None = None,
) -> str:
    target_kind = "测试用例" if kind == "testcase" else "XMind 节点"
    parts = [
        f"生成目标类型：{target_kind}",
        f"\n===== 用户需求 =====\n{question}\n===== END =====",
    ]
    if outline:
        parts.append(
            f"\n===== 已确认的需求大纲（拆分必须覆盖大纲全部功能点）=====\n"
            f"{outline}\n===== END ====="
        )
    if retrieved_ctx:
        parts.append(
            f"\n===== 项目检索上下文（参考定位，不要原文搬运）=====\n"
            f"{retrieved_ctx}\n===== END ====="
        )
    if ref_text:
        parts.append(
            f"\n===== 用户 @ 引用的文件 =====\n{ref_text}\n===== END ====="
        )
    if previous_units:
        prev = [
            {"unit_id": u.unit_id, "name": u.name, "description": u.description,
             "estimated_cases": u.estimated_cases}
            for u in previous_units
        ]
        parts.append(
            f"\n===== 上一次的模块拆分方案（在其基础上优化）=====\n"
            f"{json.dumps(prev, ensure_ascii=False, indent=2)}\n===== END ====="
        )
    if review_text:
        parts.append(
            f"\n===== 模块评审意见（必须逐条吸收处理）=====\n{review_text}\n===== END ====="
        )
    parts.append("\n请按规则输出拆分结果 JSON。")
    return "\n".join(parts)


OPTIMIZER_PROMPT = (
    "你是资深需求拆分专家。现在有一份 **已有的模块拆分方案** 和一份 **模块评审意见**，"
    "任务：吸收评审意见，输出一份优化后的模块拆分方案（不一定要全部推翻，合理的模块保留）。\n\n"
    "====================\n"
    "优化原则（必须遵守）\n"
    "====================\n"
    "1. 评审意见中每一条都必须被处理：要么按建议调整，要么在 rationale 中说明不采纳的理由；\n"
    "2. 拆分原则与初版一致：独立性 / 粒度（每单元最终用例数预估 ≤ {target} 条）/ 覆盖不遗漏；\n"
    "3. **必须覆盖需求大纲的全部功能点**（若提供了大纲）；\n"
    "4. 已被评审认可的模块尽量保留原 unit_id 与名称，便于追溯；\n"
    "5. 输出的是 **完整的优化后方案**（全量模块列表，不是增量补丁）。\n\n"
    "====================\n"
    "输出 JSON Schema（严格）\n"
    "====================\n"
    "{{\n"
    '  "units": [\n'
    "    {{\n"
    '      "unit_id": "snake_case_id",\n'
    '      "name": "中文短名",\n'
    '      "description": "本单元要覆盖的范围",\n'
    '      "estimated_cases": 30\n'
    "    }}\n"
    "  ],\n"
    '  "rationale": "≤120 字，说明本次优化改了什么、评审意见如何被吸收"\n'
    "}}\n\n"
    "====================\n"
    "输出约束\n"
    "====================\n"
    "1. 只输出一个合法 JSON 对象，禁止 Markdown 围栏、解释、前言结语；\n"
    "2. unit_id 全局唯一，禁止重复；\n"
    "3. estimated_cases 为正整数，≤ {target}；\n"
    "4. UTF-8、双引号、无尾随逗号。"
)


def _normalize_unit_id(raw: str, existing: set[str]) -> str:
    s = (raw or "").strip().lower().replace(" ", "_")
    # keep only [a-z0-9_]
    s = "".join(ch for ch in s if ch.isalnum() or ch == "_")
    if not s:
        s = f"unit_{uuid.uuid4().hex[:8]}"
    base = s[:24]
    candidate = base
    n = 2
    while candidate in existing:
        suffix = f"_{n}"
        candidate = base[: 24 - len(suffix)] + suffix
        n += 1
    existing.add(candidate)
    return candidate


def _parse_units(raw: str, target: int) -> tuple[list[BatchUnit], str]:
    data = try_parse_json(raw) or {}
    if not isinstance(data, dict):
        return [], ""
    items = data.get("units") or []
    if not isinstance(items, list):
        return [], ""
    rationale = str(data.get("rationale") or "").strip()
    used: set[str] = set()
    units: list[BatchUnit] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        unit_id = _normalize_unit_id(str(it.get("unit_id") or name), used)
        est = it.get("estimated_cases")
        try:
            est_int = int(est) if est is not None else 0
        except (TypeError, ValueError):
            est_int = 0
        est_int = max(0, min(est_int, target * 2))
        units.append(BatchUnit(
            unit_id=unit_id,
            name=name[:32],
            description=str(it.get("description") or "")[:200],
            estimated_cases=est_int,
        ))
    return units, rationale


def _fallback_single_unit(question: str) -> list[BatchUnit]:
    short = (question or "").strip().replace("\n", " ")[:24] or "整体"
    return [BatchUnit(
        unit_id="unit_overall",
        name=short,
        description=(question or "")[:200],
        estimated_cases=0,
    )]


class UnitSplitter(AgentBase):
    name = "unit_splitter"

    def run(
        self,
        question: str,
        kind: BatchKind,
        llm_cfg: LLMConfig,
        *,
        ref_text: str = "",
        retrieved_ctx: str = "",
        target_cases_per_unit: int = DEFAULT_TARGET_CASES_PER_UNIT,
        min_units: int = MIN_UNITS,
        max_units: int = MAX_UNITS,
        outline: str = "",
        review_text: str = "",
        previous_units: list[BatchUnit] | None = None,
    ) -> SplitDraft:
        if review_text:
            # 重新优化模式（bug单#9）：按评审意见在已有方案基础上优化
            sys_prompt = OPTIMIZER_PROMPT.format(target=target_cases_per_unit)
            action = "重新优化"
        else:
            sys_prompt = SPLITTER_PROMPT.format(
                target=target_cases_per_unit,
                min_units=min_units,
                max_units=max_units,
            )
            action = "拆分"
        user = _build_user_prompt(
            question, ref_text, retrieved_ctx, kind,
            outline=outline, review_text=review_text, previous_units=previous_units,
        )
        try:
            raw = chat(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user},
                ],
                cfg=llm_cfg,
                temperature=0.2,
                json_mode=True,
            )
        except Exception as e:
            logger.exception("[unit_splitter] LLM 调用失败，使用 fallback")
            return SplitDraft(
                question=question, kind=kind,
                units=_fallback_single_unit(question),
                rationale=f"LLM {action}失败，已退化为单单元：{e!r}",
                fallback=True,
            )

        units, rationale = _parse_units(raw, target_cases_per_unit)
        if not units:
            logger.warning("[unit_splitter] LLM 返回未能解析出单元，使用 fallback")
            return SplitDraft(
                question=question, kind=kind,
                units=_fallback_single_unit(question),
                rationale=f"LLM 输出未能解析出单元，已退化为单单元（{action}）",
                fallback=True,
            )
        if len(units) > max_units:
            units = units[:max_units]
        return SplitDraft(
            question=question, kind=kind,
            units=units, rationale=rationale, fallback=False,
        )
        try:
            raw = chat(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user},
                ],
                cfg=llm_cfg,
                temperature=0.2,
                json_mode=True,
            )
        except Exception as e:
            logger.exception("[unit_splitter] LLM 调用失败，使用 fallback")
            return SplitDraft(
                question=question, kind=kind,
                units=_fallback_single_unit(question),
                rationale=f"LLM 拆分失败，已退化为单单元：{e!r}",
                fallback=True,
            )

        units, rationale = _parse_units(raw, target_cases_per_unit)
        if not units:
            logger.warning("[unit_splitter] LLM 返回未能解析出单元，使用 fallback")
            return SplitDraft(
                question=question, kind=kind,
                units=_fallback_single_unit(question),
                rationale="LLM 输出未能解析出单元，已退化为单单元",
                fallback=True,
            )
        if len(units) > max_units:
            units = units[:max_units]
        return SplitDraft(
            question=question, kind=kind,
            units=units, rationale=rationale, fallback=False,
        )
