"""Batch generation routes — split → confirm → run (SSE) → download.

Mounted under /api/batch in routes.py.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from backend.agents.case_gen.req_outliner import ReqOutliner
from backend.agents.case_gen.unit_reviewer import UnitReviewer
from backend.agents.case_gen.unit_splitter import UnitSplitter
from backend.agents.query_agent import QueryAgent
from backend.core.llm import LLMConfig
from backend.schemas.batch import BatchKind, BatchManifest, BatchUnit
from backend.services import batch_merge_service, batch_runner, batch_service, query_service


logger = logging.getLogger(__name__)

router = APIRouter()


# ---------- request models ----------

class LLMSettings(BaseModel):
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None


class SplitBody(BaseModel):
    project: str
    question: str
    kind: BatchKind
    llm: LLMSettings
    mentions: Optional[list[dict]] = None
    images: Optional[list[str]] = None
    target_cases_per_unit: int = 50
    # bug单#9: 用户确认后的需求大纲（xmind），作为拆分上下文
    outline: str = ""


class UnitInput(BaseModel):
    unit_id: str
    name: str
    description: str = ""
    estimated_cases: int = 0


class StartBody(BaseModel):
    project: str
    question: str
    kind: BatchKind
    units: list[UnitInput]
    llm: LLMSettings
    mentions: Optional[list[dict]] = None
    images: Optional[list[str]] = None
    max_parallel: int = 1
    outline: str = ""
    review: Optional[dict] = None  # 模块评审结果存档（可选）


class OutlineBody(BaseModel):
    """需求大纲请求（bug单#9.1，仅 xmind）。"""
    project: str
    question: str
    kind: BatchKind
    llm: LLMSettings
    mentions: Optional[list[dict]] = None
    images: Optional[list[str]] = None
    task_id: Optional[str] = None  # bug单#22：任务中心 id


class ReviewUnitsBody(BaseModel):
    """模块评审请求：对拆分草稿做评审。"""
    project: str
    question: str
    kind: BatchKind
    units: list[UnitInput]
    llm: LLMSettings
    mentions: Optional[list[dict]] = None
    images: Optional[list[str]] = None
    outline: str = ""
    extra_notes: str = ""  # 用户补充的评审关注点
    task_id: Optional[str] = None  # bug单#22：任务中心 id


class OptimizeUnitsBody(ReviewUnitsBody):
    """重新优化模块请求：在 review 基础上重新拆分。"""
    review: str = ""  # 用户确认后的评审文本（AI 评审意见 + 用户补充，已序列化）
    target_cases_per_unit: int = 50  # 每个模块目标用例数（与 /split 保持一致）


class RunBody(BaseModel):
    project: str
    batch_id: str
    llm: LLMSettings
    target_cases_per_unit: int = 50
    only_pending: bool = True


# ---------- helpers ----------

def _retrieved_ctx(project: str, question: str, llm_cfg: LLMConfig, top_k: int = 12) -> str:
    """Run the same retrieval QueryAgent uses, return the concatenated PRIMARY
    SOURCES string used for testcase/xmind prompts."""
    try:
        agent = QueryAgent(project)
        retrieved = agent._retrieve(question, top_k)  # noqa: SLF001 — intentional reuse
    except Exception as e:  # noqa: BLE001
        logger.warning("[batch] retrieval failed: %r", e)
        return ""
    if not retrieved:
        return ""
    return "\n\n".join(
        f"[{c.source} #{c.index}] (score={s:.3f})\n{c.text}"
        for c, s in retrieved
    )


def _ref_text(project: str, mentions: list[dict]) -> str:
    blocks = query_service._resolve_all_mentions(project, mentions or [])  # noqa: SLF001
    if not blocks:
        return ""
    from backend.agents.query_agent import _format_references
    return _format_references(blocks)


# ---------- 任务中心埋点（bug单#22）：登记/更新/结束，失败不阻断业务 ----------

