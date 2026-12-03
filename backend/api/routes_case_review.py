"""用例评审路由（bug单#12）—— AI 对话内两段式用例评审。

流程：
  1. POST /analyze：用户在「用例评审」模式下 @引用用例文件（历史用例 Excel /
     AI用例库输出），后端解析出用例清单，AI 逐条评审 → {summary, items}
  2. 用户在评审卡上编辑/勾选确认后 →
     POST /apply：仅对需要优化/补充的条目生成新用例（不全量重写），
     结果写入 AI 用例库（testcase kind）。

Mounted under /api/case-review in routes.py.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.agents.query_agent import DEFAULT_TESTCASE  # noqa: F401 — 保留与生成侧一致的语义引用
from backend.api.routes_batch import LLMSettings
from backend.core.llm import LLMConfig, chat, try_parse_json
from backend.services import legacy_service, output_service


logger = logging.getLogger(__name__)

router = APIRouter()

# 单次评审的用例总数安全上限（防止病态输入；正常按批次分块调用 LLM）
MAX_REVIEW_CASES = 2000
# 每批送入一次 LLM 的用例数（bug单#12验收②：分批评审）
REVIEW_CHUNK_SIZE = 40

REVIEW_ANALYZE_PROMPT = (
    "你是资深测试用例评审专家。给定一批测试用例，请找出其中的问题，"
    "输出一份**问题清单**（不需要逐条罗列质量合格的用例）。\n\n"
    "问题类型（type）：\n"
    "- optimize：需优化——某个已有用例存在问题（步骤不完整/预期不明确/表述含糊/"
    "优先级不当/步骤与预期不匹配等），需要修改该用例；\n"
    "- supplement：需补充——某些场景存在明显缺口（边界值/异常流/权限/并发等），"
    "需要新增用例覆盖。\n"
    "- 若出现「用户评审要求」，它是**最高优先级**：与上述默认规则冲突时，一律以用户要求为准。\n\n"
    "====================\n"
    "输出 JSON Schema（严格）\n"
    "====================\n"
    "{\n"
    '  "summary": "≤200字总体评价（质量面、主要问题类型、覆盖缺口）",\n'
    '  "problems": [\n'
    "    {\n"
    '      "type": "optimize | supplement",\n'
    '      "case_names": ["涉及的原用例名称（可多个；supplement 时为相关的用例或空）"],\n'
    '      "description": "问题描述（具体、可定位，≤150字）",\n'
    '      "suggestion": "优化/补充建议（具体可执行，≤200字）"\n'
    "    }\n"
    "  ]\n"
    "}\n\n"
    "====================\n"
    "输出约束\n"
    "====================\n"
    "1. 只输出发现的问题，每条问题一个对象；相同问题合并为一条，不重复；\n"
    "2. case_names 用输入清单中的用例原名（name 字段）；\n"
    "3. 只输出一个合法 JSON 对象，禁止 Markdown 围栏、解释；\n"
    "4. UTF-8、双引号、无尾随逗号。"
)

REVIEW_APPLY_PROMPT = (
    "你是资深测试设计专家。给定「评审问题 + 相关原用例 + 优化/补充建议」，"
    "请生成 **优化/补充后的用例**（独立补充文件，不重写原用例全量）。\n\n"
    "====================\n"
    "要求（必须遵守）\n"
    "====================\n"
    "1. 只输出解决**该条问题**的用例：optimize 输出修复后的用例（保留原用例合理内容），"
    "supplement 输出新增的补充用例（可多条）；\n"
    "2. **不要**输出与该问题无关的用例，不做全量重写；\n"
    "3. 每条用例字段：name（用例名称）、module（模块）、sub_item（子项）、"
    "preconditions（前置条件，多项用 \\n 分隔并带序号）、steps（步骤数组，元素为 {action, data, expected}，"
    "expected 为该步骤的预期结果）、expected_result（整条用例预期，可空）、"
    "priority（P0/P1/P2）、category（功能/边界/异常等）、source（相关原用例名称）；\n"
    "4. 若建议中含用户人工修正的内容，以用户修正为准。\n\n"
    "====================\n"
    "输出 JSON Schema（严格）\n"
    "====================\n"
    "{\n"
    '  "cases": [\n'
    "    {\n"
    '      "name": "用例名称", "module": "模块", "sub_item": "子项",\n'
    '      "preconditions": "…", "steps": [{"action": "…", "data": "…", "expected": "…"}],\n'
    '      "expected_result": "…", "priority": "P1", "category": "功能",\n'
    '      "source": "相关原用例名称或空"\n'
    "    }\n"
    "  ]\n"
    "}\n\n"
    "只输出一个合法 JSON 对象，禁止围栏与解释。"
)


def _case_brief(c: dict, idx: int = 0) -> dict:
    """压缩单条用例为评审输入（截断超长字段，控制上下文体积）。

    bug单#12验收①：LegacyCase 形态的预期挂在每个步骤上（steps[*].expected），
    必须随步骤一起给出，否则 AI 会看到「预期结果字段全部缺失」。
    """
    def _cut(v, n=200):
        s = str(v) if v is not None else ""
        return s[:n]

    steps = c.get("steps") or []
    step_rows = []
    for s in steps[:20]:
        if isinstance(s, str):
            step_rows.append(_cut(s, 160))
        else:
            row = " ".join(x for x in (s.get("action", ""), s.get("data", "")) if x).strip()
            if s.get("expected"):
                row = f"{row} ｜预期：{s['expected']}".strip()
            step_rows.append(_cut(row, 160))
    expected = c.get("expected_result") or c.get("expected") or ""
    if not expected and isinstance(steps, list):
        expects = []
        for j, s in enumerate(steps):
            if isinstance(s, dict) and s.get("expected"):
                sidx = s.get("index") or s.get("step") or j + 1
                expects.append(f"{sidx}. {s['expected']}")
        if expects:
            expected = "\n".join(expects)
    return {
        "case_index": idx,
        "name": _cut(c.get("name") or c.get("title"), 80),
        "module": _cut(c.get("module"), 40),
        "sub_item": _cut(c.get("sub_item"), 60),
        "preconditions": _cut(c.get("preconditions")),
        "steps": step_rows,
        "expected_result": _cut(expected),
        "priority": _cut(c.get("priority"), 10),
        "category": _cut(c.get("category") or c.get("type"), 20),
        "source": _cut(c.get("_source"), 80),
    }


def _collect_cases(project: str, mentions: list[dict]) -> tuple[list[dict], list[str]]:
    """从 @ 引用中收集可评审用例：outputs(testcase) + legacy 历史用例。"""
    cases: list[dict] = []
    sources: list[str] = []
    for m in mentions or []:
        mtype = str(m.get("type") or "")
        try:
            if mtype == "output" and m.get("kind") == "testcase":
                fname = str(m.get("filename") or "")
                content = output_service.read_output_content(project, "testcase", fname)
                cs = content.get("cases") or []
                if cs:
                    sources.append(fname)
                    for c in cs:
                        c = dict(c)
                        c["_source"] = fname
                        cases.append(c)
            elif mtype == "legacy_case":
                fid = str(m.get("file_id") or "")
                cs = legacy_service.list_excel_cases(project, fid)
                if cs:
                    sources.append(str(m.get("name") or fid))
                    for c in cs:
                        c = dict(c)
                        c["_source"] = str(m.get("name") or fid)
                        cases.append(c)
        except Exception as e:  # 单个引用失败不影响整体
            logger.warning("[case-review] 解析引用失败 %r: %r", m, e)
    return cases, sources


# 需求文档 / Xmind 作为评审参考资料的截断长度（每个文件）
_REVIEW_CONTEXT_MAX_CHARS = 6000


def _collect_context(project: str, mentions: list[dict]) -> list[dict]:
    """收集需求文档 / Xmind 引用作为评审参考资料（bug单#12验收③）。

    测试用例引用是评审对象（_collect_cases），其余引用作为上下文
    提供给 AI，使其理解被评审用例对应的需求背景。
    """
    from pathlib import Path

    blocks: list[dict] = []
    for m in mentions or []:
        mtype = str(m.get("type") or "")
        try:
            if mtype == "output" and m.get("kind") == "xmind":
                data = output_service.read_output_content(project, "xmind", str(m.get("filename") or ""))
                content = str(data.get("markdown") or "")
                label = str(m.get("filename") or "输出-XMind")
            elif mtype == "legacy_xmind":
                blk = legacy_service.resolve_legacy_xmind_mention(project, str(m.get("file_id") or ""))
                content = str((blk or {}).get("content") or "")
                label = str((blk or {}).get("name") or m.get("name") or "历史XMind")
            elif mtype == "doc":
                from backend.core.parser import parse_file

                path = Path(str(m.get("path") or ""))
                content = parse_file(path) if path.exists() else ""
                label = str(m.get("name") or path.name or "需求文档")
            else:
                continue
        except Exception as e:  # 单个引用失败不影响整体
            logger.warning("[case-review] 解析参考资料失败 %r: %r", m, e)
            continue
        if not content:
            continue
        blocks.append({
            "label": label,
            "content": content[:_REVIEW_CONTEXT_MAX_CHARS],
            "truncated": len(content) > _REVIEW_CONTEXT_MAX_CHARS,
        })
    return blocks


class CaseReviewAnalyzeBody(BaseModel):
    project: str
    llm: LLMSettings
    question: str = ""  # 用户附加说明（评审重点等）
    mentions: Optional[list[dict]] = None
    task_id: Optional[str] = None  # bug单#22：任务中心 id


class CaseReviewApplyBody(BaseModel):
    project: str
    llm: LLMSettings
    title: str = "用例评审优化"
    items: list[dict] = Field(default_factory=list)  # 评审问题条目（analyze 返回的 problems，允许用户编辑）
    task_id: Optional[str] = None  # bug单#22


_KIND_LABELS = {"case_review": "用例评审", "case_review_apply": "生成优化/补充用例"}


def _track(body, kind: str) -> str:
    """任务中心埋点（bug单#22）：登记任务，失败不阻断业务。"""
    try:
        from backend.services import task_registry
        tid = body.task_id or f"srv_{kind}_{datetime.now(timezone.utc).timestamp():.0f}"
        question = getattr(body, "question", "") or getattr(body, "title", "")
        task_registry.register(tid, body.project, kind, _KIND_LABELS.get(kind, kind), question=question)
        return tid
    except Exception:  # noqa: BLE001
        return ""


