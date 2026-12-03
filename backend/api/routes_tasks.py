"""任务中心聚合接口（bug单#22）：GET /api/tasks 统一返回所有 AI 任务进度。

聚合来源：
- task_registry：单次生成 / 用例评审 / 批次前置步骤 / 批次 SSE 的实时登记；
- 批次 manifest：运行中（无注册器条目 → 视为中断）或最近完成的批次；
- 五阶段分析 / AI 记忆构建：各自的 progress tracker（仅运行/暂停态）。

前端浮窗（应用内 GlobalProgress + 画中画 TaskFloat）统一从这里拉取，
跨页面 / 跨标签页 / 换浏览器打开都能看到。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter

from backend.services import batch_service, task_registry

logger = logging.getLogger(__name__)

router = APIRouter()

# 批次完成态在聚合结果里保留的时长（与注册器完成态 TTL 一致）
BATCH_FINISHED_TTL = 600


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None


def _iter_projects(explicit: Optional[str]) -> list[str]:
    if explicit:
        return [explicit]
    from backend.core.project import project_manager
    try:
        return sorted(d.name for d in project_manager.root_docs.glob("*") if d.is_dir())
    except Exception:  # noqa: BLE001 — 目录不存在等，聚合失败不该炸接口
        return []


def _legacy_and_memory_tasks(projects: list[str]) -> list[dict]:
    out: list[dict] = []
    for name in projects:
        # 五阶段分析（legacy_analyzer.progress_tracker）
        try:
            from backend.agents.legacy_analyzer.progress_tracker import controller_manager
            controller = controller_manager.get(name)
            if controller is not None:
                p = controller.get_progress()
                if p.get("status") in ("running", "paused"):
                    elapsed = float(p.get("elapsed_seconds") or 0)
                    out.append({
                        "task_id": f"legacy:{name}",
                        "project": name,
                        "kind": "legacy_analysis",
                        "label": "五阶段分析",
                        "question": "",
                        "status": "running" if p.get("status") == "running" else "paused",
                        "message": p.get("message") or "",
                        "total": None, "done": None, "failed": None, "current": None,
                        "progress": p.get("progress_percent"),
                        "started_at": max(0.0, datetime.now(timezone.utc).timestamp() - elapsed),
                        "ended_at": None,
                        "source": "legacy",
                    })
        except Exception:  # noqa: BLE001
            logger.debug("[tasks] legacy progress read failed", exc_info=True)
        # AI 记忆构建（memory_progress_tracker）
        try:
            from backend.agents.memory_progress_tracker import controller_manager as mm
            controller = mm.get(name)
            if controller is not None:
                p = controller.to_dict()
                if p.get("status") in ("running", "paused"):
                    elapsed = float(p.get("elapsed_seconds") or 0)
                    out.append({
                        "task_id": f"memory:{name}",
                        "project": name,
                        "kind": "memory_build",
                        "label": "构建 AI 记忆",
                        "question": "",
                        "status": "running" if p.get("status") == "running" else "paused",
                        "message": p.get("message") or "",
                        "total": None, "done": None, "failed": None, "current": None,
                        "progress": p.get("progress_percent"),
                        "started_at": max(0.0, datetime.now(timezone.utc).timestamp() - elapsed),
                        "ended_at": None,
                        "source": "memory",
                    })
        except Exception:  # noqa: BLE001
            logger.debug("[tasks] memory progress read failed", exc_info=True)
    return out


def _batch_tasks(projects: list[str], registry_tasks: list[dict]) -> list[dict]:
    live_ids = {t["task_id"] for t in registry_tasks}
    now = datetime.now(timezone.utc)
    out: list[dict] = []
    for name in projects:
        for b in batch_service.list_batches(name):
            if not b.get("batch_id"):
                continue
            task_id = f"batch:{b['batch_id']}"
            if task_id in live_ids:
                continue  # SSE 正在跑，注册器数据更新鲜，避免重复卡片
            status = b.get("status")
            if status == "running":
                # manifest 仍是 running 但没有活跃 SSE → 中断（连接断开或服务重启）
                out.append({
                    "task_id": task_id, "project": b.get("project"), "kind": b.get("kind"),
                    "label": "批量生成", "question": b.get("question") or "",
                    "status": "interrupted",
                    "message": "页面关闭或连接断开，可在 AI 对话中继续生成",
                    "total": b.get("unit_count"), "done": b.get("unit_done"),
                    "failed": b.get("unit_failed"), "current": None,
                    "progress": None,
                    "started_at": _ts(b.get("created_at")),
                    "ended_at": None, "source": "batch",
                })
                continue
            # 最近完成的批次也返回（跨标签页可见完成状态），过期的不再返回
            upd = _parse_iso(b.get("updated_at"))
            if upd is None or (now - upd) > timedelta(seconds=BATCH_FINISHED_TTL):
                continue
            out.append({
                "task_id": task_id, "project": b.get("project"), "kind": b.get("kind"),
                "label": "批量生成", "question": b.get("question") or "",
                "status": status,
                "message": "",
                "total": b.get("unit_count"), "done": b.get("unit_done"),
                "failed": b.get("unit_failed"), "current": None,
                "progress": (
                    round(100 * ((b.get("unit_done") or 0) + (b.get("unit_failed") or 0))
                          / b["unit_count"]) if b.get("unit_count") else None
                ),
                "started_at": _ts(b.get("created_at")),
                "ended_at": _ts(b.get("updated_at")), "source": "batch",
            })
    return out


def _ts(ts: Optional[str]) -> Optional[float]:
    dt = _parse_iso(ts)
    return dt.timestamp() if dt else None


@router.get("/tasks")
def list_all_tasks(project: Optional[str] = None):
    """聚合所有 AI 任务进度。project 缺省 = 全部项目（画中画浮窗用）。"""
    registry_tasks = task_registry.list_tasks(project)
    projects = _iter_projects(project)
    items = registry_tasks + _batch_tasks(projects, registry_tasks) + _legacy_and_memory_tasks(projects)
    return {"tasks": items}


@router.post("/tasks/clear")
def clear_finished_tasks():
    """一键清理历史任务（bug单#26）：清空注册器中所有非运行中任务，返回清理数量。

    批次 manifest 历史不受影响（结果页仍可查看）；前端同时以水位线隐藏
    当前已结束任务，进行中/暂停任务不受影响。
    """
    cleared = task_registry.clear_finished()
    logger.info("[tasks] clear finished tasks: %s cleared", cleared)
    return {"cleared": cleared}