_TASK_LABELS = {"testcase": "批量生成用例", "xmind": "批量生成 XMind"}


def _track_register(task_id: str, project: str, kind: str, label: str, question: str = "",
                    total: Optional[int] = None) -> str:
    try:
        from backend.services import task_registry
        tid = task_id or f"srv_{kind}_{uuid.uuid4().hex[:8]}"
        task_registry.register(tid, project, kind, label, question=question, total=total)
        return tid
    except Exception:  # noqa: BLE001
        return ""


def _track_update(tid: str, **fields) -> None:
    if not tid:
        return
    try:
        from backend.services import task_registry
        task_registry.update(tid, **fields)
    except Exception:  # noqa: BLE001
        pass


def _track_finish(tid: str, status: str = "done", message: str = "") -> None:
    if not tid:
        return
    try:
        from backend.services import task_registry
        task_registry.finish(tid, status=status, message=message)
    except Exception:  # noqa: BLE001
        pass


# ---------- endpoints ----------

@router.post("/split")
def split(body: SplitBody):
    cfg = LLMConfig(body.llm.base_url, body.llm.api_key, body.llm.model)
    ref_text = _ref_text(body.project, body.mentions or [])
    ctx = _retrieved_ctx(body.project, body.question, cfg)
    splitter = UnitSplitter(project=body.project)
    draft = splitter.run(
        body.question, body.kind, cfg,
        ref_text=ref_text, retrieved_ctx=ctx,
        target_cases_per_unit=body.target_cases_per_unit,
        outline=body.outline,
    )
    return {
        "question": draft.question,
        "kind": draft.kind,
        "units": [u.model_dump() for u in draft.units],
        "rationale": draft.rationale,
        "fallback": draft.fallback,
    }


@router.post("/req-outline")
def req_outline(body: OutlineBody):
    """需求大纲（bug单#9.1）：AI 分析需求产出大纲，交人工确认。仅 xmind。"""
    tid = _track_register(body.task_id, body.project, "req_outline", "生成需求大纲", question=body.question)
    if body.kind != "xmind":
        _track_finish(tid, "failed", "仅支持 XMind 生成流程")
        raise HTTPException(400, "需求大纲步骤仅支持 XMind 生成流程")
    cfg = LLMConfig(body.llm.base_url, body.llm.api_key, body.llm.model)
    ref_text = _ref_text(body.project, body.mentions or [])
    ctx = _retrieved_ctx(body.project, body.question, cfg)
    outliner = ReqOutliner(project=body.project)
    try:
        outline = outliner.run(body.question, body.kind, cfg, ref_text=ref_text, retrieved_ctx=ctx)
    except Exception as e:
        logger.exception("[batch] req-outline failed")
        _track_finish(tid, "failed", f"需求大纲生成失败: {e}")
        raise HTTPException(500, f"需求大纲生成失败: {e}")
    _track_finish(tid, "done", "需求大纲已生成，待人工确认")
    return {"outline": outline}


@router.post("/review-units")
def review_units(body: ReviewUnitsBody):
    """模块评审（bug单#9.1/9.2）：对拆分草稿输出问题清单与建议。"""
    tid = _track_register(body.task_id, body.project, "review_units", "模块评审", question=body.question)
    if not body.units:
        _track_finish(tid, "failed", "模块列表为空")
        raise HTTPException(400, "units 不能为空")
    cfg = LLMConfig(body.llm.base_url, body.llm.api_key, body.llm.model)
    ref_text = _ref_text(body.project, body.mentions or [])
    ctx = _retrieved_ctx(body.project, body.question, cfg)
    reviewer = UnitReviewer(project=body.project)
    review = reviewer.run(
        body.question, body.kind,
        [BatchUnit(**u.model_dump()) for u in body.units],
        cfg,
        ref_text=ref_text, retrieved_ctx=ctx,
        outline=body.outline, extra_notes=body.extra_notes,
    )
    _track_finish(tid, "done", "模块评审完成")
    return {"review": review.model_dump()}