def _track_finish(tid: str, status: str = "done", message: str = "") -> None:
    if not tid:
        return
    try:
        from backend.services import task_registry
        task_registry.finish(tid, status=status, message=message)
    except Exception:  # noqa: BLE001
        pass


@router.post("/analyze")
def analyze(body: CaseReviewAnalyzeBody):
    tid = _track(body, "case_review")
    cases, sources = _collect_cases(body.project, body.mentions or [])
    context_blocks = _collect_context(body.project, body.mentions or [])
    if not cases:
        _track_finish(tid, "failed", "未引用到可评审的用例")
        raise HTTPException(400, "未在消息中引用到可评审的用例（请选择/引用测试用例：历史用例 或 输出-测试用例）")
    truncated = False
    if len(cases) > MAX_REVIEW_CASES:
        cases = cases[:MAX_REVIEW_CASES]
        truncated = True

    cfg = LLMConfig(body.llm.base_url, body.llm.api_key, body.llm.model)
    # bug单#12验收②（方案A）：分批评审——每批 ~40 条独立调用，结果合并为问题清单
    chunks = [cases[i:i + REVIEW_CHUNK_SIZE] for i in range(0, len(cases), REVIEW_CHUNK_SIZE)]
    ctx_txt = ""
    if context_blocks:
        ctx_txt = "\n\n".join(
            f"--- 参考资料：{b['label']} ---\n{b['content']}{'（已截断）' if b['truncated'] else ''}"
            for b in context_blocks[:4]
        )
    user_suffix = ""
    if body.question:
        user_suffix = f"\n===== 用户评审要求 =====\n{body.question}\n===== END =====\n"

    summaries: list[str] = []
    problems: list[dict] = []
    failed_chunks = 0
    for ci, chunk in enumerate(chunks, 1):
        # 分批进度回报任务中心（失败不阻断业务）
        try:
            from backend.services import task_registry
            task_registry.update(tid, progress=round(100 * (ci - 1) / len(chunks)),
                                 message=f"评审第 {ci}/{len(chunks)} 批")
        except Exception:  # noqa: BLE001
            pass
        # 用例序号使用全局编号，保证跨批次可追溯
        case_list = [_case_brief(c, (ci - 1) * REVIEW_CHUNK_SIZE + j + 1) for j, c in enumerate(chunk)]
        user = (
            f"本次为分批评审：第 {ci}/{len(chunks)} 批，共 {len(cases)} 条用例。"
            f"本批 {len(chunk)} 条。\n"
            f"===== 用例清单（本批） =====\n{json.dumps(case_list, ensure_ascii=False, indent=2)}\n"
            f"===== END ====="
        )
        if ctx_txt:
            user += f"\n\n===== 评审参考资料（需求文档/XMind，用于理解用例背景）=====\n{ctx_txt}\n===== END ====="
        user += user_suffix
        user += "\n\n请找出本批用例的问题并输出问题清单 JSON。"
        try:
            raw = chat(
                messages=[
                    {"role": "system", "content": REVIEW_ANALYZE_PROMPT},
                    {"role": "user", "content": user},
                ],
                cfg=cfg,
                temperature=0.15,
                json_mode=True,
            )
        except Exception as e:
            logger.exception("[case-review] analyze LLM failed (chunk %s/%s)", ci, len(chunks))
            failed_chunks += 1
            continue

        data = try_parse_json(raw)
        if not isinstance(data, dict):
            failed_chunks += 1
            continue
        if data.get("summary"):
            summaries.append(str(data["summary"]))
        for p in (data.get("problems") or []):
            if not isinstance(p, dict):
                continue
            ptype = str(p.get("type") or "optimize").lower()
            if ptype not in ("optimize", "supplement"):
                ptype = "optimize"
            names = [str(n) for n in (p.get("case_names") or []) if str(n).strip()]
            problems.append({
                "type": ptype,
                "case_names": names[:5],
                "description": str(p.get("description") or ""),
                "suggestion": str(p.get("suggestion") or ""),
            })

    if not problems and not summaries:
        _track_finish(tid, "failed", "AI 评审未产出结果")
        raise HTTPException(500, "AI 评审调用失败或未产出结果，请重试")

    # 按用例名把相关原用例 brief 挂到问题上，供生成阶段参考
    by_name: dict[str, dict] = {}
    for c in cases:
        nm = str(c.get("name") or c.get("title") or "").strip()
        if nm:
            by_name.setdefault(nm, c)
    out_problems: list[dict] = []
    for k, p in enumerate(problems, 1):
        related = []
        for nm in p["case_names"]:
            c = by_name.get(nm)
            if c is None:
                # 名称可能被截断/微调，退化为包含匹配
                hits = [v for key, v in by_name.items() if nm in key or key in nm][:1]
                c = hits[0] if hits else None
            if c is not None and len(related) < 3:
                gi = cases.index(c) + 1 if c in cases else 0
                related.append(_case_brief(c, gi))
        out_problems.append({**p, "p_index": k, "related_cases": related})

    _track_finish(tid, "done", f"评审完成，发现 {len(out_problems)} 个问题" if out_problems else "评审完成")
    return {
        "summary": "；".join(summaries)[:600],
        "problems": out_problems,
        "sources": sources,
        "case_count": len(cases),
        "chunk_count": len(chunks),
        "failed_chunks": failed_chunks,
        "truncated": truncated,
    }


