"""对话助手 API — /api/atp/chat

增强版测试助手：
1. 与 CaseMind 共享 LLM Token 授权体系
2. 内置平台知识库，用户可询问任何平台功能相关的问题
3. 支持意图路由：知识问答 / 数据查询 / 操作执行 / 回归推荐 / 失败诊断
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Query, Request

from backend.db import get_db, Repository
from backend.aitestpilot.db_executor import get_runner
from ._helpers import _uid, _now

router = APIRouter()

# ---- 平台知识库加载 ----

_KNOWLEDGE_PROMPT_PATH = Path(__file__).resolve().parents[3] / "prompts" / "aitestpilot" / "chat_assistant.yaml"

_knowledge_cache: dict | None = None


def _load_knowledge() -> dict:
    """加载平台知识库（带缓存）。"""
    global _knowledge_cache
    if _knowledge_cache is not None:
        return _knowledge_cache
    try:
        import yaml
        if _KNOWLEDGE_PROMPT_PATH.exists():
            with open(_KNOWLEDGE_PROMPT_PATH, "r", encoding="utf-8") as f:
                _knowledge_cache = yaml.safe_load(f)
                return _knowledge_cache
    except Exception:
        pass
    _knowledge_cache = {}
    return _knowledge_cache


def _get_system_prompt() -> str:
    """获取系统提示词。"""
    kb = _load_knowledge()
    return kb.get("system_prompt", "") if kb else ""


def _get_knowledge_categories() -> list[dict]:
    """获取知识分类列表。"""
    kb = _load_knowledge()
    return kb.get("knowledge_categories", []) if kb else []


# ---- 知识匹配 ----

def _match_knowledge_category(message: str) -> tuple[dict | None, int, int]:
    """根据用户消息匹配知识分类。

    返回 (category, matched_count, total_keywords)。
    matched_count=0 表示无匹配。
    """
    categories = _get_knowledge_categories()
    msg_lower = message.lower()

    best_match = None
    best_score = 0
    best_total = 0

    for cat in categories:
        keywords = cat.get("keywords", [])
        score = sum(1 for kw in keywords if kw.lower() in msg_lower)
        if score > best_score:
            best_score = score
            best_match = cat
            best_total = len(keywords)

    return (best_match, best_score, best_total) if best_score >= 1 else (None, 0, 0)


def _chat_has_any(text: str, keywords: list[str]) -> bool:
    return any(kw in text for kw in keywords)


def _chat_result(intent: str, reply: str, references: list[dict],
                 confirmation: dict | None = None) -> dict:
    return {
        "intent": intent, "reply": reply, "references": references,
        "requires_confirmation": confirmation is not None,
        "confirmation": confirmation,
        "tool_log": {
            "intent": intent, "reference_count": len(references),
            "requires_confirmation": confirmation is not None,
            "write_intent": intent in ("run_cases", "draft_cases"),
            "write_executed": intent in ("run_cases_confirmed", "draft_cases_confirmed"),
        },
    }


def _chat_ref(ref_type: str, ref_id: str, title: str, summary: str, href: str) -> dict:
    return {"type": ref_type, "id": ref_id, "title": title, "summary": summary, "href": href}


# ---- 知识问答 ----

async def _chat_knowledge_qa(message: str, llm_config: dict | None = None) -> dict:
    """平台知识问答 — 使用 LLM + 系统提示词回答用户问题。

    匹配策略：
    - ≥2 个关键词命中 → 完全命中，直接返回预设模板（高置信度）
    - 1 个关键词命中 → 部分命中，将匹配分类作为上下文注入 AI prompt
    - 0 个关键词命中 → 无匹配，使用 AI + 完整知识库回答

    与 CaseMind 共享同一套 LLM Token 授权体系。
    优先使用前端传入的 llm_config（与 CaseMind 同源），
    回退到 ATP Settings 表、环境变量或 config.py 默认值。
    """
    cat, matched_count, _total = _match_knowledge_category(message)

    # 完全命中（≥2 个关键词）：高置信度，直接返回模板
    if cat and matched_count >= 2 and cat.get("answer_template"):
        return _chat_result(
            "knowledge_qa",
            cat["answer_template"],
            [],
        )

    # 部分命中（1 个关键词）：构建上下文提示，让 AI 思考后回答
    context_hint = ""
    if cat and matched_count == 1:
        template = cat.get("answer_template", "")
        context_hint = (
            f"\n\n[参考知识] 用户可能关注「{cat['name']}」功能。"
            f"相关知识：{template[:500] if template else '暂无'}"
        )

    # 使用 LLM 回答（部分命中 + 无匹配统一走这里）
    try:
        from backend.core.llm import chat_completion, get_llm_config

        llm = llm_config or {}
        cfg = await get_llm_config(
            api_key=llm.get("api_key"),
            base_url=llm.get("base_url"),
            model=llm.get("model"),
        )
        system_prompt = _get_system_prompt()

        if not cfg.api_key:
            return _chat_local_fallback(message)

        prompt = (
            f"用户问题：{message}{context_hint}\n\n"
            "请根据你的平台知识，用中文给出专业、简洁的回答。"
            "如果问题涉及具体操作，请给出步骤。"
            "如果用户的问题超出平台功能范围，请诚实说明。回答控制在 200 字以内。"
        )

        resp = await chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            model=cfg.model,
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            temperature=0.3,
        )
        return _chat_result("knowledge_qa", resp.strip(), [])
    except Exception:
        return _chat_local_fallback(message)


def _chat_local_fallback(message: str) -> dict:
    """本地 fallback — 当 LLM 不可用时使用。"""
    msg = message.lower()
    if "需求" in msg or "requirement" in msg:
        return _chat_result("knowledge_qa",
            "当前项目有多个需求文档，请在需求管理页面查看详情。你可以上传 PRD/Markdown 文档，点击「AI 解析」自动提取功能点和测试点。", [])
    elif "用例" in msg or "case" in msg:
        return _chat_result("knowledge_qa",
            "已生成若干测试用例，可在用例管理页面查看和审核。选择需求后点击「AI 生成用例」，审核通过后可生成 Playwright 脚本。", [])
    elif "执行" in msg or "run" in msg:
        return _chat_result("knowledge_qa",
            "测试执行任务可在执行管理页面创建和查看。支持 Smoke 模式（快速）和 Full 模式（深度），创建后可实时查看 SSE 进度推送。", [])
    elif "bug" in msg or "缺陷" in msg:
        return _chat_result("knowledge_qa",
            "Bug 记录可在 Bug 管理页面查看和跟踪。系统会自动为失败用例生成 Bug 草稿（含 AI 诊断和置信度），支持聚类视图。", [])
    elif "报告" in msg or "report" in msg:
        return _chat_result("knowledge_qa",
            "执行报告在报告中心页面查看，包含通过率、风险项和覆盖盲区分析。支持 HTML 和 PDF 两种格式。", [])
    elif "自愈" in msg or "选择器" in msg or "失效" in msg:
        return _chat_result("knowledge_qa",
            "用例自愈引擎（M1）可在页面 DOM 结构变化时自动修复选择器。开启方式：设置 → 开启 enable_aitestpilot → 开启 enable_atp_self_healing。", [])
    elif "风险" in msg or "risk" in msg:
        return _chat_result("knowledge_qa",
            "风险驱动测试（M7）自动计算每个用例的风险评分（0-100分）。高风险用例（≥80）每次变更必须执行。开启方式：设置 → 开启 enable_atp_risk_driven。", [])
    elif "ci" in msg or "cd" in msg or "github" in msg or "gitlab" in msg:
        return _chat_result("knowledge_qa",
            "CI/CD 集成（M8）支持 GitHub Actions 和 GitLab CI。PR 提交后自动分析变更影响并执行相关用例。开启方式：设置 → 开启 enable_atp_ci_integration。", [])
    elif "api" in msg or "webhook" in msg or "接口" in msg:
        return _chat_result("knowledge_qa",
            "API 开放平台（M4）提供 7 个核心 API 端点，支持 API Key 认证和 Webhook 回调。在设置页创建 API Key 后即可调用 /api/v1/* 端点。", [])
    elif "聚类" in msg or "cluster" in msg:
        return _chat_result("knowledge_qa",
            "Bug 智能聚类（M3）将分散的 Bug 按根因自动归类，从 5 个维度分析：错误信息、模块、时间、步骤模式、AI 语义。开启方式：设置 → 开启 enable_atp_bug_clustering。", [])
    elif "回放" in msg or "录像" in msg or "分享" in msg:
        return _chat_result("knowledge_qa",
            "会话回放（M5）录制每次执行的完整过程（视频+Trace+DOM+HAR）。失败时可一键生成分享链接给开发。开启方式：设置 → 开启 enable_atp_session_replay。", [])
    elif "根因" in msg or "诊断" in msg:
        return _chat_result("knowledge_qa",
            "智能根因分析（M6）从多维度推理失败原因，分为 5 类：代码缺陷、环境问题、数据问题、脚本问题、偶发不稳定。开启方式：设置 → 开启 enable_atp_root_cause。", [])
    elif "开关" in msg or "flag" in msg or "开启" in msg or "启用" in msg:
        return _chat_result("knowledge_qa",
            "AITestPilot 的高级功能通过 Feature Flag 控制。进入「设置」页面，找到「AITestPilot 实验性功能」分组，先开启总开关 enable_aitestpilot，再开启需要的子功能开关。", [])
    else:
        return _chat_result("knowledge_qa",
            "我是测试助手，可以帮你了解平台功能、查询测试数据、执行测试操作。\n\n"
            "你可以问我：\n"
            "• 「如何开始一个测试项目？」\n"
            "• 「什么是风险驱动测试？」\n"
            "• 「如何接入 CI/CD？」\n"
            "• 「用例执行失败了怎么办？」\n"
            "• 「执行已审核用例」— 直接创建执行任务\n"
            "• 「分析失败原因」— 诊断最近失败\n"
            "• 「推荐回归用例」— 智能推荐回归范围\n\n"
            "请告诉我你需要什么帮助？", [])


# ---- 数据查询 ----

async def _chat_query_requirements(db, project_id: str) -> dict:
    """需求统一在 CaseMind 侧：这里只回报 ATP 自己的自动化用例概览。"""
    repo = Repository("test_cases", db)
    rows = [c for c in await repo.list(project_id=project_id)
            if (getattr(c, "case_type", "") or "").upper() in ("WEB", "API")]
    web = sum(1 for c in rows if (getattr(c, "case_type", "") or "").upper() == "WEB")
    api = sum(1 for c in rows if (getattr(c, "case_type", "") or "").upper() == "API")
    return _chat_result(
        "query_requirements",
        f"需求与文档统一在 CaseMind 的「目录管理 / AI 用例库」查看与维护。"
        f"ATP 侧现有 WebUI 用例 {web} 条、API 用例 {api} 条。",
        [])


async def _chat_query_cases(db, project_id: str) -> dict:
    repo = Repository("test_cases", db)
    rows = await repo.list(project_id=project_id)
    rows = sorted(rows, key=lambda r: getattr(r, "updated_at", ""), reverse=True)[:5]
    refs = [_chat_ref("case", r.id, r.title,
                      f"{r.priority} · {r.review_status} · {r.automation_status}",
                      "cases")
            for r in rows]
    return _chat_result("query_cases",
        f"找到 {len(refs)} 条最近用例，建议优先处理有执行步骤的用例（可调试与批量执行）。", refs)


async def _chat_query_runs(db, project_id: str) -> dict:
    repo = Repository("test_runs", db)
    rows = await repo.list(project_id=project_id)
    rows = sorted(rows, key=lambda r: getattr(r, "created_at", ""), reverse=True)[:5]
    refs = [_chat_ref("run", r.id, r.name,
                      f"状态 {r.status}，通过率 {json.loads(r.summary_json or '{}').get('pass_rate', 0)}%",
                      "runs")
            for r in rows]
    active = len([r for r in rows if r.status in ("QUEUED", "RUNNING")])
    return _chat_result("query_runs",
        f"最近有 {len(refs)} 个执行任务，其中 {active} 个仍在排队或执行中。", refs)


async def _chat_query_bugs(db, project_id: str) -> dict:
    repo = Repository("bugs", db)
    rows = await repo.list(project_id=project_id)
    rows = sorted(rows, key=lambda r: getattr(r, "created_at", ""), reverse=True)[:5]
    refs = [_chat_ref("bug", r.id, r.title,
                      f"{r.severity} · {r.status} · AI 置信度 {getattr(r, 'ai_confidence', 75)}%",
                      "bugs")
            for r in rows]
    blocker = len([r for r in rows if getattr(r, "severity", "") in ("BLOCKER", "CRITICAL") and r.status != "CLOSED"])
    return _chat_result("query_bugs",
        f"当前汇总到 {len(refs)} 个最近 Bug 草稿，其中 {blocker} 个属于阻塞或严重风险。", refs)


async def _chat_query_reports(db, project_id: str) -> dict:
    repo = Repository("reports", db)
    rows = await repo.list(project_id=project_id)
    rows = sorted(rows, key=lambda r: getattr(r, "created_at", ""), reverse=True)[:5]
    refs = [_chat_ref("report", r.id, r.summary[:80],
                      f"通过率 {json.loads(r.metrics_json or '{}').get('pass_rate', 0)}%",
                      "reports")
            for r in rows]
    return _chat_result("query_reports",
        "已汇总最近质量报告，可查看趋势、风险项、覆盖盲区和导出文件。", refs)


# ---- 智能操作 ----

async def _chat_recommend_regression(db, project_id: str) -> dict:
    """回归推荐 — 多因子评分算法。"""
    case_repo = Repository("test_cases", db)
    bug_repo = Repository("bugs", db)
    cases = await case_repo.list(project_id=project_id)
    bugs = await bug_repo.list(project_id=project_id)
    failed_case_ids = set()
    for bug in bugs:
        related = json.loads(getattr(bug, "related_case_ids_json", "[]") or "[]")
        for cid in related:
            failed_case_ids.add(cid)

    recs = []
    for tc in cases:
        priority_weight = {"P0": 40, "P1": 25, "P2": 15, "P3": 5}.get(getattr(tc, "priority", "P2"), 10)
        failure_weight = 35 if tc.id in failed_case_ids else 0
        hit_count = getattr(tc, "hit_count", 0) or 0
        golden_weight = 15 if hit_count >= 3 else 0
        history_weight = min(hit_count * 2, 10)
        score = priority_weight + failure_weight + golden_weight + history_weight
        reasons = []
        if priority_weight: reasons.append(f"优先级贡献 {priority_weight}")
        if failure_weight: reasons.append("存在历史失败或关联 Bug")
        if golden_weight: reasons.append("命中高频资产")
        if history_weight: reasons.append(f"执行命中贡献 {history_weight}")
        recs.append({
            "case_id": tc.id, "title": tc.title, "score": score,
            "reason": "；".join(reasons) if reasons else "基础回归候选",
            "estimated_seconds": 12 + 4 * 3,
        })
    recs = sorted(recs, key=lambda x: x["score"], reverse=True)[:5]
    refs = [_chat_ref("case", str(r["case_id"]), str(r["title"]),
                      f"推荐分 {r['score']}：{r['reason']}", "regression") for r in recs]
    return _chat_result("recommend_regression",
        f"已基于优先级、历史失败和执行命中推荐 {len(refs)} 条回归用例。", refs)


async def _chat_diagnose_failures(db, project_id: str) -> dict:
    run_repo = Repository("test_runs", db)
    result_repo = Repository("test_results", db)
    case_repo = Repository("test_cases", db)
    runs = await run_repo.list(project_id=project_id)
    runs = sorted(runs, key=lambda r: getattr(r, "created_at", ""), reverse=True)
    target_run = next((r for r in runs if r.status in ("FAILED", "BLOCKED")), None)
    if not target_run:
        return _chat_result("diagnose_failures",
            "最近没有失败或阻塞的执行任务，暂时无需失败诊断。你可以「执行已审核用例」来跑一次测试。", [])

    failed_results = await result_repo.list(run_id=target_run.id)
    failed_results = [r for r in failed_results if r.status in ("FAILED", "BLOCKED")][:5]
    refs = [_chat_ref("run", target_run.id, target_run.name,
                      f"状态 {target_run.status}，失败结果 {len(failed_results)} 条", "runs")]
    for fr in failed_results:
        try:
            tc = await case_repo.get(fr.case_id)
            if tc:
                diagnosis = json.loads(getattr(fr, "ai_diagnosis_json", "{}") or "{}")
                reason = diagnosis.get("root_cause") or getattr(fr, "console_logs", "") or "请查看步骤结果和截图。"
                refs.append(_chat_ref("case", tc.id, tc.title,
                    f"{fr.status}：{reason[:80]}", "runs"))
        except Exception:
            pass

    # 提示开启根因分析
    tip = ""
    try:
        from backend.api.atp_routes._helpers import _load_features
        flags = _load_features()
        if not flags.get("enable_atp_root_cause"):
            tip = "\n\n💡 提示：开启智能根因分析（M6）可获得更深入的多维度失败推理。在设置中开启 enable_atp_root_cause。"
    except Exception:
        pass

    return _chat_result("diagnose_failures",
        f"已定位最近失败任务：{target_run.name}。优先查看失败用例的步骤结果、控制台日志和 AI 诊断。{tip}", refs)


async def _chat_run_confirmation(db, project_id: str, confirm_token: str | None) -> dict:
    """执行已审核用例 — 确认令牌流。"""
    case_repo = Repository("test_cases", db)
    all_cases = await case_repo.list(project_id=project_id)
    ready_cases = [c for c in all_cases
                   if getattr(c, "review_status", "") == "APPROVED"
                   and getattr(c, "automation_status", "") in ("READY", "VERIFIED")]

    token = f"confirm:{project_id}:run_ready_cases"
    if confirm_token != token:
        refs = [_chat_ref("case", c.id, c.title, f"{c.priority} · {c.automation_status}", "cases")
                for c in ready_cases[:5]]
        return _chat_result("run_cases",
            f"这是写操作。当前将影响 {len(ready_cases)} 条已审核可执行用例，请确认后再创建执行任务。",
            refs,
            {"token": token, "message": "确认后将创建并排队执行任务。",
             "impact": {"用例数": len(ready_cases), "操作": "创建执行任务"}})

    if not ready_cases:
        return _chat_result("run_cases_confirmed",
            "已确认，但当前没有已审核且脚本可执行的用例，因此未创建执行任务。"
            "你可以先在用例管理页审核用例并生成脚本。", [])

    run_repo = Repository("test_runs", db)
    run_name = f"Chat 发起执行 {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}"
    run_obj = await run_repo.create({
        "id": _uid(), "project_id": project_id,
        "name": run_name,
        "case_ids_json": json.dumps([c.id for c in ready_cases]),
        "env_json": "{}",
        "status": "QUEUED", "created_at": _now(),
    })
    get_runner().enqueue(run_obj.id)
    return _chat_result("run_cases_confirmed",
        f"已创建执行任务：{run_obj.name}，共 {len(ready_cases)} 条用例，状态为 QUEUED。"
        f"可在执行管理页查看实时进度。",
        [_chat_ref("run", run_obj.id, run_obj.name, f"状态 QUEUED，用例 {len(ready_cases)} 条", "runs")])


async def _chat_draft_cases(db, project_id: str, confirm_token: str | None) -> dict:
    """生成用例草稿 —— 已随需求管理下线停用。

    AI 不再自由生成「功能用例」：ATP 只承载录制/编排出的 WebUI 用例与结构化
    API 用例。需要新用例请到「WebUI 用例」页录制，或在「API 用例」页按契约生成。
    """
    return _chat_result(
        "draft_cases",
        "用例草稿生成已下线：需求管理统一在 CaseMind 侧，ATP 只承载可执行的 "
        "WebUI 用例（录制）与 API 用例（契约/手工）。请到「WebUI 用例」页录制，"
        "或在「API 用例」页的接口文档里生成请求用例。",
        [])


# ---- 意图路由 ----

async def _route_chat_intent(db, body) -> dict:
    """意图路由 — 知识问答 + 数据查询 + 操作执行。"""
    message = body.get("message", "").strip()
    project_id = body.get("project_id", "")
    confirm_token = body.get("confirm_token")
    llm_config = body.get("llm")  # 前端传入的 LLM 配置（与 CaseMind 同源）

    # 确认令牌处理
    if confirm_token:
        if ":run_ready_cases" in confirm_token:
            return await _chat_run_confirmation(db, project_id, confirm_token)
        if ":draft_cases:" in confirm_token:
            return await _chat_draft_cases(db, project_id, confirm_token)
        return _chat_result("ask_followup", "这个确认令牌已失效或不属于当前项目，请重新发起操作。", [])

    text = message.lower()

    # ---- 操作意图（优先级最高）----
    if _chat_has_any(text, ["执行已审核", "执行用例", "跑一下", "run cases", "start run"]):
        return await _chat_run_confirmation(db, project_id, None)
    if _chat_has_any(text, ["生成用例", "补用例", "创建用例", "草稿用例", "case draft"]):
        return await _chat_draft_cases(db, project_id, None)

    # ---- 数据查询意图 ----
    if _chat_has_any(text, ["失败分析", "失败诊断", "诊断失败", "为什么失败", "failure analysis"]):
        return await _chat_diagnose_failures(db, project_id)
    if _chat_has_any(text, ["执行记录", "执行结果", "运行记录", "任务进度", "runs", "executions"]):
        return await _chat_query_runs(db, project_id)
    if _chat_has_any(text, ["回归", "推荐", "recommend"]):
        return await _chat_recommend_regression(db, project_id)
    if _chat_has_any(text, ["失败", "bug", "缺陷", "风险"]):
        return await _chat_query_bugs(db, project_id)
    if _chat_has_any(text, ["报告", "质量"]):
        return await _chat_query_reports(db, project_id)
    if _chat_has_any(text, ["需求", "功能点"]):
        return await _chat_query_requirements(db, project_id)
    if _chat_has_any(text, ["用例", "case", "脚本"]):
        return await _chat_query_cases(db, project_id)

    # ---- 知识问答（默认）----
    # 所有其他问题都走知识问答通道，包括平台功能、操作指南、概念解释等
    return await _chat_knowledge_qa(message, llm_config)


# ---- API 端点 ----

@router.post("/chat")
async def chat(req: Request):
    """AI-powered 测试助手 — 支持知识问答、数据查询、操作执行。

    与 CaseMind 共享 LLM Token 授权体系，内置平台知识库。
    用户可询问任何平台功能、操作流程、最佳实践相关的问题。

    请求体：
        {
            "project_id": "项目ID",
            "message": "用户消息",
            "confirm_token": null  // 可选，确认令牌
        }
    """
    body = await req.json()
    async for db in get_db():
        chat_repo = Repository("chat_messages", db)

        # 保存用户消息
        await chat_repo.create({
            "id": _uid(), "project_id": body.get("project_id", ""),
            "role": "user", "message": body.get("message", ""),
            "intent": "", "created_at": _now(),
        })

        # 意图路由
        result = await _route_chat_intent(db, body)

        # 保存助手回复
        await chat_repo.create({
            "id": _uid(), "project_id": body.get("project_id", ""),
            "role": "assistant", "message": result.get("reply", ""),
            "intent": result.get("intent", "query"),
            "references_json": json.dumps(result.get("references", []), ensure_ascii=False),
            "confirmation_json": json.dumps(result.get("confirmation"), ensure_ascii=False) if result.get("confirmation") else None,
            "created_at": _now(),
        })
        return result


@router.get("/chat/history")
async def chat_history(project_id: str = Query(...), req: Request = None):
    """获取对话历史。"""
    async for db in get_db():
        repo = Repository("chat_messages", db)
        rows = await repo.list(project_id=project_id)
        return [{
            "id": r.id, "role": r.role, "message": r.message,
            "intent": r.intent, "created_at": r.created_at,
            "references": json.loads(r.references_json or "[]"),
        } for r in rows[-50:]]