@router.post("/optimize-units")
def optimize_units(body: OptimizeUnitsBody):
    """重新优化模块（bug单#9）：按评审意见重新给出模块划分，返回与 /split 同构的草稿。"""
    tid = _track_register(body.task_id, body.project, "optimize_units", "重新优化模块", question=body.question)
    if not body.units:
        _track_finish(tid, "failed", "模块列表为空")
        raise HTTPException(400, "units 不能为空")
    cfg = LLMConfig(body.llm.base_url, body.llm.api_key, body.llm.model)
    ref_text = _ref_text(body.project, body.mentions or [])
    ctx = _retrieved_ctx(body.project, body.question, cfg)
    splitter = UnitSplitter(project=body.project)
    draft = splitter.run(
        body.question, body.kind, cfg,
        ref_text=ref_text, retrieved_ctx=ctx,
        target_cases_per_unit=body.target_cases_per_unit,
        outline=body.outline,
        review_text=body.review,
        previous_units=[BatchUnit(**u.model_dump()) for u in body.units],
    )
    _track_finish(tid, "done", "模块已重新优化，待人工确认")
    return {
        "question": draft.question,
        "kind": draft.kind,
        "units": [u.model_dump() for u in draft.units],
        "rationale": draft.rationale,
        "fallback": draft.fallback,
        "optimized": True,
    }


@router.post("/start")
def start(body: StartBody):
    if not body.units:
        raise HTTPException(400, "units 不能为空")
    units = [BatchUnit(**u.model_dump()) for u in body.units]
    manifest = batch_service.create_batch(
        project=body.project,
        kind=body.kind,
        question=body.question,
        units=units,
        mentions=body.mentions or [],
        images=body.images or [],
        max_parallel=body.max_parallel,
        llm_model=body.llm.model,
        llm_base_url=body.llm.base_url,
        outline=body.outline,
        unit_review=body.review or {},
    )
    return {"batch_id": manifest.batch_id, "batch_name": manifest.batch_name,
            "manifest": manifest.model_dump()}


@router.post("/run")
async def run(body: RunBody):
    """SSE stream of batch progress events. Client sends batch_id; we re-load
    manifest, re-resolve retrieval/refs from manifest.mentions, then iterate."""
    try:
        manifest = batch_service.find_manifest_by_id(body.project, body.batch_id)
    except FileNotFoundError:
        raise HTTPException(404, "batch not found")

    cfg = LLMConfig(body.llm.base_url, body.llm.api_key, body.llm.model)
    ref_text = _ref_text(body.project, manifest.mentions or [])
    ctx = _retrieved_ctx(body.project, manifest.question, cfg)

    # 任务中心登记（bug单#22）：id 与本地 taskCenter 一致（batch:<batch_id>），
    # SSE 进行中由注册器提供实时进度；断连标记「已中断」。
    tid = _track_register(
        f"batch:{body.batch_id}", body.project, manifest.kind,
        _TASK_LABELS.get(str(manifest.kind), "批量生成"),
        question=manifest.question or "", total=len(manifest.units),
    )

    def _sse(event: dict) -> str:
        return f"event: {event.get('event','message')}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

    def gen():
        done = 0
        failed = 0
        current = None
        try:
            for evt in batch_runner.run_batch(
                manifest, cfg,
                retrieved_ctx=ctx, ref_text=ref_text,
                target_cases_per_unit=body.target_cases_per_unit,
                only_pending=body.only_pending,
            ):
                ev = str(evt.get("event") or "")
                if ev == "unit_started":
                    current = str(evt.get("name") or "")
                elif ev == "unit_done":
                    done += 1
                    current = None
                elif ev == "unit_failed":
                    failed += 1
                    current = None
                _track_update(
                    tid,
                    current=current, done=done, failed=failed,
                    progress=round(100 * (done + failed) / max(1, len(manifest.units)))
                    if manifest.units else None,
                )
                if ev == "batch_done":
                    status = str(evt.get("status") or "done")
                    msg = {"done": "批量生成完成", "partial": "部分模块失败",
                           "failed": "全部模块失败"}.get(status, "批量生成结束")
                    _track_finish(tid, status, msg)
                elif ev == "error":
                    _track_finish(tid, "failed", str(evt.get("message") or "批量生成出错"))
                yield _sse(evt)
        except GeneratorExit:
            _track_finish(tid, "interrupted", "页面关闭或连接断开，可在 AI 对话中继续生成")
            raise
        except Exception as e:
            logger.exception("[batch] run_batch crashed")
            _track_finish(tid, "failed", str(e))
            yield _sse({"event": "error", "message": str(e)})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/list")
