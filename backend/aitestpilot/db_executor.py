"""后台执行调度器 — DB 模型版本。

从 ``backend/aitestpilot/executor.py`` 移植，改为使用 async DB session。
管理测试运行的完整生命周期：入队、执行、取消、报告生成。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

from backend.db.engine import async_session_factory
from backend.db.models_atp import (
    TestRun, TestCase, TestResult, Bug, Report, CaseStep,
)
from backend.db.repository import Repository
from backend.aitestpilot.db_worker import DBPlaywrightCaseWorker, WorkerOutcome
from backend.aitestpilot.self_healing import is_selector_error
from backend.aitestpilot.smoke_executor import SmokeModeExecutor, SmokeResult, parse_smoke_spec
from backend.aitestpilot.exec_steps import (
    as_request_steps as _as_request_steps,
    load_exec_steps as _load_case_exec_steps,
    patch_steps_selector as _patch_steps_selector,
    steps_as_descriptions as steps_data_of,
)
from backend.aitestpilot.execution_mode_selector import ExecutionModeSelector, ExecutionContext
from backend.aitestpilot.project_env import config_max_retries, load_project_config, merge_run_env
from backend.aitestpilot.report_utils import report_name

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_DIR = ROOT / "outputs" / "aitestpilot"
REPORT_DIR = ARTIFACTS_DIR / "reports"

log = logging.getLogger("aitestpilot.executor")


def _uid() -> str:
    from uuid import uuid4
    return str(uuid4())


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_env_dict(run: Any) -> dict[str, Any]:
    """从 run 的 env_json 还原执行环境（坏数据回落空 dict）。"""
def _storage_state_path(run_id: str) -> Path:
    """M2-3：run 级登录态文件路径（同 run 内共享，不跨 run 复用）。"""
    return ARTIFACTS_DIR / "runs" / run_id / "storage_state.json"


def _prepare_storage_state(run_id: str) -> Path:
    """清理上一轮可能残留的登录态文件——共享会话只在本 run 内有效。"""
    path = _storage_state_path(run_id)
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def _run_env_dict(run: Any) -> dict[str, Any]:
    """解析 run.env_json；坏数据一律当空 env 处理。"""
    try:
        env = json.loads(run.env_json or "{}")
    except Exception:  # noqa: BLE001 - env 坏了不能挡执行
        env = {}
    return env if isinstance(env, dict) else {}


async def report_run_actions(run_id: str, actions: list[dict[str, Any]]) -> None:
    """Worker 线程把实时页面动作回写进 run.progress_json（执行过程可视化）。

    Worker 在自己的线程/事件循环里跑，必须开独立 session；读-改-写只注入
    ``actions`` 键——executor 主循环在用例边界更新其余进度字段，两边错峰，
    即使偶尔互相覆盖也只是进度条瞬跳一帧，不影响终态。
    任何失败都静默：实时轨迹回写绝不影响执行。
    """
    if not run_id or not actions:
        return
    try:
        async with async_session_factory() as session:
            repo = Repository("test_runs", session)
            run = await repo.get(run_id)
            if not run:
                return
            try:
                progress = json.loads(run.progress_json or "{}")
            except Exception:  # noqa: BLE001
                progress = {}
            if not isinstance(progress, dict):
                progress = {}
            progress["actions"] = actions
            await repo.update(run_id, {"progress_json": json.dumps(progress, ensure_ascii=False)})
    except Exception:  # noqa: BLE001 - 实时回写失败不影响执行
        pass


def _app_prefix() -> str:
    """应用运行时前缀（K8s 部署注入 APP_ROOT_PATH，本地为空串）。

    报告 HTML/PDF 与前端都跑在同一个站点下，拼绝对路径时必须带这个前缀，
    否则 `/artifacts/...` 会被解析到站点根、丢掉前缀而 404。
    """
    import os

    prefix = os.environ.get("APP_ROOT_PATH", "").strip()
    if not prefix:
        return ""
    return "/" + prefix.strip("/")


def _screenshot_url(raw: str) -> str:
    """截图路径 → 报告内可引用的 URL（带应用前缀的绝对路径）。"""
    value = str(raw or "").strip()
    if not value:
        return ""
    if value.startswith(("http://", "https://", "data:", "blob:")):
        return value
    path = value if value.startswith("/") else "/" + value
    # 后端返回形如 /artifacts/runs/...；统一带上应用前缀
    return f"{_app_prefix()}{path}"


def _render_case_steps(result: Any) -> str:
    """渲染单个用例的逐步明细块。

    - WebUI：每步显示动作与状态，失败步附逐步截图缩略图；
    - API：每步显示 method/path/headers/body 原文 + 响应状态码/耗时/响应片段。
    """
    case_id = escape(str(getattr(result, "case_id", ""))[:12])
    status = escape(str(getattr(result, "status", "")))
    duration = getattr(result, "duration_ms", 0)
    try:
        diagnosis = json.loads(getattr(result, "ai_diagnosis_json", "{}") or "{}").get("root_cause", "")
    except Exception:  # noqa: BLE001 - 坏诊断数据不影响报告
        diagnosis = ""
    steps = getattr(result, "step_results", None)
    steps = steps if isinstance(steps, list) else []

    rows: list[str] = []
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            continue
        step_no = step.get("step_no", index)
        action = escape(str(step.get("action") or step.get("method") or ""))
        step_status = escape(str(step.get("status", "")))
        step_ms = step.get("duration_ms", 0)
        parts = [f'<div class="step-row"><span class="name">{step_no}. {action}</span>'
                 f' — <strong>{step_status}</strong> ({step_ms}ms)']
        if step.get("detail"):
            parts.append(f'<div>{escape(str(step["detail"]))}</div>')
        if step.get("error"):
            parts.append(f'<div style="color:#b91c1c">{escape(str(step["error"]))}</div>')

        request_summary = step.get("request_summary")
        if isinstance(request_summary, dict) and request_summary:
            parts.append('<div class="kv">' + escape(
                f"{request_summary.get('method', '')} {request_summary.get('path', '')}\n"
                f"headers: {json.dumps(request_summary.get('headers') or {}, ensure_ascii=False)}\n"
                f"body: {json.dumps(request_summary.get('body'), ensure_ascii=False)}"
            ) + "</div>")
        response_summary = step.get("response_summary")
        if isinstance(response_summary, dict) and response_summary:
            parts.append('<div class="kv">' + escape(
                f"HTTP {response_summary.get('status', '')} ({response_summary.get('duration_ms', 0)}ms)\n"
                f"{str(response_summary.get('body') or '')[:500]}"
            ) + "</div>")

        shot = _screenshot_url(step.get("screenshot"))
        if shot:
            parts.append(f'<img class="step-shot" src="{escape(shot)}" alt="第 {step_no} 步截图" />')
        parts.append("</div>")
        rows.append("".join(parts))

    body = "\n".join(rows) or "<div class='step-row'>没有步骤明细。</div>"
    return (f'<div class="case-step"><h3>用例 {case_id} — {status}</h3>'
            f'<div class="meta">耗时 {duration}ms'
            f'{"；诊断：" + escape(str(diagnosis)) if diagnosis else ""}</div>'
            f"{body}</div>")


def _smoke_actions(step_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Smoke 步骤结果 → 动作轨迹（UI 可视化与 DOM 执行同构展示）。"""
    return [
        {
            "t": int(step.get("step_no") or index),
            "action": "skip" if step.get("status") == "SKIPPED" else "request",
            "detail": str(step.get("detail") or step.get("action") or "")[:160],
        }
        for index, step in enumerate(step_results, start=1)
        if isinstance(step, dict)
    ]


