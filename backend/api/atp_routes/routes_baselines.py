"""视觉基线 API — /api/atp/baselines"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from backend.db import get_db, Repository
from ._helpers import _uid, _now

router = APIRouter()

# 基线截图落盘目录（与执行产物同根，便于统一备份/清理）
try:
    from backend.aitestpilot.db_executor import ARTIFACTS_DIR as _ARTIFACTS_DIR
except Exception:  # pragma: no cover - 兜底：独立运行时
    _ARTIFACTS_DIR = Path(__file__).resolve().parents[3] / "outputs" / "aitestpilot"
BASELINE_DIR = _ARTIFACTS_DIR / "baselines"


@router.get("/baselines")
async def list_baselines(case_id: str = Query(None), req: Request = None):
    async for db in get_db():
        repo = Repository("visual_baselines", db)
        rows = await repo.list()
        if case_id:
            rows = [r for r in rows if r.case_id == case_id]
        return [{
            "id": r.id, "case_id": r.case_id, "step_no": r.step_no,
            "image_path": r.image_path, "approved": bool(r.approved),
            "semantic_description": r.semantic_description,
        } for r in rows]


@router.post("/baselines")
async def create_baseline(req: Request):
    body = await req.json()
    async for db in get_db():
        repo = Repository("visual_baselines", db)
        obj = await repo.create({
            "id": _uid(), "case_id": body["case_id"],
            "step_no": body.get("step_no", 1),
            "image_path": body.get("image_path", ""),
            "semantic_description": body.get("semantic_description", ""),
            "version": 1, "approved": 0, "created_at": _now(),
        })
        return {"id": obj.id}


@router.post("/baselines/{baseline_id}/approve")
async def approve_baseline(baseline_id: str, req: Request):
    async for db in get_db():
        repo = Repository("visual_baselines", db)
        await repo.update(baseline_id, {"approved": 1})
        return {"ok": True}


@router.post("/baselines/upload")
async def upload_baseline(
    case_id: str = Form(...),
    step_no: int = Form(1),
    semantic_description: str = Form(""),
    file: UploadFile = File(...),
    req: Request = None,
):
    """上传基线截图（multipart）——此前 create 只能建空 image_path 的占位行（修复清单#9）。"""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(400, f"不支持的图片格式：{ext or '(无扩展名)'}，仅支持 png/jpg/webp")

    BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    stored = BASELINE_DIR / f"{_uid()}{ext}"
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空。")
    stored.write_bytes(content)

    async for db in get_db():
        repo = Repository("visual_baselines", db)
        obj = await repo.create({
            "id": _uid(), "case_id": case_id,
            "step_no": step_no, "image_path": str(stored),
            "semantic_description": semantic_description or "视觉基线",
            "version": 1, "approved": 0, "created_at": _now(),
        })
        return {"id": obj.id, "image_path": str(stored)}


@router.get("/baselines/{baseline_id}/image")
async def get_baseline_image(baseline_id: str, req: Request = None):
    """读取基线截图文件。"""
    async for db in get_db():
        repo = Repository("visual_baselines", db)
        obj = await repo.get(baseline_id)
        if not obj:
            raise HTTPException(404, "Baseline not found")
        image_path = Path(getattr(obj, "image_path", "") or "")
        if not image_path.exists():
            raise HTTPException(404, "基线截图文件不存在（可能未上传或已被清理）")
        return FileResponse(image_path)