def list_batches(project: str, kind: Optional[str] = None):
    k = None
    if kind:
        if kind not in ("testcase", "xmind"):
            raise HTTPException(400, "kind must be testcase | xmind")
        k = kind  # type: ignore[assignment]
    return {"project": project, "batches": batch_service.list_batches(project, k)}


@router.get("/{batch_id}")
def get_batch(project: str, batch_id: str):
    try:
        m = batch_service.find_manifest_by_id(project, batch_id)
    except FileNotFoundError:
        raise HTTPException(404, "batch not found")
    return m.model_dump()


@router.delete("/{batch_id}")
def delete_batch(project: str, batch_id: str):
    try:
        return batch_service.delete_batch(project, batch_id)
    except FileNotFoundError:
        raise HTTPException(404, "batch not found")


@router.get("/{batch_id}/unit/{unit_id}")
def get_unit_content(project: str, batch_id: str, unit_id: str):
    try:
        m = batch_service.find_manifest_by_id(project, batch_id)
    except FileNotFoundError:
        raise HTTPException(404, "batch not found")
    unit = next((u for u in m.units if u.unit_id == unit_id), None)
    if not unit:
        raise HTTPException(404, "unit not found")
    if not unit.output_file:
        return {"unit": unit.model_dump(), "content": "", "missing": True}
    from backend.core.project import project_manager
    p = project_manager.batch_dir(m.project, m.kind, m.batch_name) / unit.output_file
    if not p.exists():
        return {"unit": unit.model_dump(), "content": "", "missing": True}
    text = p.read_text(encoding="utf-8")
    return {"unit": unit.model_dump(), "content": text, "missing": False}


@router.get("/{batch_id}/download")
def download(project: str, batch_id: str, fmt: str = "merged"):
    """fmt = merged (xlsx or md) | zip | xmind"""
    try:
        m = batch_service.find_manifest_by_id(project, batch_id)
    except FileNotFoundError:
        raise HTTPException(404, "batch not found")
    if fmt == "zip":
        data = batch_merge_service.build_batch_zip(m)
        encoded_name = quote(f"{m.batch_name}.zip")
        return Response(
            content=data,
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            },
        )
    if m.kind == "testcase":
        data = batch_merge_service.merge_testcase_to_xlsx(m)
        encoded_name = quote(f"{m.batch_name}.xlsx")
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            },
        )
    # fmt = xmind：合并后的 Markdown 直接打包为 .xmind（bug单#15）
    if fmt == "xmind":
        from backend.services.xmind_pack_service import markdown_to_xmind_bytes

        data = markdown_to_xmind_bytes(batch_merge_service.merge_xmind_to_md(m),
                                       sheet_title=m.batch_name)
        encoded_name = quote(f"{m.batch_name}.xmind")
        return Response(
            content=data,
            media_type="application/vnd.xmind",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            },
        )
    md = batch_merge_service.merge_xmind_to_md(m)
    encoded_name = quote(f"{m.batch_name}.md")
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
        },
    )
