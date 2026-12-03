"""ReqOutliner — 需求大纲生成（bug单#9.1）。

在 XMind 批量生成流程的最前面运行：AI 分析用户需求（含 @ 引用与检索上下文），
产出一份结构化「需求大纲」markdown，交由人工确认/编辑后，作为后续模块拆分
与单元生成的约束上下文。
"""
from __future__ import annotations

import logging

from backend.agents.base import AgentBase
from backend.core.llm import LLMConfig, chat
from backend.schemas.batch import BatchKind


logger = logging.getLogger(__name__)


OUTLINER_PROMPT = (
    "你是资深测试需求分析师。任务：根据用户的生成请求（可含检索上下文与引用文件），"
    "输出一份 **需求大纲**，供人工确认后作为后续模块拆分和 XMind 生成的统一依据。\n\n"
    "====================\n"
    "大纲要求（必须遵守）\n"
    "====================\n"
    "1. 用 Markdown 输出，层级 ≤ 3，总长度 300~1200 字；\n"
    "2. 结构固定为：\n"
    "   `## 需求概述`（2~4 句话概括目标与范围）\n"
    "   `## 功能点分解`（编号列出主要功能点，每个功能点：一句话说明 + 关键规则/边界/异常场景）\n"
    "   `## 数据与状态`（关键数据对象、状态流转，若无则写「无明显数据要求」）\n"
    "   `## 约束与非功能`（性能/权限/兼容等，若无则写「无」）\n"
    "   `## 待澄清问题`（需求中模糊、缺失、矛盾之处，编号列出；无则写「无」）\n"
    "3. 只提炼与组织需求本身，**不要设计具体测试用例**；\n"
    "4. 证据不足的条目末尾加 (?) 标记推测；\n"
    "5. 禁止表格 / 代码块 / 图片语法；直接输出 Markdown 正文，不要前后解释。"
)


def _build_user_prompt(question: str, ref_text: str, retrieved_ctx: str, kind: BatchKind) -> str:
    target_kind = "XMind 脑图" if kind == "xmind" else "测试用例"
    parts = [
        f"生成目标类型：{target_kind}",
        f"\n===== 用户需求 =====\n{question}\n===== END =====",
    ]
    if retrieved_ctx:
        parts.append(
            f"\n===== 项目检索上下文（参考定位，不要原文搬运）=====\n"
            f"{retrieved_ctx}\n===== END ====="
        )
    if ref_text:
        parts.append(
            f"\n===== 用户 @ 引用的文件 =====\n{ref_text}\n===== END ====="
        )
    parts.append("\n请按规则输出需求大纲 Markdown。")
    return "\n".join(parts)


class ReqOutliner(AgentBase):
    name = "req_outliner"

    def run(
        self,
        question: str,
        kind: BatchKind,
        llm_cfg: LLMConfig,
        *,
        ref_text: str = "",
        retrieved_ctx: str = "",
    ) -> str:
        user = _build_user_prompt(question, ref_text, retrieved_ctx, kind)
        raw = chat(
            messages=[
                {"role": "system", "content": OUTLINER_PROMPT},
                {"role": "user", "content": user},
            ],
            cfg=llm_cfg,
            temperature=0.2,
        )
        return (raw or "").strip()
