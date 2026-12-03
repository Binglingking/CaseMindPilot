"""Per-unit generators for batch flow.

Each unit calls the LLM once with a *unit-scoped* context: the unit name +
description + retrieved chunks + reference text. The system prompt reuses
QueryAgent's DEFAULT_TESTCASE / DEFAULT_XMIND so output shape matches the
single-shot path users are already familiar with.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Optional

from backend.agents.base import AgentBase, load_prompt
from backend.agents.query_agent import DEFAULT_TESTCASE, DEFAULT_XMIND
from backend.core.llm import LLMConfig, chat, try_parse_json
from backend.schemas.batch import BatchUnit


logger = logging.getLogger(__name__)


@dataclass
class UnitGenResult:
    unit_id: str
    success: bool
    output: str = ""              # raw markdown for xmind, or raw JSON string for testcase
    cases: list[dict] | None = None  # parsed for testcase
    node_count: int = 0           # for xmind
    llm_calls: int = 0
    duration_ms: int = 0
    error: Optional[str] = None


def _build_user_prompt_testcase(unit: BatchUnit, question: str, ctx: str, ref_text: str,
                                target_cases: int, outline: str = "") -> str:
    parts = [
        f"全局需求/目标：{question}",
        f"\n当前生成单元：{unit.name}",
        f"单元说明：{unit.description or '（无）'}",
        f"目标用例数上限：{target_cases}（请充分展开此单元的细节，但不要超出此单元的范围）",
    ]
    if outline:
        parts.append(
            f"\n===== 已确认的需求大纲（生成内容必须与大纲一致）=====\n"
            f"{outline}\n===== END ====="
        )
    if ctx:
        parts.append(
            f"\n===== PRIMARY SOURCES（权威原文，用例依据）=====\n{ctx}\n===== END ====="
        )
    if ref_text:
        parts.append(
            f"\n===== 用户 @ 引用的文件 =====\n{ref_text}\n===== END ====="
        )
    parts.append(
        "\n规则：用例的需求点、字段、步骤、预期必须来自 PRIMARY SOURCES 或引用文件；"
        "只生成属于本单元范围内的用例；若本单元在 PRIMARY SOURCES 中证据不足，请如实减少用例数，"
        "并对推测用例设置 uncertain=true。请严格按 JSON 格式输出测试用例。"
    )
    return "\n".join(parts)


def _build_user_prompt_xmind(unit: BatchUnit, question: str, ctx: str, ref_text: str,
                             outline: str = "") -> str:
    parts = [
        f"全局主题：{question}",
        f"\n当前生成单元：{unit.name}",
        f"单元说明：{unit.description or '（无）'}",
    ]
    if outline:
        parts.append(
            f"\n===== 已确认的需求大纲（生成内容必须与大纲一致）=====\n"
            f"{outline}\n===== END ====="
        )
    if ctx:
        parts.append(
            f"\n===== PRIMARY SOURCES（权威原文）=====\n{ctx}\n===== END ====="
        )
    if ref_text:
        parts.append(
            f"\n===== 用户 @ 引用的文件 =====\n{ref_text}\n===== END ====="
        )
    parts.append(
        "\n请输出该单元的 XMind 子脑图，第一行用 `# <单元名>` 作为根，"
        "层级 ≤ 4，仅展开本单元相关节点；推测节点末尾加 (?) 。"
        "禁止表格 / 代码块 / 图片语法。"
    )
    return "\n".join(parts)


def _count_md_nodes(md: str) -> int:
    n = 0
    for line in (md or "").splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#") or stripped.startswith("-"):
            n += 1
    return n


class UnitTestcaseGenerator(AgentBase):
    name = "unit_testcase_generator"

    def run(
        self,
        unit: BatchUnit,
        question: str,
        llm_cfg: LLMConfig,
        *,
        retrieved_ctx: str = "",
        ref_text: str = "",
        memory_prompt: str = "",
        target_cases: int = 50,
        outline: str = "",
    ) -> UnitGenResult:
        base = load_prompt("testcase.txt") or DEFAULT_TESTCASE
        sys_prompt = (memory_prompt + "\n\n" + base).strip() if memory_prompt else base
        user = _build_user_prompt_testcase(unit, question, retrieved_ctx, ref_text, target_cases, outline)
        t0 = time.time()
        llm_calls = 0
        last_error = None
        for attempt in range(2):  # 最多重试 1 次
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
                llm_calls += 1
                break  # 成功则退出重试循环
            except Exception as e:
                llm_calls += 1
                last_error = e
                if attempt == 0:
                    logger.warning(
                        "[unit_testcase] LLM 失败 unit=%s，准备重试 (1/2): %s",
                        unit.unit_id, e,
                    )
                    time.sleep(2)  # 短暂等待后重试
                    continue
                logger.exception("[unit_testcase] LLM 失败 unit=%s (已重试)", unit.unit_id)
                return UnitGenResult(
                    unit_id=unit.unit_id, success=False,
                    error=f"LLM 调用失败（已重试1次）：{e!r}",
                    duration_ms=int((time.time() - t0) * 1000),
                    llm_calls=llm_calls,
                )
        else:
            # 理论上不会走到这里，但防御一下
            return UnitGenResult(
                unit_id=unit.unit_id, success=False,
                error=f"LLM 调用失败（已重试1次）：{last_error!r}",
                duration_ms=int((time.time() - t0) * 1000),
                llm_calls=llm_calls,
            )
        data = try_parse_json(raw) or {"cases": [], "_raw": raw}
        if isinstance(data, list):
            data = {"cases": data}
        cases = data.get("cases") or []
        if not isinstance(cases, list):
            cases = []
        return UnitGenResult(
            unit_id=unit.unit_id,
            success=True,
            output=raw,
            cases=cases,
            llm_calls=llm_calls,
            duration_ms=int((time.time() - t0) * 1000),
        )


class UnitXMindGenerator(AgentBase):
    name = "unit_xmind_generator"

    def run(
        self,
        unit: BatchUnit,
        question: str,
        llm_cfg: LLMConfig,
        *,
        retrieved_ctx: str = "",
        ref_text: str = "",
        memory_prompt: str = "",
        outline: str = "",
    ) -> UnitGenResult:
        base = load_prompt("xmind.txt") or DEFAULT_XMIND
        sys_prompt = (memory_prompt + "\n\n" + base).strip() if memory_prompt else base
        user = _build_user_prompt_xmind(unit, question, retrieved_ctx, ref_text, outline)
        t0 = time.time()
        llm_calls = 0
        last_error = None
        for attempt in range(2):  # 最多重试 1 次
            try:
                raw = chat(
                    messages=[
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user},
                    ],
                    cfg=llm_cfg,
                    temperature=0.2,
                )
                llm_calls += 1
                break  # 成功则退出重试循环
            except Exception as e:
                llm_calls += 1
                last_error = e
                if attempt == 0:
                    logger.warning(
                        "[unit_xmind] LLM 失败 unit=%s，准备重试 (1/2): %s",
                        unit.unit_id, e,
                    )
                    time.sleep(2)  # 短暂等待后重试
                    continue
                logger.exception("[unit_xmind] LLM 失败 unit=%s (已重试)", unit.unit_id)
                return UnitGenResult(
                    unit_id=unit.unit_id, success=False,
                    error=f"LLM 调用失败（已重试1次）：{e!r}",
                    duration_ms=int((time.time() - t0) * 1000),
                    llm_calls=llm_calls,
                )
        else:
            return UnitGenResult(
                unit_id=unit.unit_id, success=False,
                error=f"LLM 调用失败（已重试1次）：{last_error!r}",
                duration_ms=int((time.time() - t0) * 1000),
                llm_calls=llm_calls,
            )
        md = (raw or "").strip()
        return UnitGenResult(
            unit_id=unit.unit_id,
            success=True,
            output=md,
            node_count=_count_md_nodes(md),
            llm_calls=llm_calls,
            duration_ms=int((time.time() - t0) * 1000),
        )
