"""任务注册器（bug单#22）：所有 AI 相关任务的服务端进度登记。

动机：
- 批量生成进度写在 manifest.json，五阶段分析 / 记忆构建有各自 progress tracker；
  单次生成（/query、/query/stream）、用例评审、批次前置步骤此前没有服务端状态，
  切页 / 换标签页 / 画中画浮窗都看不到。
- 本模块提供进程内统一登记：AI 接口开始时 register，结束时 finish，
  客户端断连时 interrupt。GET /api/tasks 聚合注册器 + 批次 manifest + 两个
  tracker 进度，供前端浮窗（应用内 / 画中画）统一拉取。

完成态任务保留 FINISHED_TTL 秒（前端轮询确认结果后过期清理）；运行中任务超过
STALE_SECONDS 无更新视为中断（防呆）。
"""
from __future__ import annotations

import threading
import time
from typing import Optional

FINISHED_TTL = 600       # 完成态保留 10 分钟
STALE_SECONDS = 1800     # 运行中任务 30 分钟无更新视为中断

_tasks: dict[str, dict] = {}
_lock = threading.Lock()

# 更新时允许写入的字段
_MUTABLE = ("message", "progress", "total", "done", "failed", "current", "question")


def register(task_id: str, project: str, kind: str, label: str,
             question: str = "", total: Optional[int] = None) -> dict:
    """登记一个新任务。task_id 由调用方指定（前端传或按约定生成），重复登记视为覆盖。"""
    prune()
    task = {
        "task_id": task_id,
        "project": project,
        "kind": kind,
        "label": label,
        "question": question,
        "status": "running",
        "message": "",
        "total": total,
        "done": 0,
        "failed": 0,
        "current": None,
        "progress": None,
        "started_at": time.time(),
        "ended_at": None,
        "source": "registry",
    }
    with _lock:
        _tasks[task_id] = task
    return dict(task)


def update(task_id: str, **fields) -> None:
    if not fields:
        return
    with _lock:
        task = _tasks.get(task_id)
        if task is None or task["status"] != "running":
            return
        for k in _MUTABLE:
            if k in fields:
                task[k] = fields[k]
        task["_last_update"] = time.time()


def finish(task_id: str, status: str = "done", message: str = "") -> None:
    """结束任务。status: done | failed | partial | cancelled。"""
    with _lock:
        task = _tasks.get(task_id)
        if task is None or task["status"] != "running":
            return
        task["status"] = status
        if message:
            task["message"] = message
        task["ended_at"] = time.time()


def interrupt(task_id: str, message: str = "连接中断，任务已停止") -> None:
    finish(task_id, status="interrupted", message=message)


def fail(task_id: str, message: str = "") -> None:
    finish(task_id, status="failed", message=message)


def get(task_id: str) -> Optional[dict]:
    with _lock:
        task = _tasks.get(task_id)
        return dict(task) if task else None


def clear_finished() -> int:
    """清空所有非运行中任务（bug单#26 一键清理）。返回清理数量。"""
    with _lock:
        dead = [tid for tid, t in _tasks.items() if t["status"] != "running"]
        for tid in dead:
            _tasks.pop(tid, None)
        return len(dead)


def prune() -> None:
    """过期清理：完成态超 TTL 删除；运行中超过 STALE_SECONDS 无更新标记中断。"""
    now = time.time()
    with _lock:
        dead = []
        for tid, t in _tasks.items():
            if t["status"] == "running":
                last = t.get("_last_update") or t["started_at"]
                if now - last > STALE_SECONDS:
                    t["status"] = "interrupted"
                    t["message"] = "任务长时间无进展，已标记中断"
                    t["ended_at"] = now
            elif t["status"] != "running" and t["ended_at"]:
                if now - t["ended_at"] > FINISHED_TTL:
                    dead.append(tid)
        for tid in dead:
            _tasks.pop(tid, None)


def list_tasks(project: Optional[str] = None) -> list[dict]:
    """快照：按开始时间倒序返回。"""
    prune()
    with _lock:
        items = [dict(t) for t in _tasks.values()]
    if project:
        items = [t for t in items if t.get("project") == project]
    items.sort(key=lambda t: t.get("started_at") or 0, reverse=True)
    for t in items:
        t.pop("_last_update", None)
    return items