@router.post("/apply")
def apply(body: CaseReviewApplyBody):
    """按用户确认/编辑后的问题条目生成优化/补充用例。

    bug单#12验收②：结果写入**独立补充用例文件**，不与原用例文件合并。
    """
    tid = _track(body, "case_review_apply")
    todo = [it for it in (body.items or []) if str(it.get("type")) in ("optimize", "supplement")]
    if not todo:
        _track_finish(tid, "failed", "没有勾选需要处理的问题")
        raise HTTPException(400, "没有勾选需要优化或补充的问题")
    cfg = LLMConfig(body.llm.base_url, body.llm.api_key, body.llm.model)

    all_cases: list[dict] = []
    gen_todo = todo[:60]
    for gi, it in enumerate(gen_todo, 1):
        try:
            from backend.services import task_registry
            task_registry.update(tid, progress=round(100 * (gi - 1) / len(gen_todo)),
                                 message=f"生成第 {gi}/{len(gen_todo)} 条")
        except Exception:  # noqa: BLE001
            pass
        related = [c for c in (it.get("related_cases") or []) if isinstance(c, dict)]
        related_txt = (
            json.dumps(related, ensure_ascii=False, indent=2)
            if related else "（无相关原用例引用）"
        )
        user = (
            f"===== 相关原用例（参考，可沿用其合理内容） =====\n{related_txt}\n"
            f"===== 处理方式 =====\n{'优化该用例' if it.get('type') == 'optimize' else '补充新用例'}\n"
            f"===== 评审发现的问题 =====\n{it.get('description') or '（无）'}\n"
            f"===== 优化/补充建议（含用户修改，必须遵守）=====\n{it.get('suggestion') or ''}\n"
            "\n请只输出解决该问题的优化/补充用例 JSON。"
        )
        try:
            raw = chat(
                messages=[
                    {"role": "system", "content": REVIEW_APPLY_PROMPT},
                    {"role": "user", "content": user},
                ],
                cfg=cfg,
                temperature=0.2,
                json_mode=True,
            )
        except Exception as e:
            logger.exception("[case-review] apply LLM failed (p_index=%s)", it.get("p_index"))
            continue
        data = try_parse_json(raw)
        if isinstance(data, dict) and isinstance(data.get("cases"), list):
            all_cases.extend(c for c in data["cases"] if isinstance(c, dict))
        elif isinstance(data, list):
            all_cases.extend(c for c in data if isinstance(c, dict))

    if not all_cases:
        _track_finish(tid, "failed", "AI 未能生成用例")
        raise HTTPException(500, "AI 未能生成用例，请重试或调整评审意见")

    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    title = (body.title or "用例评审优化").strip()[:40]
    fname = f"用例评审_{ts}.json"
    payload = {"unit_id": "case_review", "unit_name": title, "cases": all_cases}
    content = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    output_service.write_output(body.project, "testcase", fname, content,
                                mime="application/json")
    # 本地保留副本（与批量生成一致，便于导出等文件系统操作）
    try:
        from backend.core.project import project_manager

        out_dir = project_manager.out_testcase_dir(body.project)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / fname).write_bytes(content)
    except Exception:
        pass

    _track_finish(tid, "done", f"已生成 {len(all_cases)} 条优化/补充用例")
    return {
        "output_file": fname,
        "case_count": len(all_cases),
        "cases": all_cases,
    }
