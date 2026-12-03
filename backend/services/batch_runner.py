"""Batch runner — execute units of a batch and stream progress events.

Events yielded by `run_batch`:
  {"event": "batch_started", "batch_id": ..., "total": N}
  {"event": "unit_started",  "unit_id": ..., "name": ..., "index": i, "total": N}
  {"event": "unit_done",     "unit_id": ..., "name": ..., "case_count": M, "node_count": K}
  {"event": "unit_failed",   "unit_id": ..., "name": ..., "error": "..."}
  {"event": "batch_done",    "batch_id": ..., "status": "done|partial|failed"}

Designed to be plugged into FastAPI StreamingResponse / EventSource.
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Iterator, Optional

from backend.agents.case_gen.unit_generator import (
    UnitGenResult, UnitTestcaseGenerator, UnitXMindGenerator,
)
from backend.core.llm import LLMConfig
from backend.core.project import project_manager
from backend.schemas.batch import BatchManifest, BatchUnit
from backend.services import batch_service
from backend.services.memory_version_service import read_current


logger = logging.getLogger(__name__)


def _memory_prompt(project: str) -> str:
    return read_current(project)[1]


def _write_unit_output(manifest: BatchManifest, unit: BatchUnit, result: UnitGenResult) -> str:
    """Write per-unit output to DB (artifact_store) + batch_dir, return filename.

    P4: K8s 无 PVC，生成物写入 MySQL generated_artifacts 表。
    本地开发 DB 不可用时 fallback 到文件系统。

    Also writes to the batch_dir subfolder so that batch operations
    (get_unit_content, merge_testcase_to_xlsx, build_batch_zip) can find the
    file.  The batch_dir path is outputs/<kind>/<project>/<batch_name>/<fname>.
    """
    from backend.core.project import project_manager
    from backend.services import output_service

    fname = batch_service.unit_filename(unit, manifest.kind, batch=manifest)
    if manifest.kind == "testcase":
        payload = {
            "unit_id": unit.unit_id,
            "unit_name": unit.name,
            "cases": result.cases or [],
        }
        content = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        output_service.write_output(manifest.project, manifest.kind, fname, content,
                                     mime="application/json")
    else:
        content = (result.output or "").encode("utf-8")
        output_service.write_output(manifest.project, manifest.kind, fname, content,
                                     mime="text/plain; charset=utf-8")

    # Also write to batch_dir so batch operations can find the file.
    # batch_dir = outputs/<testcases|xmind>/<project>/<batch_name>/
    batch_dir = project_manager.batch_dir(manifest.project, manifest.kind, manifest.batch_name)
    batch_dir.mkdir(parents=True, exist_ok=True)
    (batch_dir / fname).write_bytes(content)

    return fname


def _run_one_unit(
    manifest: BatchManifest,
    unit: BatchUnit,
    llm_cfg: LLMConfig,
    retrieved_ctx: str,
    ref_text: str,
    memory_prompt: str,
    target_cases: int,
) -> UnitGenResult:
    outline = (getattr(manifest, "outline", "") or "").strip()
    if manifest.kind == "testcase":
        agent = UnitTestcaseGenerator(project=manifest.project)
        return agent.run(
            unit, manifest.question, llm_cfg,
            retrieved_ctx=retrieved_ctx, ref_text=ref_text,
            memory_prompt=memory_prompt, target_cases=target_cases,
            outline=outline,
        )
    agent = UnitXMindGenerator(project=manifest.project)
    return agent.run(
        unit, manifest.question, llm_cfg,
        retrieved_ctx=retrieved_ctx, ref_text=ref_text,
        memory_prompt=memory_prompt,
        outline=outline,
    )


def _finish_unit_event(manifest: BatchManifest, u: BatchUnit, result: UnitGenResult) -> dict:
    """落盘单元结果 + 更新 manifest，返回 unit_done / unit_failed 事件。

    事件带顶层 status 字段，前端无需再从嵌套对象取补丁。
    """
    if not result.success:
        batch_service.update_unit(
            manifest, u.unit_id,
            status="failed",
            error=result.error,
            llm_calls=result.llm_calls,
            duration_ms=result.duration_ms,
        )
        batch_service.recompute_batch_status(manifest)
        batch_service.save_manifest(manifest)
        return {
            "event": "unit_failed",
            "unit_id": u.unit_id, "name": u.name,
            "status": "failed",
            "error": result.error or "未知错误",
        }
    try:
        fname = _write_unit_output(manifest, u, result)
    except Exception as e:
        logger.exception("[batch_runner] 写盘失败 unit=%s", u.unit_id)
        batch_service.update_unit(
            manifest, u.unit_id,
            status="failed",
            error=f"写盘失败：{e!r}",
            llm_calls=result.llm_calls,
            duration_ms=result.duration_ms,
        )
        batch_service.recompute_batch_status(manifest)
        batch_service.save_manifest(manifest)
        return {
            "event": "unit_failed",
            "unit_id": u.unit_id, "name": u.name,
            "status": "failed",
            "error": f"写盘失败：{e!r}",
        }
    case_count = len(result.cases or []) if manifest.kind == "testcase" else 0
    node_count = result.node_count if manifest.kind == "xmind" else 0
    batch_service.update_unit(
        manifest, u.unit_id,
        status="done",
        output_file=fname,
        error=None,
        llm_calls=result.llm_calls,
        duration_ms=result.duration_ms,
        case_count=case_count,
        node_count=node_count,
    )
    batch_service.recompute_batch_status(manifest)
    batch_service.save_manifest(manifest)
    return {
        "event": "unit_done",
        "unit_id": u.unit_id, "name": u.name,
        "status": "done",
        "output_file": fname,
        "case_count": case_count,
        "node_count": node_count,
    }


def run_batch(
    manifest: BatchManifest,
    llm_cfg: LLMConfig,
    *,
    retrieved_ctx: str = "",
    ref_text: str = "",
    target_cases_per_unit: int = 50,
    only_pending: bool = True,
) -> Iterator[dict]:
    """Run all (or only pending/failed) units in `manifest`. Streams progress.

    Persists manifest after each unit so a crash leaves recoverable state.
    每个单元真正开始执行前才标记 running 并推送 unit_started（串行模式下
    保证"完成一条再开始下一条"的状态顺序正确）。
    """
    units_to_run: list[BatchUnit] = []
    for u in manifest.units:
        if only_pending and u.status == "done":
            continue
        units_to_run.append(u)

    total = len(units_to_run)
    yield {"event": "batch_started", "batch_id": manifest.batch_id, "total": total}

    if total == 0:
        batch_service.recompute_batch_status(manifest)
        batch_service.save_manifest(manifest)
        yield {"event": "batch_done", "batch_id": manifest.batch_id, "status": manifest.status, "manifest": manifest.model_dump()}
        return

    memory_prompt = _memory_prompt(manifest.project)
    max_parallel = max(1, manifest.max_parallel)

    def _exec(u: BatchUnit) -> tuple[BatchUnit, UnitGenResult]:
        return u, _run_one_unit(
            manifest, u, llm_cfg, retrieved_ctx, ref_text,
            memory_prompt, target_cases_per_unit,
        )

    completed = 0
    if max_parallel == 1:
        # 串行：开始一条 → 推送 started → 执行 → 完成后推送结果
        for u in units_to_run:
            batch_service.update_unit(manifest, u.unit_id, status="running", error=None)
            batch_service.recompute_batch_status(manifest)
            batch_service.save_manifest(manifest)
            yield {
                "event": "unit_started",
                "unit_id": u.unit_id, "name": u.name,
                "index": completed + 1, "total": total,
            }
            completed += 1
            result = _run_one_unit(
                manifest, u, llm_cfg, retrieved_ctx, ref_text,
                memory_prompt, target_cases_per_unit,
            )
            yield _finish_unit_event(manifest, u, result)
    else:
        # 并行：提交即全部标记 running 并推送 started；完成后按提交顺序推送结果
        pool = ThreadPoolExecutor(max_workers=max_parallel)
        futures = [pool.submit(_exec, u) for u in units_to_run]
        for i, u in enumerate(units_to_run):
            batch_service.update_unit(manifest, u.unit_id, status="running", error=None)
            yield {
                "event": "unit_started",
                "unit_id": u.unit_id, "name": u.name,
                "index": i + 1, "total": total,
            }
        batch_service.recompute_batch_status(manifest)
        batch_service.save_manifest(manifest)
        for f in futures:
            u, result = f.result()
            completed += 1
            yield _finish_unit_event(manifest, u, result)

    batch_service.recompute_batch_status(manifest)
    batch_service.save_manifest(manifest)
    yield {"event": "batch_done", "batch_id": manifest.batch_id, "status": manifest.status, "manifest": manifest.model_dump()}
