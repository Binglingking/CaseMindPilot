"""Batch IO — create / load / save / list / delete batches and manifests.

Batch folder layout:
  outputs/<testcases|xmind>/<project>/<batch_name>/
    manifest.json              # BatchManifest dump
    <unit_id>__<unit_name>.json  (testcase)
    <unit_id>__<unit_name>.md    (xmind)
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path
from typing import Optional

from backend.core.project import project_manager
from backend.core.timeutil import utc_compact, utc_iso_z
from backend.schemas.batch import BatchKind, BatchManifest, BatchUnit


MANIFEST_FILENAME = "manifest.json"

_INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _safe_segment(s: str, limit: int = 24) -> str:
    s = (s or "").strip()
    s = _INVALID_FILENAME_CHARS.sub("", s)
    s = s.replace(" ", "_")
    return s[:limit] or "batch"


def _summary_from_question(question: str) -> str:
    q = (question or "").strip().replace("\n", " ")
    return _safe_segment(q, limit=12)


def _atomic_write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def make_batch_name(question: str) -> str:
    return f"{_summary_from_question(question)}_{utc_compact()}"


def _ensure_unique_dir(parent: Path, base_name: str) -> tuple[str, Path]:
    candidate = base_name
    n = 2
    while (parent / candidate).exists():
        candidate = f"{base_name}-{n}"
        n += 1
    d = parent / candidate
    d.mkdir(parents=True, exist_ok=True)
    return candidate, d


def _batch_ts(manifest: Optional[BatchManifest]) -> str:
    """提取批次时间戳（batch_name 尾部的 YYYYMMDD-HHMMSS），用于模块文件名防覆盖。"""
    m = re.search(r"(\d{8}-\d{6})", manifest.batch_name or "")
    if m:
        return m.group(1)
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(str(manifest.created_at or "").replace("Z", "+00:00"))
        return dt.strftime("%Y%m%d-%H%M%S")
    except Exception:
        return (manifest.batch_id or "batch")[-8:]


def unit_filename(unit: BatchUnit, kind: BatchKind,
                  batch: Optional[BatchManifest] = None) -> str:
    """生成单元输出文件名。

    传入 batch 时按「模块名_批次时间戳」命名（AI 用例库扁平列表里
    不同批次的同名模块不会互相覆盖）；不传 batch 时保留旧的
    unit_id__名称 格式（兼容历史调用）。
    """
    ext = ".json" if kind == "testcase" else ".md"
    name = _safe_segment(unit.name, limit=32) or unit.unit_id
    if batch is None:
        return f"{unit.unit_id}__{name}{ext}"
    return f"{name}_{_batch_ts(batch)}{ext}"


def create_batch(
    project: str,
    kind: BatchKind,
    question: str,
    units: list[BatchUnit],
    *,
    mentions: Optional[list[dict]] = None,
    images: Optional[list[str]] = None,
    max_parallel: int = 1,
    llm_model: Optional[str] = None,
    llm_base_url: Optional[str] = None,
    outline: str = "",
    unit_review: Optional[dict] = None,
) -> BatchManifest:
    """Create a new batch on disk: folder + initial manifest. Status = draft."""
    root = project_manager.batch_root(project, kind)
    base = make_batch_name(question)
    batch_name, _bdir = _ensure_unique_dir(root, base)
    batch_id = f"batch_{uuid.uuid4().hex[:12]}"
    now = utc_iso_z()
    manifest = BatchManifest(
        batch_id=batch_id,
        project=project,
        kind=kind,
        question=question,
        batch_name=batch_name,
        created_at=now,
        updated_at=now,
        status="draft",
        max_parallel=max(1, int(max_parallel)),
        units=list(units),
        mentions=mentions or [],
        images=images or [],
        llm_model=llm_model,
        llm_base_url=llm_base_url,
        outline=outline or "",
        unit_review=unit_review or {},
    )
    save_manifest(manifest)
    return manifest


def manifest_path(project: str, kind: BatchKind, batch_name: str) -> Path:
    return project_manager.batch_dir(project, kind, batch_name) / MANIFEST_FILENAME


def save_manifest(manifest: BatchManifest) -> None:
    manifest.updated_at = utc_iso_z()
    p = manifest_path(manifest.project, manifest.kind, manifest.batch_name)
    _atomic_write_json(p, manifest.model_dump())


def load_manifest(project: str, kind: BatchKind, batch_name: str) -> BatchManifest:
    p = manifest_path(project, kind, batch_name)
    if not p.exists():
        raise FileNotFoundError(f"manifest not found: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    return BatchManifest.model_validate(data)


def find_manifest_by_id(project: str, batch_id: str) -> BatchManifest:
    """Search both testcase and xmind roots for a batch by id."""
    for kind in ("testcase", "xmind"):
        root = project_manager.batch_root(project, kind)
        if not root.exists():
            continue
        for sub in root.iterdir():
            if not sub.is_dir():
                continue
            mp = sub / MANIFEST_FILENAME
            if not mp.exists():
                continue
            try:
                data = json.loads(mp.read_text(encoding="utf-8"))
                if data.get("batch_id") == batch_id:
                    return BatchManifest.model_validate(data)
            except Exception:
                continue
    raise FileNotFoundError(f"batch not found: {batch_id}")


def list_batches(project: str, kind: Optional[BatchKind] = None) -> list[dict]:
    """Return summary dicts (no full unit payload) ordered by updated_at desc."""
    kinds: list[BatchKind] = ["testcase", "xmind"] if kind is None else [kind]
    items: list[dict] = []
    for k in kinds:
        root = project_manager.batch_root(project, k)
        if not root.exists():
            continue
        for sub in root.iterdir():
            if not sub.is_dir():
                continue
            mp = sub / MANIFEST_FILENAME
            if not mp.exists():
                continue
            try:
                data = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                continue
            units = data.get("units") or []
            items.append({
                "batch_id": data.get("batch_id"),
                "batch_name": data.get("batch_name"),
                "kind": data.get("kind"),
                "project": data.get("project"),
                "question": data.get("question"),
                "status": data.get("status"),
                "unit_count": len(units),
                "unit_done": sum(1 for u in units if u.get("status") == "done"),
                "unit_failed": sum(1 for u in units if u.get("status") == "failed"),
                "created_at": data.get("created_at"),
                "updated_at": data.get("updated_at"),
                "path": str(sub),
            })
    items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return items


def delete_batch(project: str, batch_id: str) -> dict:
    manifest = find_manifest_by_id(project, batch_id)
    d = project_manager.batch_dir(project, manifest.kind, manifest.batch_name)
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": True, "batch_id": batch_id, "batch_name": manifest.batch_name}


def update_unit(manifest: BatchManifest, unit_id: str, **kwargs) -> Optional[BatchUnit]:
    for i, u in enumerate(manifest.units):
        if u.unit_id == unit_id:
            updated = u.model_copy(update=kwargs)
            manifest.units[i] = updated
            return updated
    return None


def recompute_batch_status(manifest: BatchManifest) -> None:
    if not manifest.units:
        manifest.status = "failed"
        return
    statuses = [u.status for u in manifest.units]
    if any(s == "running" for s in statuses):
        manifest.status = "running"
    elif all(s == "done" for s in statuses):
        manifest.status = "done"
    elif all(s == "failed" for s in statuses):
        manifest.status = "failed"
    elif any(s == "done" for s in statuses) and any(s == "failed" for s in statuses):
        manifest.status = "partial"
    elif any(s == "failed" for s in statuses):
        manifest.status = "partial"
    elif any(s == "pending" for s in statuses):
        manifest.status = "draft" if all(s == "pending" for s in statuses) else "running"
    else:
        manifest.status = "draft"


def cleanup_interrupted_batches(project: Optional[str] = None) -> list[dict]:
    """服务启动时清理僵尸批次（bug单#19）。

    生成由浏览器 SSE 驱动并逐单元落盘：服务重启时仍在 running 的单元已无
    执行方，永远停留在「生成中」。统一标记为 failed（错误注明可继续生成，
    only_pending 重跑会重新执行 failed/pending 单元），并重算批次状态。
    """
    names = [project] if project else [
        d.name for d in project_manager.root_docs.glob("*") if d.is_dir()
    ]
    cleaned: list[dict] = []
    for kind in ("testcase", "xmind"):
        for name in names:
            root = project_manager.batch_root(name, kind)
            if not root.exists():
                continue
            for sub in root.iterdir():
                if not sub.is_dir():
                    continue
                mp = sub / MANIFEST_FILENAME
                if not mp.exists():
                    continue
                try:
                    manifest = load_manifest(name, kind, sub.name)
                except Exception:
                    continue
                if manifest.status != "running" and not any(
                    u.status == "running" for u in manifest.units
                ):
                    continue
                interrupted = 0
                for u in manifest.units:
                    if u.status == "running":
                        update_unit(
                            manifest, u.unit_id, status="failed",
                            error="服务重启，任务已中断；可继续生成补齐",
                        )
                        interrupted += 1
                recompute_batch_status(manifest)
                save_manifest(manifest)
                cleaned.append({
                    "project": name,
                    "kind": kind,
                    "batch_id": manifest.batch_id,
                    "batch_name": manifest.batch_name,
                    "interrupted_units": interrupted,
                })
    return cleaned