class DBBackgroundRunner:
    """管理 AITestPilot 测试运行的后台执行。

    使用方式：
        runner = DBBackgroundRunner(ARTIFACTS_DIR)
        runner.enqueue(run_id)   # 后台执行
        runner.cancel(run_id)    # 取消执行
    """

    def __init__(self, artifacts_dir: Path | None = None, worker_mode: str = "auto"):
        self.artifacts_dir = artifacts_dir or ARTIFACTS_DIR
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        self.worker = DBPlaywrightCaseWorker(self.artifacts_dir, mode=worker_mode)
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def enqueue(self, run_id: str) -> None:
        """将 run 入队后台执行。非阻塞，立即返回。"""
        task = asyncio.create_task(self._execute_safely(run_id))
        self._tasks[run_id] = task

    def cancel(self, run_id: str) -> None:
        """请求取消执行。设置 DB 标志，Worker 在下一次检查时停止。"""
        task = self._tasks.get(run_id)
        if task and not task.done():
            task.cancel()

    def running_ids(self) -> list[str]:
        return [rid for rid, t in self._tasks.items() if not t.done()]

    async def _execute_safely(self, run_id: str) -> None:
        """Worker 边界兜底 — 异常时写回 run 状态。"""
        await asyncio.sleep(0.2)  # 让前端有时间看到"排队中"状态
        try:
            await self.execute_run(run_id)
        except asyncio.CancelledError:
            await self._mark_run_blocked(run_id, "执行任务已被取消")
        except Exception as error:  # noqa: BLE001
            await self._mark_run_blocked(run_id, f"执行 Worker 异常：{error}")
        finally:
            self._tasks.pop(run_id, None)

    async def _mark_run_blocked(self, run_id: str, message: str) -> None:
        async with async_session_factory() as session:
            repo = Repository("test_runs", session)
            run = await repo.get(run_id)
            if run:
                progress = json.loads(run.progress_json or "{}")
                await repo.update(run_id, {
                    "status": "BLOCKED",
                    "progress_json": json.dumps({
                        "current": progress.get("current", 0),
                        "total": progress.get("total", 0),
                        "percent": progress.get("percent", 0),
                        "message": message,
                    }),
                    "finished_at": _now(),
                })
                # M1-5：异常中断也要结束全局任务，否则浮窗永远停在"运行中"
                self._finish_task(run_id, status="failed", message=message)

    # ---- 主执行流程 ----

    async def execute_run(self, run_id: str) -> None:
        """执行一次完整的测试运行。"""
        async with async_session_factory() as session:
            run_repo = Repository("test_runs", session)
            case_repo = Repository("test_cases", session)
            step_repo = Repository("case_steps", session)
            result_repo = Repository("test_results", session)
            bug_repo = Repository("bugs", session)
            report_repo = Repository("reports", session)

            run = await run_repo.get(run_id)
            if not run:
                return

            # 检查启动前取消
            if getattr(run, "cancel_requested", False) or run.status == "CANCELED":
                await run_repo.update(run_id, {
                    "status": "CANCELED",
                    "finished_at": _now(),
                    "progress_json": json.dumps({
                        "current": 0, "total": 0, "percent": 0,
                        "message": "执行任务已在启动前取消",
                    }),
                })
                self._finish_task(run_id, status="cancelled", message="执行任务已在启动前取消")
                return

            case_ids = json.loads(run.case_ids_json or "[]")
            if not case_ids:
                await run_repo.update(run_id, {
                    "status": "PASSED",
                    "summary_json": json.dumps({"total": 0, "passed": 0, "failed": 0, "pass_rate": 100}),
                    "progress_json": json.dumps({"current": 0, "total": 0, "percent": 100, "message": "无用例可执行"}),
                    "finished_at": _now(),
                })
                self._finish_task(run_id, status="done", message="无用例可执行")
                return

            # ---- M2-1 项目环境注入：表单/chat/CI/v1 所有 run 创建路径在此统一生效 ----
            # 项目配置了 base_url/浏览器/超时/重试等则自动补进 run env；run 显式传的
            # 单次值优先。凭证/登录用例只进 Worker，不落 run.env_json。
            project_config = await load_project_config(session, run.project_id)
            if project_config:
                merged_env = merge_run_env(project_config, _run_env_dict(run))
                run_updates: dict[str, Any] = {
                    "env_json": json.dumps(merged_env, ensure_ascii=False),
                }
                retries = config_max_retries(project_config)
                if retries is not None:
                    run_updates["max_retries"] = retries
                await run_repo.update(run_id, run_updates)

            # ---- M2-3 共享登录会话：登录用例先跑并导出 storage_state，其余 DOM 用例复用 ----
            # 凭证/登录用例是运行时数据：只在此处进入 Worker 参数，绝不写进 run.env_json。
            login_case_id = str((project_config or {}).get("login_case_id") or "")
            credentials = (project_config or {}).get("credentials") or {}
            credentials = credentials if isinstance(credentials, dict) else {}
            # M3-3：Smoke run 级变量上下文。凭证仅留在内存，不写 run.env_json / 结果。
            runtime_env = _run_env_dict(run)
            smoke_variables: dict[str, Any] = dict(runtime_env)
            smoke_variables["base_url"] = runtime_env.get("base_url") or runtime_env.get("baseUrl") or ""
            smoke_variables["BASE_URL"] = smoke_variables["base_url"]
            smoke_variables["credentials"] = dict(credentials)
            for key, value in credentials.items():
                smoke_variables.setdefault(str(key), value)
            storage_state_path = _prepare_storage_state(run_id)
            session_login_enabled = bool(login_case_id) and login_case_id in case_ids
            if login_case_id and not session_login_enabled:
                log.warning(
                    "M2-3 登录用例 %s 不在本次 run 的用例列表中，跳过共享登录会话", login_case_id
                )

            # ---- M7: 风险驱动排序（高风险用例优先执行）----
            if self._is_risk_driven_enabled():
                case_ids = await self._sort_by_risk(case_ids, case_repo)

            # ---- M3-4：依赖拓扑排序 + setup / normal / teardown 阶段 ----
            case_ids, dependency_map, dependency_blocked, phase_map = await self._build_execution_plan(
                case_ids, case_repo
            )

            # 标记为 RUNNING
            await run_repo.update(run_id, {
                "status": "RUNNING",
                "started_at": _now(),
                "progress_json": json.dumps({
                    "current": 0, "total": len(case_ids), "percent": 0,
                    "message": "执行 Worker 已开始处理",
                }),
            })
            # M1-5 任务中心统一：执行进度接入全局任务浮窗（切页/刷新也能看到）
            self._register_task(run, run_id, len(case_ids))

            results: list[Any] = []
            bugs: list[Any] = []
            case_status: dict[str, str] = {}
            setup_failed = False

            for index, case_id in enumerate(case_ids, start=1):
                # 检查取消
                latest_run = await run_repo.get(run_id)
                if latest_run and (getattr(latest_run, "cancel_requested", False) or latest_run.status == "CANCELED"):
                    await run_repo.update(run_id, {
                        "status": "CANCELED",
                        "finished_at": _now(),
                        "progress_json": json.dumps({
                            "current": index - 1, "total": len(case_ids),
                            "percent": round(((index - 1) / len(case_ids)) * 100, 2) if case_ids else 0,
                            "message": "执行任务已取消，后续用例不会继续执行",
                        }),
                    })
                    # M1-5：结束全局任务，避免浮窗停留在运行中
                    self._finish_task(run_id, status="cancelled", message="执行任务已取消")
                    # 生成取消报告
                    await self._generate_cancel_report(session, run, results, bugs)
                    return

                # 获取用例和步骤
                test_case = await case_repo.get(case_id)
                if not test_case:
                    continue

                steps = await step_repo.list(case_id=case_id)
                steps_data = [
                    {"step_no": s.step_no, "action": s.action, "expected": s.expected}
                    for s in steps
                ]

                # 执行步骤是唯一执行源（结构化动作步骤 / 结构化请求），
                # 由用例自身携带；没有执行步骤的用例属“仅人工”，不参与自动化。
                exec_steps, exec_error = _load_case_exec_steps(test_case)
                if not exec_steps:
                    outcome = WorkerOutcome(
                        status="SKIPPED", duration_ms=0,
                        step_results=[{
                            "step_no": 1, "action": test_case.title,
                            "expected_result": "", "status": "SKIPPED",
                            "detail": exec_error or "该用例没有执行步骤（仅人工用例），不参与自动化执行",
                        }],
                        console_logs=exec_error or "无执行步骤",
                        mode="未执行",
                        error=exec_error or "该用例没有执行步骤（仅人工用例），不参与自动化执行",
                    )
                    await self._persist_outcome(
                        session, result_repo, run_id, case_id, test_case, outcome,
                        steps_data=steps_data,
                    )
                    case_status[case_id] = outcome.status
                    results.append(outcome)
                    continue

                # 解析执行模式
                mode = self._resolve_execution_mode(run, test_case, exec_steps)
                phase = phase_map.get(case_id, getattr(test_case, "phase", "normal") or "normal")

                # 更新进度
                mode_label = f"[{mode.upper()}]" if mode != "full" else ""
                await run_repo.update(run_id, {
                    "progress_json": json.dumps({
                        "current": index - 1, "total": len(case_ids),
                        "percent": round(((index - 1) / len(case_ids)) * 100, 2) if case_ids else 0,
                        "message": f"正在执行{mode_label}：{test_case.title}",
                    }),
                })
                # M1-5：同步到全局任务浮窗
                self._update_task(
                    run_id, current=index - 1, total=len(case_ids),
                    message=f"正在执行{mode_label}：{test_case.title}",
                )

                # 执行用例（按模式分发；重试与首跑走同一分发，避免 smoke 失败误用 full worker）
                # 修复清单#14：会话回放录制（视频/Trace/DOM 快照）由设置页开关控制，
                # 此前 flag 零消费、录制无条件进行
                record_session = self._is_enabled("enable_atp_session_replay")
                skip_reason = dependency_blocked.get(case_id, "")
                if not skip_reason and setup_failed:
                    skip_reason = "setup 阶段未通过，后续用例跳过"
                if not skip_reason:
                    for dependency_id in dependency_map.get(case_id, []):
                        dependency_status = case_status.get(dependency_id)
                        if dependency_status != "PASSED":
                            skip_reason = f"依赖用例 {dependency_id} 未通过（{dependency_status or '未执行'}）"
                            break

                async def _dispatch_once() -> WorkerOutcome:
                    if skip_reason:
                        return WorkerOutcome(
                            status="SKIPPED",
                            duration_ms=0,
                            step_results=[{
                                "step_no": item.get("step_no", index),
                                "action": item.get("action", ""),
                                "expected_result": item.get("expected", ""),
                                "status": "SKIPPED",
                                "detail": skip_reason,
                            } for item in steps_data] or [{
                                "step_no": 1,
                                "action": test_case.title,
                                "expected_result": "",
                                "status": "SKIPPED",
                                "detail": skip_reason,
                            }],
                            console_logs=skip_reason,
                            mode="依赖编排",
                            error=skip_reason,
                        )
                    if mode == "smoke":
                        return await self._execute_smoke(
                            run, test_case, exec_steps, variables=smoke_variables
                        )
                    return await asyncio.to_thread(
                        self.worker.execute_steps, run, test_case, exec_steps,
                        record_session=record_session,
                        report_actions=self._action_reporter(run_id),
                        credentials=credentials if case_id == login_case_id else None,
                        storage_state_path=str(storage_state_path),
                        is_login_case=case_id == login_case_id,
                    )

                outcome = await _dispatch_once()
                if mode == "smoke" and outcome.variables:
                    smoke_variables.update(outcome.variables)

                # ---- M1: 自愈引擎集成（仅对真实失败；SKIPPED/未执行无需自愈） ----
                if outcome.status == "FAILED" and mode != "smoke" and self._is_self_healing_enabled():
                    healed = await self._try_self_healing(
                        run=run,
                        test_case=test_case,
                        outcome=outcome,
                        steps_data=steps_data,
                    )
                    if healed:
                        # 自愈成功：用修复后的执行步骤重试
                        outcome = await asyncio.to_thread(
                            self.worker.execute_steps, run, test_case, healed["exec_steps"],
                            record_session=record_session,
                            report_actions=self._action_reporter(run_id),
                            credentials=credentials if case_id == login_case_id else None,
                            storage_state_path=str(storage_state_path),
                            is_login_case=case_id == login_case_id,
                        )
                        outcome.mode = f"自愈重试({outcome.mode})"

                # 失败重试（尊重 max_retries 配置；仅 FAILED 重试——SKIPPED 是确定性不可执行，重试无意义）
                # M2-1 约定：0 = 不重试；不能用 ``or 1`` 把显式 0 误改为一次重试。
                try:
                    max_retries = max(0, int(getattr(run, "max_retries", 1)))
                except (TypeError, ValueError):
                    max_retries = 1
                retry_attempt = 0
                while outcome.status == "FAILED" and retry_attempt < max_retries:
                    retry_attempt += 1
                    retry_outcome = await _dispatch_once()
                    outcome.attempts += 1
                    if retry_outcome.status == "PASSED":
                        outcome = retry_outcome
                    else:
                        # 保留最后一次重试的截图和日志
                        outcome.step_results = retry_outcome.step_results or outcome.step_results
                        outcome.screenshots = retry_outcome.screenshots or outcome.screenshots
                        outcome.trace_url = retry_outcome.trace_url or outcome.trace_url
                        outcome.console_logs = retry_outcome.console_logs or outcome.console_logs

                # AI 诊断
                diagnosis = await self._diagnose_failure(test_case, outcome)

                # 保存结果
                recording = outcome.recording or {}
                # 执行过程可视化：动作轨迹随结果持久化（详情页可回看执行到哪一步）
                visual_payload = {
                    "trace_url": outcome.trace_url,
                    "worker_mode": outcome.mode,
                    "error": outcome.error,
                    "actions": (outcome.actions or [])[-200:],
                }
                result = await result_repo.create({
                    "id": _uid(),
                    "run_id": run_id,
                    "case_id": case_id,
                    "status": outcome.status,
                    "duration_ms": outcome.duration_ms,
                    "step_results": outcome.step_results,
                    "console_logs": f"{outcome.console_logs}；尝试次数：{outcome.attempts}",
                    # 修复清单#14：裸 JSON 列已删，*_json 是唯一存储
                    "screenshots_json": json.dumps(outcome.screenshots),
                    "visual_diff_json": json.dumps(visual_payload, ensure_ascii=False),
                    "ai_diagnosis_json": json.dumps(diagnosis, ensure_ascii=False),
                    # M5: 回放数据
                    "video_url": recording.get("video_url", "") or outcome.video_url,
                    "har_data_json": json.dumps(recording.get("har_data", {}), ensure_ascii=False),
                    "dom_snapshots_json": json.dumps(recording.get("dom_snapshots", []), ensure_ascii=False),
                    "share_token": recording.get("share_token", ""),
                    "created_at": _now(),
                })
                results.append(result)
                case_status[case_id] = outcome.status
                if phase == "setup" and outcome.status != "PASSED":
                    setup_failed = True

                # 更新用例状态（SKIPPED 未真正执行：不改动自动化状态、不计执行次数）
                if outcome.status == "PASSED":
                    new_automation_status = "VERIFIED"
                elif outcome.status == "FAILED":
                    new_automation_status = "FAILED"
                else:
                    new_automation_status = None
                if new_automation_status is not None:
                    current_hit = getattr(test_case, "hit_count", 0) or 0
                    case_updates: dict[str, Any] = {
                        "automation_status": new_automation_status,
                        "hit_count": current_hit + 1,
                        "updated_at": _now(),
                    }
                    # M2-5：执行成功时写入按真实轨迹采集的选择器指纹（空表示无可采集
                    # 元素——此时保留既有指纹，绝不用空值覆盖之前采到的数据）。
                    if outcome.status == "PASSED" and outcome.selector_fingerprints_json:
                        case_updates["selector_fingerprints_json"] = outcome.selector_fingerprints_json
                    await case_repo.update(case_id, case_updates)

                # 自动生成 Bug 草稿
                if outcome.status == "FAILED" and diagnosis.get("category") == "BUG":
                    bug = await bug_repo.create({
                        "id": _uid(),
                        "project_id": run.project_id,
                        "title": f"{test_case.title} 执行失败",
                        "description": diagnosis.get("root_cause", "AI 诊断为潜在产品缺陷"),
                        "severity": "MAJOR",
                        "bug_type": getattr(test_case, "case_type", "FUNCTIONAL"),
                        "related_case_ids": [case_id],
                        "evidence": {"run_id": run_id, "result_id": result.id, "screenshots": outcome.screenshots},
                        "related_case_ids_json": json.dumps([case_id]),
                        "evidence_json": json.dumps({"run_id": run_id, "result_id": result.id, "screenshots": outcome.screenshots}),
                        "status": "OPEN",
                        "ai_confidence": int(diagnosis.get("confidence", 0.75) * 100),
                        "created_at": _now(),
                    })
                    bugs.append(bug)

                    # ---- M4: Webhook 通知 Bug 创建 ----
                    if self._is_webhook_enabled():
                        await self._notify_bug_created(run.project_id, bug)

                # 更新实时进度
                passed_count = sum(1 for r in results if r.status == "PASSED")
                failed_count = sum(1 for r in results if r.status == "FAILED")
                skipped_count = sum(1 for r in results if r.status not in ("PASSED", "FAILED"))
                await run_repo.update(run_id, {
                    "summary_json": json.dumps({
                        "total": len(case_ids),
                        "passed": passed_count,
                        "failed": failed_count,
                        "skipped": skipped_count,
                        "pass_rate": round((passed_count / len(case_ids)) * 100, 2) if case_ids else 0,
                    }),
                    "progress_json": json.dumps({
                        "current": index,
                        "total": len(case_ids),
                        "percent": round((index / len(case_ids)) * 100, 2) if case_ids else 100,
                        "message": f"已完成：{test_case.title}",
                    }),
                })

            # 最终化 run 状态：有失败即 FAILED；无一通过且全部未执行则 BLOCKED（环境问题）；
            # 不再出现「全跳过/零通过却标 PASSED」的假绿
            passed = sum(1 for r in results if r.status == "PASSED")
            failed = sum(1 for r in results if r.status == "FAILED")
            skipped = sum(1 for r in results if r.status not in ("PASSED", "FAILED"))
            total = len(results)
            if failed > 0:
                final_status = "FAILED"
            elif total > 0 and passed == 0:
                final_status = "BLOCKED"
            else:
                final_status = "PASSED"
            final_message = (
                f"执行完成：{passed} 通过 / {failed} 失败 / {skipped} 未执行"
                if total else "执行完成"
            )
            await run_repo.update(run_id, {
                "status": final_status,
                "summary_json": json.dumps({
                    "total": total, "passed": passed, "failed": failed, "skipped": skipped,
                    "pass_rate": round((passed / total) * 100, 2) if total else 0,
                }),
                "progress_json": json.dumps({"current": total, "total": total, "percent": 100, "message": final_message}),
                "finished_at": _now(),
            })
            # M1-5：结束全局任务（BLOCKED 视为失败态，便于浮窗提示环境问题）
            self._finish_task(
                run_id,
                status="failed" if final_status in ("FAILED", "BLOCKED") else "done",
                message=final_message,
            )

            # M4-2：Bug 复验 run 收尾后自动关闭或重开关联 Bug，并写入新证据。
            await self._reconcile_bug_verification(session, run, results)

            # ---- M3: 执行完成后自动触发 Bug 聚类 ----
            if bugs and self._is_bug_clustering_enabled():
                await self._auto_cluster_bugs(run.project_id)

            # ---- M6: 执行完成后自动触发根因分析 ----
            if failed > 0 and self._is_root_cause_enabled():
                await self._auto_analyze_root_cause(run, results)

            # ---- M7: 执行完成后自动更新风险评分 ----
            if self._is_risk_driven_enabled():
                await self._auto_update_risk_scores(run, results)

            # M4-3：报告必须放在聚类/根因/风险更新之后，才能读取它们的最终数据。
            latest_run = await run_repo.get(run_id) or run
            report = await self._generate_report(session, latest_run, results, bugs)

            # ---- M4: Webhook 通知执行完成（M0-2：补传 report，payload 才有 report_url）----
            if self._is_webhook_enabled():
                await self._notify_run_complete(latest_run, report)

    # ---- 辅助方法 ----

    def _is_enabled(self, flag_name: str) -> bool:
        """检查 Feature Flag 是否开启（统一入口，消除重复代码）。

        Args:
            flag_name: 子功能开关名（如 enable_atp_self_healing）

        Returns:
            True 如果 enable_aitestpilot 总开关和子开关都开启
        """
        try:
            from backend.services import feature_store
            flags = feature_store.load_features().model_dump()
            return bool(flags.get("enable_aitestpilot", False) and flags.get(flag_name, False))
        except Exception:
            pass
        return False

    def _is_self_healing_enabled(self) -> bool:
        return self._is_enabled("enable_atp_self_healing")

    def _is_dual_mode_enabled(self) -> bool:
        return self._is_enabled("enable_atp_dual_mode")

    def _is_bug_clustering_enabled(self) -> bool:
        return self._is_enabled("enable_atp_bug_clustering")

    def _is_webhook_enabled(self) -> bool:
        return self._is_enabled("enable_atp_api_platform")

    def _is_root_cause_enabled(self) -> bool:
        return self._is_enabled("enable_atp_root_cause")

    def _is_risk_driven_enabled(self) -> bool:
        return self._is_enabled("enable_atp_risk_driven")

    async def _notify_run_complete(self, run: Any, report: Any = None) -> None:
        """Webhook 通知执行完成。"""
        try:
            from backend.aitestpilot.webhook_notifier import get_notifier
            await get_notifier().notify_run_complete(run.project_id, run, report)
        except Exception:
            pass

    async def _auto_update_risk_scores(self, run: Any, results: list[Any]) -> None:
        """执行完成后自动更新风险评分。"""
        try:
            from backend.aitestpilot.risk_scorer import update_risk_scores_after_run

            case_results = [
                {
                    "case_id": getattr(r, "case_id", ""),
                    "status": getattr(r, "status", ""),
                }
                for r in results
            ]
            await update_risk_scores_after_run(run.project_id, case_results)
        except Exception:
            pass  # 风险评分更新失败不影响主流程

    async def _sort_by_risk(self, case_ids: list[str], case_repo: Any) -> list[str]:
        """按风险评分降序排列用例 ID（高风险优先执行）。"""
        try:
            scored = []
            for cid in case_ids:
                tc = await case_repo.get(cid)
                if tc:
                    score = getattr(tc, "risk_score", 0) or 0
                    scored.append((cid, score))
            scored.sort(key=lambda x: x[1], reverse=True)
            return [cid for cid, _ in scored]
        except Exception:
            return case_ids  # 出问题时保持原顺序

    async def _build_execution_plan(
        self,
        case_ids: list[str],
        case_repo: Any,
    ) -> tuple[list[str], dict[str, list[str]], dict[str, str], dict[str, str]]:
        """M3-4：按依赖拓扑与 phase 编排本次 run。

        返回 ``(顺序, 依赖图, 预先阻塞原因, 阶段图)``。循环或缺失依赖不抛异常，
        主循环会把它们固化成可追溯的 SKIPPED 结果。
        """
        original = list(dict.fromkeys(str(case_id) for case_id in case_ids if case_id))
        index = {case_id: position for position, case_id in enumerate(original)}
        phase_order = {"setup": 0, "normal": 1, "teardown": 2}
        dependency_map: dict[str, list[str]] = {}
        phase_map: dict[str, str] = {}
        blocked: dict[str, str] = {}

        for case_id in original:
            test_case = await case_repo.get(case_id)
            if not test_case:
                blocked[case_id] = "用例不存在"
                dependency_map[case_id] = []
                phase_map[case_id] = "normal"
                continue
            try:
                dependencies = json.loads(getattr(test_case, "depends_on_json", "[]") or "[]")
            except Exception:  # noqa: BLE001
                dependencies = []
            if not isinstance(dependencies, list):
                dependencies = []
            dependency_map[case_id] = list(dict.fromkeys(str(item) for item in dependencies if str(item)))
            phase = str(getattr(test_case, "phase", "normal") or "normal")
            phase_map[case_id] = phase if phase in phase_order else "normal"
            missing = [item for item in dependency_map[case_id] if item not in index]
            if missing:
                blocked[case_id] = f"依赖用例未加入本次运行：{', '.join(missing)}"

        eligible = [case_id for case_id in original if case_id not in blocked]
        incoming = {case_id: 0 for case_id in eligible}
        outgoing = {case_id: [] for case_id in eligible}
        for case_id in eligible:
            for dependency_id in dependency_map.get(case_id, []):
                if dependency_id in incoming:
                    outgoing[dependency_id].append(case_id)
                    incoming[case_id] += 1

        def sort_key(case_id: str) -> tuple[int, int]:
            return phase_order.get(phase_map.get(case_id, "normal"), 1), index[case_id]

        ready = sorted([case_id for case_id, count in incoming.items() if count == 0], key=sort_key)
        ordered: list[str] = []
        while ready:
            current = ready.pop(0)
            ordered.append(current)
            for child in outgoing[current]:
                incoming[child] -= 1
                if incoming[child] == 0:
                    ready.append(child)
            ready.sort(key=sort_key)

        cyclic = [case_id for case_id in eligible if case_id not in ordered]
        if cyclic:
            reason = f"依赖存在循环：{', '.join(sorted(cyclic))}"
            for case_id in cyclic:
                blocked[case_id] = reason

        blocked_order = [case_id for case_id in original if case_id not in ordered]
        return [*ordered, *blocked_order], dependency_map, blocked, phase_map

    async def _reconcile_bug_verification(self, session: Any, run: Any, results: list[Any]) -> None:
        """M4-2：根据复验 run 结果自动关闭或重开 Bug。"""
        if str(getattr(run, "triggered_by", "") or "").lower() != "bug_verify":
            return
        try:
            bug_repo = Repository("bugs", session)
            comment_repo = Repository("bug_comments", session)
            all_bugs = await bug_repo.list(project_id=run.project_id)
            markers = await comment_repo.list(project_id=run.project_id, action="VERIFY_STARTED")
            verified_bug_ids = {
                marker.bug_id for marker in markers
                if str(getattr(run, "id", "")) in str(getattr(marker, "content", ""))
            }
            status_by_case = {getattr(result, "case_id", ""): getattr(result, "status", "") for result in results}
            for bug in all_bugs:
                if bug.id not in verified_bug_ids:
                    continue
                related = getattr(bug, "related_case_ids", None)
                if not isinstance(related, list) or not related:
                    try:
                        related = json.loads(getattr(bug, "related_case_ids_json", "[]") or "[]")
                    except Exception:  # noqa: BLE001
                        related = []
                related = [str(item) for item in related if str(item)]
                case_statuses = {case_id: status_by_case.get(case_id, "SKIPPED") for case_id in related}
                passed = bool(related) and all(status == "PASSED" for status in case_statuses.values())
                evidence = getattr(bug, "evidence", None)
                if not isinstance(evidence, dict) or not evidence:
                    try:
                        evidence = json.loads(getattr(bug, "evidence_json", "{}") or "{}")
                    except Exception:  # noqa: BLE001
                        evidence = {}
                evidence["last_verification"] = {"run_id": run.id, "case_statuses": case_statuses}
                now = _now()
                if passed:
                    updates = {
                        "status": "CLOSED",
                        "verified_run_id": run.id,
                        "resolved_at": getattr(bug, "resolved_at", "") or now,
                        "updated_at": now,
                        "evidence": evidence,
                        "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    }
                    content = f"复验通过，自动关闭 Bug（运行 {run.id}）"
                    action = "VERIFY_PASSED"
                else:
                    updates = {
                        "status": "REOPENED",
                        "verified_run_id": "",
                        "updated_at": now,
                        "evidence": evidence,
                        "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    }
                    content = f"复验未通过，自动重开 Bug（运行 {run.id}）"
                    action = "VERIFY_FAILED"
                updated_bug = await bug_repo.update(bug.id, updates)
                await comment_repo.create({
                    "id": _uid(),
                    "bug_id": bug.id,
                    "project_id": bug.project_id,
                    "author": "系统",
                    "content": content,
                    "action": action,
                    "created_at": now,
                })
                if updated_bug and self._is_webhook_enabled():
                    try:
                        from backend.aitestpilot.webhook_notifier import get_notifier
                        event = "bug.closed" if passed else "bug.reopened"
                        await get_notifier().notify_bug_lifecycle(run.project_id, updated_bug, event)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001 - 复验同步失败不得影响运行结果
            log.exception("M4-2 Bug 复验状态同步失败：run=%s", getattr(run, "id", ""))

    async def _auto_analyze_root_cause(self, run: Any, results: list[Any]) -> None:
        """执行完成后自动触发根因分析。"""
        try:
            from backend.db.engine import async_session_factory
            from backend.db.repository import Repository
            from backend.aitestpilot.root_cause import RootCauseAnalyzer, save_root_cause_report
            from backend.aitestpilot.git_client import GitClient

            failed_results = [r for r in results if getattr(r, "status", "") == "FAILED"]
            if not failed_results:
                return

            async with async_session_factory() as session:
                case_repo = Repository("test_cases", session)
                case_ids = list(set(getattr(r, "case_id", "") for r in failed_results))
                cases = []
                for cid in case_ids:
                    tc = await case_repo.get(cid)
                    if tc:
                        cases.append(tc)

            # 尝试 Git 集成
            git_client = None
            try:
                import os
                repo_path = os.getcwd()
                git_client = GitClient(repo_path)
            except Exception:
                pass

            analyzer = RootCauseAnalyzer(git_client=git_client)
            report = await analyzer.analyze(run, failed_results, cases, use_ai=True)
            await save_root_cause_report(run.id, report)
        except Exception:
            pass  # 根因分析失败不影响主流程

    async def _notify_bug_created(self, project_id: str, bug: Any) -> None:
        """Webhook 通知 Bug 创建。"""
        try:
            from backend.aitestpilot.webhook_notifier import get_notifier
            await get_notifier().notify_bug_created(project_id, bug)
        except Exception:
            pass

    async def _auto_cluster_bugs(self, project_id: str) -> None:
        """执行完成后自动触发 Bug 聚类。"""
        try:
            from backend.db.engine import async_session_factory
            from backend.db.repository import Repository
            from backend.aitestpilot.bug_cluster import BugClusterEngine, save_clusters_to_db

            async with async_session_factory() as session:
                bug_repo = Repository("bugs", session)
                all_bugs = await bug_repo.list(project_id=project_id)
                unclustered = [
                    b for b in all_bugs
                    if not getattr(b, "cluster_id", None)
                ]

            if len(unclustered) >= 2:
                engine = BugClusterEngine()
                clusters = await engine.cluster(project_id, unclustered, use_ai=True)
                if clusters:
                    await save_clusters_to_db(project_id, clusters)
        except Exception:
            pass  # 聚类失败不影响主流程

    def _resolve_execution_mode(
        self,
        run: Any,
        test_case: Any,
        exec_steps: Any = None,
    ) -> str:
        """解析用例的执行模式。

        优先级：
        1. run 级别的 execution_mode 设置（如果非 auto）
        2. 如果双模 Feature Flag 开启，使用智能选择器
        3. 默认 full
        """
        # 获取 run 级别的执行模式
        # 用例自身声明的引擎优先：API 用例的执行步骤是结构化请求规格（JSON），
        # 不能落到 DOM 引擎按 Web 动作解释。
        case_engine = str(getattr(test_case, "execution_engine", "") or "").upper()
        case_type = str(getattr(test_case, "case_type", "") or "").upper()
        if case_engine == "SMOKE" or case_type == "API":
            return "smoke"

        run_mode = getattr(run, "execution_mode", "full") or "full"

        # 如果 run 明确指定了模式（非 auto），直接使用
        if run_mode in ("smoke", "full"):
            return run_mode

        # auto 模式：如果 feature flag 开启，使用智能选择
        if run_mode == "auto" and self._is_dual_mode_enabled():
            selector = ExecutionModeSelector()
            trigger = getattr(run, "triggered_by", "manual") or "manual"
            context = ExecutionContext(trigger=trigger)
            selected = selector.select(test_case, context)

            # 选择 smoke 前验证可执行性：执行步骤里必须含结构化请求
            if selected == "smoke":
                smoke_exec = SmokeModeExecutor(timeout_seconds=10)
                requests = _as_request_steps(exec_steps)
                if requests or smoke_exec.is_eligible(
                        steps_data_of(exec_steps), case_type or "FUNCTIONAL"):
                    return "smoke"
                return "full"

            return selected

        # 默认 full
        return "full"

    # ---- M1-5 任务中心统一：ATP 执行进度进全局任务浮窗 ----
    # 任务 id 加前缀避免与 CaseMind 侧 id 撞车；浮窗/进度条按 project 过滤。
    @staticmethod
    def _task_id(run_id: str) -> str:
        return f"atp-run-{run_id}"

    def _register_task(self, run: Any, run_id: str, total: int) -> None:
        try:
            from backend.services import task_registry

            name = getattr(run, "name", "") or "执行"
            task_registry.register(
                self._task_id(run_id),
                project=getattr(run, "project_id", "") or "",
                kind="atp_run",
                label=f"AI 执行：{name}",
                total=total,
            )
        except Exception:  # noqa: BLE001 - 任务登记失败绝不影响执行
            pass

    def _update_task(self, run_id: str, **fields) -> None:
        try:
            from backend.services import task_registry

            task_registry.update(self._task_id(run_id), **fields)
        except Exception:  # noqa: BLE001
            pass

    def _finish_task(self, run_id: str, status: str = "done", message: str = "") -> None:
        try:
            from backend.services import task_registry

            task_registry.finish(self._task_id(run_id), status=status, message=message)
        except Exception:  # noqa: BLE001
            pass

    def _action_reporter(self, run_id: str):
        """给 Worker 的实时动作回写回调（独立线程 → 独立 session 写 progress_json）。"""
        async def _report(actions: list[dict[str, Any]]) -> None:
            await report_run_actions(run_id, actions)
        return _report

    async def _persist_outcome(
        self,
        session: Any,
        result_repo: Any,
        run_id: str,
        case_id: str,
        test_case: Any,
        outcome: WorkerOutcome,
        steps_data: list[dict[str, Any]] | None = None,
    ) -> Any:
        """保存「未进入真实执行」的结果（仅人工用例 / 依赖跳过）。

        与主链路同口径地落 test_results：步骤状态、诊断、可见性载荷都在，
        详情页能解释清楚「为什么没跑」，而不是留一条空结果。
        """
        diagnosis = await self._diagnose_failure(test_case, outcome)
        visual_payload = {
            "trace_url": outcome.trace_url,
            "worker_mode": outcome.mode,
            "error": outcome.error,
            "actions": (outcome.actions or [])[-200:],
        }
        result = await result_repo.create({
            "id": _uid(),
            "run_id": run_id,
            "case_id": case_id,
            "status": outcome.status,
            "duration_ms": outcome.duration_ms,
            "step_results": outcome.step_results or [
                {"step_no": item.get("step_no"), "action": item.get("action", ""),
                 "expected_result": item.get("expected", ""),
                 "status": outcome.status, "detail": outcome.error}
                for item in (steps_data or [])
            ],
            "console_logs": f"{outcome.console_logs}；尝试次数：{outcome.attempts}",
            "screenshots_json": json.dumps(outcome.screenshots),
            "visual_diff_json": json.dumps(visual_payload, ensure_ascii=False),
            "ai_diagnosis_json": json.dumps(diagnosis, ensure_ascii=False),
            "video_url": outcome.video_url or "",
            "har_data_json": "{}",
            "dom_snapshots_json": "[]",
            "share_token": "",
            "created_at": _now(),
        })
        self._update_task(run_id, message=f"{getattr(test_case, 'title', '')}：{outcome.mode}")
        return result

    async def _execute_smoke(
        self,
        run: Any,
        test_case: Any,
        exec_steps: list[dict[str, Any]],
        variables: dict[str, Any] | None = None,
    ) -> WorkerOutcome:
        """Smoke 模式：执行用例自带的**结构化请求步骤**。"""
        env = self.worker._get_env(run)
        base_url = str(env.get("base_url") or env.get("baseUrl") or "")

        timeout = int(self.worker._script_timeout(env))
        smoke_exec = SmokeModeExecutor(timeout_seconds=max(timeout, 1))
        case_id = getattr(test_case, "id", "")

        steps = [dict(s) for s in _as_request_steps(exec_steps)]
        if not steps:
            return WorkerOutcome(
                status="SKIPPED", duration_ms=0, step_results=[],
                console_logs="", mode="smoke",
                error=("该 API 用例没有结构化请求步骤（仅人工用例），不参与自动化执行"
                       f"（case_id={case_id}）"),
            )

        execute_kwargs: dict[str, Any] = {
            "steps": steps,
            "base_url": base_url,
            "case_title": getattr(test_case, "title", ""),
        }
        # 兼容旧测试替身 / 三方扩展的 execute 签名：无变量上下文时不额外传参数。
        if variables is not None:
            execute_kwargs["variables"] = variables
        smoke_result = await smoke_exec.execute(**execute_kwargs)
        if smoke_result.status == "SKIPPED" and base_url:
            smoke_result.error = (
                "Smoke 模式需要结构化 API 请求步骤：请在用例里保存请求步骤后再执行"
                f"（case_id={case_id}）。"
            )
            smoke_result.console_logs = f"[Smoke Mode] {smoke_result.error}"

        # 转换为 WorkerOutcome 格式
        return WorkerOutcome(
            status=smoke_result.status,
            duration_ms=smoke_result.duration_ms,
            step_results=smoke_result.step_results,
            screenshots=[],
            console_logs=f"[Smoke Mode] {smoke_result.console_logs}",
            mode="smoke",
            error=smoke_result.error,
            attempts=1,
            actions=_smoke_actions(smoke_result.step_results),
            variables=smoke_result.variables,
        )

    async def _try_self_healing(
        self,
        run: Any,
        test_case: Any,
        outcome: WorkerOutcome,
        steps_data: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """对失败用例的**执行步骤**尝试定位器自愈。

        只在错误与选择器相关时触发；自愈只修补内存中的步骤副本（候选回退 + 标记
        待确认），**不改写元素主定位器**，正式变更仍须人工在元素库确认（红线 1）。

        Returns:
            自愈成功时返回 {"exec_steps": [...]}，否则 None。
        """
        error_text = outcome.error or outcome.console_logs or ""
        if not is_selector_error(error_text):
            return False

        try:
            from backend.aitestpilot.selector_fingerprint import (
                fingerprints_from_json,
                fingerprints_to_json,
            )
            from backend.aitestpilot.self_healing import (
                SelfHealingEngine,
                record_healing_event,
                update_fingerprints_in_db,
            )

            # 加载已有指纹
            fps_json = getattr(test_case, "selector_fingerprints_json", "{}") or "{}"
            fingerprints = fingerprints_from_json(fps_json)

            if not fingerprints:
                # 无指纹数据，无法自愈
                return False

            # 从错误信息中提取失效的选择器
            failed_selector = self._extract_failed_selector(error_text)
            if not failed_selector:
                return False

            case_id = getattr(test_case, "id", "")

            # 获取 base_url
            env = self.worker._get_env(run)
            base_url = str(env.get("base_url") or env.get("baseUrl") or "about:blank")

            # 在 Playwright 中执行自愈
            try:
                from playwright.async_api import async_playwright
            except ImportError:
                raise RuntimeError(
                    "Playwright is not installed. Browser-based self-healing is "
                    "disabled in K8s deployment. Set enable_atp_self_healing=false "
                    "in feature flags."
                )

            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()

                try:
                    if base_url and base_url != "about:blank":
                        await page.goto(base_url, timeout=15000, wait_until="domcontentloaded")

                    engine = SelfHealingEngine()
                    healing_outcome = await engine.heal(
                        page=page,
                        fingerprints=fingerprints,
                        failed_selector=failed_selector,
                        case_id=case_id,
                    )
                finally:
                    await browser.close()

            # 记录自愈事件
            await record_healing_event(
                case_id=case_id,
                original_selector=failed_selector,
                healed_selector=healing_outcome.healed_selector,
                strategy=healing_outcome.strategy,
                success=healing_outcome.success,
                ai_reasoning=healing_outcome.ai_reasoning,
            )

            if healing_outcome.success:
                # 更新指纹库：只写候选 + 标记待确认，**不改写主定位器**（红线 1）
                updated_fps = engine.update_fingerprints_after_heal(
                    fingerprints=fingerprints,
                    failed_selector=failed_selector,
                    healed_selector=healing_outcome.healed_selector,
                    strategy=healing_outcome.strategy,
                )
                await update_fingerprints_in_db(
                    case_id=case_id,
                    fingerprints=updated_fps,
                )

                # 运行时修补：只改内存里的执行步骤副本供本次重试使用；
                # **不落库**——定位器的正式变更必须在元素库人工确认（红线 1）。
                if healing_outcome.healed_selector:
                    current, _err = _load_case_exec_steps(test_case)
                    patched = _patch_steps_selector(
                        current, failed_selector, healing_outcome.healed_selector
                    )
                    if patched is not None:
                        return {"exec_steps": patched}

            return None

        except ImportError:
            # Playwright 未安装
            return None
        except Exception:
            return None

    def _extract_failed_selector(self, error_text: str) -> str:
        """从 Playwright 错误信息中提取失效的选择器。

        必须与 M2-5 采集的 ``primary_selector``（脚本原始定位表达式）对得上，否则
        自愈的 ``_find_fingerprint`` 匹配不到指纹、整条链路空转。Playwright 的错误头
        形如 ``Locator.fill: Timeout ...``——这里的方法名（fill/click…）是**动作**而非
        选择器，早期实现把它当成失效选择器，导致自愈永远命中不了真实指纹。
        """
        import re

        # 动作方法名黑名单：出现即说明捕获到的是动作名而非选择器
        action_names = {
            "fill", "click", "dblclick", "type", "press", "check", "uncheck",
            "hover", "tap", "select_option", "set_input_files", "wait_for",
            "wait_for_selector", "wait_for_load_state", "goto", "reload",
            "screenshot", "text_content", "inner_text", "is_visible", "count",
        }

        # 顺序即优先级：先取「实际等待的定位表达式」，再退到各类兜底格式
        patterns = [
            r"waiting for\s+(?:locator\s+)?(.+?)(?:\s*$|\s+\d+)",  # waiting for <expr>
            r"selector\s*[:=]\s*(.+)",       # selector: <expr>
            r"locator\s*[:=]\s*(.+)",        # locator: <expr>
            r"resolve\s+([^\s]+)",           # resolve selector
            r"'(locator\.[^']+)'",           # 'locator.xxx'
            r'"([^"]+)"\s+not found',        # "selector" not found
            r"Error: strict mode violation.*?resolved to \d+ elements.*?locator\s*[.:]\s*([^\s,]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, error_text, re.IGNORECASE)
            if match:
                candidate = match.group(1).strip().strip("'\"")
                if candidate.lower() in action_names:
                    continue
                if candidate:
                    return candidate

        # 尝试从步骤中提取（回退策略）
        return ""

    async def _diagnose_failure(self, test_case: Any, outcome: WorkerOutcome) -> dict[str, Any]:
        """AI 诊断失败原因。"""
        if outcome.status == "PASSED":
            return {"category": "functional", "root_cause": "", "confidence": 0.9}
        if outcome.status == "SKIPPED":
            # 未执行（环境不具备/无脚本），无需 AI 诊断，也不应触发 Bug 起草
            return {"category": "ENVIRONMENT", "root_cause": outcome.error or "未执行：环境不具备", "confidence": 1.0}

        try:
            # model/base_url 不传：由 chat_completion 从 ATP settings 表补齐（用户配置优先）
            from backend.core.llm import chat_completion

            steps_text = json.dumps(outcome.step_results, ensure_ascii=False, indent=2)
            prompt = f"""你是一个测试诊断专家。请分析以下测试失败并给出诊断。

用例标题：{test_case.title}
执行结果：{outcome.status}
控制台日志：{outcome.console_logs[:1000]}
步骤结果：{steps_text}

请返回 JSON：
{{"category": "BUG|ENVIRONMENT|SCRIPT|FLAKY", "root_cause": "根本原因描述", "confidence": 0.0-1.0, "suggestion": "修复建议"}}"""
            resp = await chat_completion(
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
            return json.loads(resp)
        except Exception:
            return {
                "category": "BUG",
                "root_cause": f"执行失败：{outcome.error or outcome.console_logs[:200]}",
                "confidence": 0.6,
                "suggestion": "请人工检查执行截图和日志",
            }

    async def _collect_report_context(self, session: Any, run: Any) -> dict[str, Any]:
        """M4-3：收集报告所需的当前 Bug 生命周期、聚类和根因数据。"""
        bugs = await Repository("bugs", session).list(project_id=run.project_id)
        clusters = await Repository("bug_clusters", session).list(project_id=run.project_id)
        status_distribution: dict[str, int] = {}
        for bug in bugs:
            status = str(getattr(bug, "status", "OPEN") or "OPEN")
            status_distribution[status] = status_distribution.get(status, 0) + 1
        try:
            summary = json.loads(getattr(run, "summary_json", "{}") or "{}")
        except Exception:  # noqa: BLE001
            summary = {}
        root_cause = summary.get("root_cause") if isinstance(summary.get("root_cause"), dict) else {}
        cluster_summaries = [{
            "id": item.id,
            "bug_count": len(json.loads(getattr(item, "bug_ids_json", "[]") or "[]")),
            "severity": getattr(item, "severity", ""),
            "summary": getattr(item, "root_cause_summary", ""),
            "status": getattr(item, "status", ""),
        } for item in clusters]
        return {
            "bugs": bugs,
            "bug_status_distribution": status_distribution,
            "clusters": cluster_summaries,
            "root_cause": root_cause,
        }

    async def _generate_report(
        self,
        session: Any,
        run: Any,
        results: list[Any],
        bugs: list[Any],
    ) -> None:
        """生成 HTML + PDF 报告并写入 DB。返回创建的 Report 对象。"""
        report_repo = Repository("reports", session)
        coverage = await self._compute_coverage(session, run.project_id)
        previous_rate = await self._previous_mapping_rate(session, run.project_id, run.id)
        report_context = await self._collect_report_context(session, run)
        report_bugs = report_context["bugs"]
        status_distribution = report_context["bug_status_distribution"]
        clusters = report_context["clusters"]
        root_cause = report_context["root_cause"]

        metrics = {
            "pass_rate": json.loads(run.summary_json or "{}").get("pass_rate", 0),
            "failed_count": sum(1 for r in results if r.status == "FAILED"),
            "skipped_count": sum(1 for r in results if r.status not in ("PASSED", "FAILED")),
            "bug_count": len(report_bugs),
            "open_bug_count": status_distribution.get("OPEN", 0) + status_distribution.get("REOPENED", 0),
            "closed_bug_count": status_distribution.get("CLOSED", 0),
            "bug_status_distribution": status_distribution,
            "cluster_count": len(clusters),
            "root_cause_category": root_cause.get("category", ""),
            "root_cause_confidence": root_cause.get("confidence", 0),
            "mapping_rate": coverage.get("mapping_rate", 0),
            "avg_duration_ms": round(
                sum(getattr(r, "duration_ms", 0) or 0 for r in results) / max(len(results), 1), 2
            ),
        }

        risk_items: list[str] = []
        coverage_gaps: list[str] = []
        failed_count = metrics["failed_count"]
        if failed_count:
            risk_items.append(f"本次执行存在 {failed_count} 条失败用例，需要复核失败证据。")
        if metrics["open_bug_count"]:
            risk_items.append(f"当前仍有 {metrics['open_bug_count']} 个未关闭 Bug，需要持续跟踪。")
        if clusters:
            risk_items.append(f"当前 Bug 已聚合为 {len(clusters)} 个聚类，可按根因批量处理。")
        if root_cause.get("category"):
            risk_items.append(f"根因分析分类：{root_cause.get('category')}（置信度 {root_cause.get('confidence', 0)}）。")
        if coverage.get("mapping_rate", 0) < 80:
            coverage_gaps.append("需求测试点映射率低于 80%，建议补充用例或确认需求拆解。")
        if metrics["skipped_count"]:
            coverage_gaps.append(f"有 {metrics['skipped_count']} 条用例未实际执行，需排查环境或依赖阻塞。")
        if not results:
            coverage_gaps.append("报告没有关联执行结果，不能作为发布依据。")
        if not risk_items:
            risk_items.append("本次执行未发现高风险失败项。")

        status_text = (
            "通过" if run.status == "PASSED"
            else ("被环境阻塞（未真正执行）" if run.status == "BLOCKED" else "完成（存在失败）")
        )
        summary = f"执行{status_text}，通过率 {metrics['pass_rate']}%"
        risk_assessment = "；".join(risk_items) if risk_items else "无显著风险"

        report_id = _uid()
        html_path = REPORT_DIR / f"{report_id}.html"
        pdf_path = REPORT_DIR / f"{report_id}.pdf"

        html_content = self._render_html(
            run, results, report_bugs, metrics, risk_items, coverage_gaps, coverage, report_context,
        )
        html_path.write_text(html_content, encoding="utf-8")
        # 修复清单#12：PDF 用 fpdf2+中文字体；无字体返回 None 时不落文件、不写 pdf_url
        pdf_bytes = self._render_pdf(run, results, report_bugs, metrics, report_context)
        pdf_url = ""
        if pdf_bytes:
            pdf_path.write_bytes(pdf_bytes)
            pdf_url = f"/artifacts/reports/{report_id}.pdf"

        report = await report_repo.create({
            "id": report_id,
            "project_id": run.project_id,
            "run_id": run.id,
            "summary": summary,
            "risk_assessment": risk_assessment,
            # 修复清单#14：裸 JSON 列已删，*_json 是唯一存储
            "coverage_json": json.dumps(coverage),
            "metrics_json": json.dumps(metrics),
            "risk_items_json": json.dumps(risk_items, ensure_ascii=False),
            "coverage_gaps_json": json.dumps(coverage_gaps, ensure_ascii=False),
            "html_url": f"/artifacts/reports/{report_id}.html",
            "pdf_url": pdf_url,
            "created_at": _now(),
        })

        # M0-2：自动化覆盖率显著下降时回调 webhook（notify_coverage_drop 原先无调用方）
        await self._maybe_notify_coverage_drop(run, previous_rate, coverage)
        return report

    async def _previous_mapping_rate(self, session: Any, project_id: str, run_id: str) -> float | None:
        """最近一次报告的需求映射率（排除本次 run），无历史报告返回 None。"""
        try:
            reports = await Repository("reports", session).list(project_id=project_id)
            candidates = [r for r in reports if getattr(r, "run_id", "") != run_id]
            if not candidates:
                return None
            latest = max(candidates, key=lambda r: getattr(r, "created_at", "") or "")
            return json.loads(getattr(latest, "coverage_json", "{}") or "{}").get("mapping_rate")
        except Exception:
            return None

    async def _maybe_notify_coverage_drop(self, run: Any, previous_rate: Any, coverage: dict) -> None:
        """自动化覆盖率较上次报告下降 ≥10 个百分点时回调 webhook。失败不影响主流程。"""
        if previous_rate is None or not self._is_webhook_enabled():
            return
        current_rate = coverage.get("mapping_rate", 0)
        drop = round(float(previous_rate) - float(current_rate), 2)
        if drop < 10:
            return
        try:
            from backend.aitestpilot.webhook_notifier import get_notifier
            await get_notifier().notify_coverage_drop(run.project_id, {
                "mapping_rate": current_rate,
                "previous_rate": float(previous_rate),
                "drop_amount": drop,
                "test_point_total": coverage.get("test_point_total", 0),
                "mapped_test_point_total": coverage.get("mapped_test_point_total", 0),
            })
        except Exception:
            pass

    async def _generate_cancel_report(
        self, session: Any, run: Any, results: list[Any], bugs: list[Any]
    ) -> None:
        """为取消的 run 生成简要报告。"""
        report_repo = Repository("reports", session)
        coverage = await self._compute_coverage(session, run.project_id)
        report_id = _uid()
        await report_repo.create({
            "id": report_id,
            "project_id": run.project_id,
            "run_id": run.id,
            "summary": "执行任务已取消，未生成完整质量结论。",
            "risk_assessment": "取消任务只保留已完成用例的结果，不能作为发布依据。",
            "coverage_json": json.dumps(coverage),
            "metrics_json": json.dumps({"pass_rate": 0}),
            "risk_items_json": json.dumps(["执行任务已取消"]),
            "coverage_gaps_json": json.dumps(["取消任务未完成全量覆盖分析"]),
            "html_url": "",
            "pdf_url": "",
            "created_at": _now(),
        })

    async def _compute_coverage(self, session: Any, project_id: str) -> dict[str, Any]:
        """计算自动化覆盖率（需求测试点映射已随需求管理下线）。

        改用「可执行用例占比」：ATP 只关心自己的 WebUI/API 用例里有多少真的能跑。
        """
        case_repo = Repository("test_cases", session)
        cases = [c for c in await case_repo.list(project_id=project_id)
                 if (getattr(c, "case_type", "") or "").upper() in ("WEB", "API")]
        executable = sum(
            1 for c in cases
            if (getattr(c, "automation_status", "") or "") in ("READY", "VERIFIED", "FAILED")
        )
        rate = round((executable / len(cases)) * 100, 2) if cases else 0
        return {
            "test_point_total": len(cases),
            "mapped_test_point_total": executable,
            "mapping_rate": rate,
        }

    def _render_html(
        self, run: Any, results: list[Any], bugs: list[Any],
        metrics: dict, risk_items: list[str], coverage_gaps: list[str], coverage: dict,
        report_context: dict[str, Any] | None = None,
    ) -> str:
        report_context = report_context or {}
        display_name = report_name(getattr(run, "id", ""), getattr(run, "name", ""))
        # 执行结果：逐个用例展开「逐步明细」——WebUI 附失败步截图缩略图，
        # API 附每一步的完整请求参数与响应摘要（按用户要求不脱敏）。
        step_blocks = "\n".join(_render_case_steps(r) for r in results)
        bug_items = "\n".join(
            f"<li>[{escape(str(getattr(b, 'status', 'OPEN') or 'OPEN'))}] {escape(getattr(b, 'title', ''))}：{escape(getattr(b, 'description', ''))}</li>"
            for b in bugs
        ) or "<li>暂无 Bug 草稿。</li>"
        risk_html = "\n".join(f"<li>{escape(item)}</li>" for item in risk_items) or "<li>暂无额外风险项。</li>"
        blind_html = "\n".join(f"<li>{escape(item)}</li>" for item in coverage_gaps) or "<li>暂无覆盖盲区。</li>"
        status_distribution = report_context.get("bug_status_distribution") if isinstance(report_context.get("bug_status_distribution"), dict) else {}
        status_html = "\n".join(
            f"<li>{escape(str(status))}：{count}</li>" for status, count in sorted(status_distribution.items())
        ) or "<li>暂无 Bug。</li>"
        clusters = report_context.get("clusters") if isinstance(report_context.get("clusters"), list) else []
        cluster_html = "\n".join(
            f"<li>{escape(str(cluster.get('severity') or ''))} · {cluster.get('bug_count', 0)} 个 Bug：{escape(str(cluster.get('summary') or '无摘要'))}</li>"
            for cluster in clusters
        ) or "<li>暂无可用聚类。</li>"
        root_cause = report_context.get("root_cause") if isinstance(report_context.get("root_cause"), dict) else {}
        root_html = (
            f"<p>分类：{escape(str(root_cause.get('category') or '暂无'))}；置信度：{escape(str(root_cause.get('confidence') or 0))}</p>"
            f"<p>{escape(str(root_cause.get('fix_suggestion') or '暂无根因建议。'))}</p>"
        )

        summary = json.loads(run.summary_json or "{}")
        return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>AITestPilot 质量报告</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 32px; color: #1f2937; }}
    h1 {{ font-size: 28px; margin-bottom: 8px; }}
    h2 {{ margin-top: 28px; border-bottom: 1px solid #e5e7eb; padding-bottom: 8px; }}
    .cards {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }}
    .card {{ border: 1px solid #d1d5db; border-radius: 8px; padding: 14px; background: #f9fafb; }}
    .card strong {{ display: block; font-size: 24px; margin-top: 6px; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 12px; }}
    th, td {{ border: 1px solid #e5e7eb; padding: 10px; text-align: left; vertical-align: top; }}
    th {{ background: #f3f4f6; }}
    ul {{ padding-left: 20px; }}
    .case-step {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 12px; margin: 10px 0; }}
    .case-step h3 {{ margin: 0 0 6px; font-size: 14px; }}
    .case-step .meta {{ font-size: 12px; color: #6b7280; margin-bottom: 8px; }}
    .step-row {{ border-top: 1px dashed #e5e7eb; padding: 8px 0; font-size: 13px; }}
    .step-row .name {{ font-weight: 600; }}
    .step-shot {{ display: block; max-width: 520px; margin-top: 6px; border: 1px solid #d1d5db; border-radius: 6px; }}
    .kv {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; white-space: pre-wrap; word-break: break-all; background: #f9fafb; padding: 6px 8px; border-radius: 6px; margin-top: 4px; }}
  </style>
</head>
<body>
  <h1>AITestPilot 质量报告</h1>
  <h2>{escape(display_name)}</h2>
  <section class="cards">
    <div class="card">用例总数<strong>{summary.get("total", len(results))}</strong></div>
    <div class="card">通过<strong>{summary.get("passed", 0)}</strong></div>
    <div class="card">失败<strong>{summary.get("failed", 0)}</strong></div>
    <div class="card">通过率<strong>{summary.get("pass_rate", 0)}%</strong></div>
  </section>
  <h2>自动化覆盖</h2>
  <p>可执行用例占比：{coverage.get("mapping_rate", 0)}%，可执行 {coverage.get("mapped_test_point_total", 0)} / {coverage.get("test_point_total", 0)} 条用例。</p>
  <h2>风险评估</h2>
  <ul>{risk_html}</ul>
  <h2>覆盖盲区</h2>
  <ul>{blind_html}</ul>
  <h2>Bug 草稿</h2>
  <ul>{bug_items}</ul>
  <h2>Bug 状态分布</h2>
  <ul>{status_html}</ul>
  <h2>Bug 聚类摘要</h2>
  <ul>{cluster_html}</ul>
  <h2>根因分析</h2>
  {root_html}
  <h2>执行结果（逐步明细）</h2>
  {step_blocks}
</body>
</html>"""

    def _render_pdf(
        self,
        run: Any,
        results: list[Any],
        bugs: list[Any],
        metrics: dict,
        report_context: dict[str, Any] | None = None,
    ) -> bytes | None:
        """生成中文 PDF 报告（fpdf2 + 本机中文字体，修复清单#12）。

        旧实现手写 PDF 字节流只用 Helvetica（Type1/WinAnsi），中文必然乱码。
        现改用 fpdf2 + 本机中文字体（backend/core/fonts.py 查找）。
        找不到中文字体时返回 None——不产出必乱码的 PDF（bug单#21 口径），
        调用方不落 pdf 文件与 pdf_url，HTML 报告不受影响。
        """
        from fpdf import FPDF

        from backend.core.fonts import find_chinese_font

        font_path = find_chinese_font()
        if not font_path:
            log.warning(
                "PDF 报告未生成：未找到本机中文字体（backend/core/fonts.py 候选均不存在）。"
                "HTML 报告不受影响。"
            )
            return None

        summary = json.loads(run.summary_json or "{}")
        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=20)
        pdf.add_page()
        pdf.add_font("zh", "", font_path)
        pdf.add_font("zh", "B", font_path)

        pdf.set_font("zh", "B", 16)
        pdf.cell(0, 10, "AITestPilot 质量报告", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("zh", "", 11)
        display_name = report_name(getattr(run, "id", ""), getattr(run, "name", ""))
        pdf.cell(0, 8, f"执行：{display_name}", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 8, (
            f"通过率：{summary.get('pass_rate', 0)}%"
            f"（用例 {summary.get('total', len(results))}，通过 {summary.get('passed', 0)}，"
            f"失败 {summary.get('failed', 0)}，未执行 {summary.get('skipped', 0)}）"
        ), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

        pdf.set_font("zh", "B", 12)
        pdf.cell(0, 8, "Bug 草稿", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("zh", "", 10)
        if bugs:
            for b in bugs:
                title = getattr(b, "title", "") or ""
                desc = getattr(b, "description", "") or "无描述"
                pdf.multi_cell(0, 6, f"· {title}：{desc}")
        else:
            pdf.cell(0, 6, "暂无 Bug 草稿。", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

        report_context = report_context or {}
        status_distribution = report_context.get("bug_status_distribution") if isinstance(report_context.get("bug_status_distribution"), dict) else {}
        clusters = report_context.get("clusters") if isinstance(report_context.get("clusters"), list) else []
        root_cause = report_context.get("root_cause") if isinstance(report_context.get("root_cause"), dict) else {}
        pdf.set_font("zh", "B", 12)
        pdf.cell(0, 8, "Bug 状态与聚类", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("zh", "", 10)
        if status_distribution:
            pdf.multi_cell(0, 6, "状态分布：" + "；".join(f"{key} {value}" for key, value in sorted(status_distribution.items())))
        else:
            pdf.cell(0, 6, "暂无 Bug 状态数据。", new_x="LMARGIN", new_y="NEXT")
        if clusters:
            for cluster in clusters:
                pdf.multi_cell(0, 6, f"· 聚类 {cluster.get('bug_count', 0)} 个 Bug：{cluster.get('summary') or '无摘要'}")
        else:
            pdf.cell(0, 6, "暂无 Bug 聚类。", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

        pdf.set_font("zh", "B", 12)
        pdf.cell(0, 8, "根因分析", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("zh", "", 10)
        pdf.multi_cell(
            0,
            6,
            f"分类：{root_cause.get('category') or '暂无'}；"
            f"置信度：{root_cause.get('confidence') or 0}；"
            f"建议：{root_cause.get('fix_suggestion') or '暂无根因建议。'}",
        )
        pdf.ln(4)

        pdf.set_font("zh", "B", 12)
        pdf.cell(0, 8, "执行结果（逐步明细）", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("zh", "", 9)
        # multi_cell 用 0 宽度在多行文本上会算错可用宽度（fpdf2 抛
        # "Not enough horizontal space"），显式给出正文宽度。
        body_w = pdf.w - pdf.l_margin - pdf.r_margin
        for r in results:
            try:
                diagnosis = json.loads(getattr(r, "ai_diagnosis_json", "{}") or "{}")
            except Exception:  # noqa: BLE001
                diagnosis = {}
            pdf.set_font("zh", "B", 10)
            pdf.multi_cell(body_w, 6, f"用例 {str(getattr(r, 'case_id', ''))[:12]} — "
                                 f"{getattr(r, 'status', '')}（{getattr(r, 'duration_ms', 0)}ms）")
            pdf.set_font("zh", "", 9)
            if diagnosis.get("root_cause"):
                pdf.multi_cell(body_w, 5, f"诊断：{diagnosis.get('root_cause')}")
            steps = getattr(r, "step_results", None)
            for index, step in enumerate(steps if isinstance(steps, list) else [], start=1):
                if not isinstance(step, dict):
                    continue
                pdf.multi_cell(
                    body_w, 5,
                    f"{step.get('step_no', index)}. {step.get('action') or step.get('method') or ''}"
                    f" — {step.get('status', '')}（{step.get('duration_ms', 0)}ms）",
                )
                if step.get("detail"):
                    pdf.multi_cell(body_w, 5, f"    {str(step['detail'])[:300]}")
                if step.get("error"):
                    pdf.multi_cell(body_w, 5, f"    {str(step['error'])[:300]}")
                request_summary = step.get("request_summary")
                if isinstance(request_summary, dict) and request_summary:
                    pdf.multi_cell(body_w, 5, (
                        "    请求：" + f"{request_summary.get('method', '')} {request_summary.get('path', '')}"
                        + f"；headers={json.dumps(request_summary.get('headers') or {}, ensure_ascii=False)}"
                        + f"；body={json.dumps(request_summary.get('body'), ensure_ascii=False)}"
                    )[:600])
                response_summary = step.get("response_summary")
                if isinstance(response_summary, dict) and response_summary:
                    pdf.multi_cell(body_w, 5, (
                        f"    响应：HTTP {response_summary.get('status', '')}"
                        f"（{response_summary.get('duration_ms', 0)}ms）"
                        f" {str(response_summary.get('body') or '')[:300]}"
                    ))
                if step.get("screenshot"):
                    # PDF 不内嵌逐步骤截图（体积与字体限制），给出可访问路径
                    pdf.multi_cell(body_w, 5, f"    截图：{step.get('screenshot')}")
            pdf.ln(2)
        return bytes(pdf.output())


# 模块级单例，在 main.py 启动时初始化
_runner: DBBackgroundRunner | None = None


def get_runner() -> DBBackgroundRunner:
    """获取全局 DBBackgroundRunner 单例。"""
    global _runner
    if _runner is None:
        _runner = DBBackgroundRunner()
    return _runner


def init_runner(artifacts_dir: Path | None = None, worker_mode: str = "auto") -> DBBackgroundRunner:
    """初始化全局 DBBackgroundRunner。"""
    global _runner
    _runner = DBBackgroundRunner(artifacts_dir, worker_mode)
    return _runner


async def cleanup_interrupted_runs() -> list[str]:
    """进程重启后把遗留的 QUEUED/RUNNING run 标记为 BLOCKED（修复清单#8）。

    执行任务句柄仅存内存（_tasks），进程重启后任务丢失——遗留的 QUEUED/RUNNING
    若不清理会永久卡死（前端轮询永不停止、SSE 永不退出）。
    在启动时（init_db 之后）调用一次。返回被标记的 run id 列表，用于启动日志。
    """
    interrupted: list[str] = []
    async with async_session_factory() as session:
        repo = Repository("test_runs", session)
        for status in ("QUEUED", "RUNNING"):
            for run in await repo.list(status=status):
                progress = json.loads(run.progress_json or "{}")
                await repo.update(run.id, {
                    "status": "BLOCKED",
                    "progress_json": json.dumps({
                        "current": progress.get("current", 0),
                        "total": progress.get("total", 0),
                        "percent": progress.get("percent", 0),
                        "message": "服务重启导致执行中断，请重新创建执行",
                    }),
                    "finished_at": _now(),
                })
                interrupted.append(run.id)
    return interrupted
