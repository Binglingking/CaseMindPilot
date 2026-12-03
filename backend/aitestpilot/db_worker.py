"""DB 模型版 Playwright 执行 Worker — 只执行用例自带的声明式步骤。

执行源是 ``TestCase.exec_steps_json``（Web 动作步骤走 ``flow_runtime``），
不再接受任何 Python 脚本：AI 自由生成脚本的链路已整体下线。
"""
from __future__ import annotations

import asyncio
import inspect
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image, ImageDraw

from backend.aitestpilot.flow_runtime import run_flow


@dataclass
class WorkerOutcome:
    status: str  # "PASSED" | "FAILED" | "SKIPPED" | "BLOCKED"
    duration_ms: int
    step_results: list[dict[str, Any]]
    screenshots: list[str] = field(default_factory=list)
    video_url: str = ""
    trace_url: str = ""
    console_logs: str = ""
    attempts: int = 1
    mode: str = "模拟执行"
    error: str = ""
    # M5: 回放数据
    recording: dict[str, Any] | None = None
    # 执行过程可视化：脚本实际触发的页面动作轨迹（goto/click/fill…，含时间戳）
    actions: list[dict[str, Any]] = field(default_factory=list)
    # M2-5：执行成功后采集的选择器指纹（JSON 字符串；空串=未采集/无可采集元素）
    selector_fingerprints_json: str = ""
    # M3-3：Smoke 请求捕获到的运行时变量（只在内存上下文流转，不写进 run.env_json）
    variables: dict[str, Any] = field(default_factory=dict)


class _ActionRecorder:
    """记录脚本执行期间的页面动作——实时回写（执行器注入 report 回调）与
    结果持久化共用一份轨迹。记录路径上的任何异常都就地吞掉：轨迹是观测
    信息，绝不能影响脚本执行本身。"""

    # 单次执行最多采集的指纹数（避免长脚本无上限开销）
    _MAX_CAPTURES = 50

    def __init__(self, report: Any = None, interval: float = 1.0, on_target: Any = None):
        self.actions: list[dict[str, Any]] = []
        self._report = report
        self._interval = max(float(interval), 0.2)
        self._last_flush = 0.0
        self._start = time.perf_counter()
        # M2-5 增强：动作**发生前**即时采集该定位的指纹——此刻元素必定在场，
        # 而执行结束时页面早已切走，前置页元素无从采集（实测 4 个定位只采到 1 个）。
        self._on_target = on_target
        self._captured: list[Any] = []
        self._seen_targets: set[str] = set()

    async def capture_target(self, target: str) -> None:
        """在动作执行前采集定位指纹（尽力而为，绝不抛错）。"""
        if self._on_target is None:
            return
        text = str(target or "")
        if not text or text in self._seen_targets:
            return
        if len(self._captured) >= self._MAX_CAPTURES:
            return
        try:
            from backend.aitestpilot.selector_fingerprint import parse_trace_target

            if not parse_trace_target(text)[0]:
                return  # 非定位表达式（如 URL），跳过
        except Exception:  # noqa: BLE001
            return
        self._seen_targets.add(text)
        try:
            fp = await self._on_target(text)
        except Exception:  # noqa: BLE001 - 采集失败不影响执行
            fp = None
        if fp is not None:
            self._captured.append(fp)

    @property
    def captured_fingerprints(self) -> list[Any]:
        return list(self._captured)

    def record(self, action: str, detail: str = "") -> None:
        try:
            self.actions.append({
                "t": int((time.perf_counter() - self._start) * 1000),
                "action": action,
                "detail": str(detail)[:160],
            })
        except Exception:  # noqa: BLE001 - 记录失败不影响执行
            pass

    async def flush(self, force: bool = False) -> None:
        """节流回写最新动作（report 回调由执行器注入；未注入则空转）。"""
        if self._report is None or not self.actions:
            return
        now = time.monotonic()
        if not force and now - self._last_flush < self._interval:
            return
        self._last_flush = now
        try:
            await self._report(list(self.actions[-12:]))
        except Exception:  # noqa: BLE001 - 实时回写失败不影响执行
            pass


# Page 顶层方法 → 轨迹动作名（fill/type/press_sequentially 都算「填写」）
_PAGE_WATCHED = {
    "goto": "goto", "reload": "reload", "go_back": "go_back", "go_forward": "go_forward",
    "click": "click", "dblclick": "dblclick", "tap": "tap", "hover": "hover",
    "check": "check", "uncheck": "uncheck", "select_option": "select_option",
    "fill": "fill", "type": "fill", "press_sequentially": "fill",
    "press": "press", "wait_for_selector": "wait", "wait_for_load_state": "wait",
    "wait_for_timeout": "wait",
}

# Locator 方法 → 轨迹动作名
_LOCATOR_WATCHED = dict(_PAGE_WATCHED)  # 同名方法同语义
_LOCATOR_WATCHED["set_input_files"] = "upload"
_LOCATOR_WATCHED["wait_for"] = "wait"

# Locator 链式导航方法（page.locator(...).get_by_role(...) 保持可记录）
_LOCATOR_CHAIN_METHODS = (
    "locator", "frame_locator", "nth",
    "get_by_role", "get_by_text", "get_by_label", "get_by_placeholder",
    "get_by_alt_text", "get_by_title", "get_by_test_id",
)
# Locator 属性级链式导航（无括号访问）
_LOCATOR_CHAIN_PROPS = ("first", "last")


def _wrap_page(page: Any, recorder: "_ActionRecorder") -> Any:
    """返回记录动作的 page 包装。

    只拦截已知方法，其余属性原样透传（脚本兼容性优先）；fill/type 的输入值
    不落轨迹（可能含测试口令），只记目标选择器。任何记录异常都被吞掉——
    轨迹是观测信息，绝不能影响脚本执行本身。
    """

    class _RecLocator:
        def __init__(self, locator: Any, source: str):
            self._loc = locator
            self._src = source

        def __getattr__(self, name: str):
            loc = self._loc
            attr = getattr(loc, name)

            if name in _LOCATOR_CHAIN_PROPS:
                return _RecLocator(attr, self._src)

            if name in _LOCATOR_CHAIN_METHODS:
                def _chain(*args, **kwargs):
                    child = attr(*args, **kwargs)
                    extra = f" {args[0]}" if args else ""
                    return _RecLocator(child, f"{self._src}{extra}")
                return _chain

            watched = _LOCATOR_WATCHED.get(name)
            if watched is not None:
                async def _act(*args, **kwargs):
                    recorder.record(watched, self._src)
                    # 元素此刻还在页面上 → 立即采集指纹（执行结束时已切页采不到）
                    await recorder.capture_target(self._src)
                    result = attr(*args, **kwargs)
                    if inspect.isawaitable(result):
                        result = await result
                    await recorder.flush()
                    return result
                return _act

            if name.startswith("to_"):
                # expect(locator).to_be_visible() 等断言链
                async def _assert(*args, **kwargs):
                    recorder.record("assert", f"{self._src} → {name}")
                    result = attr(*args, **kwargs)
                    if inspect.isawaitable(result):
                        result = await result
                    await recorder.flush()
                    return result
                return _assert

            return attr

    class _RecPage:
        def __init__(self, page: Any, recorder_: "_ActionRecorder"):
            self._page = page
            self._recorder = recorder_

        def __getattr__(self, name: str):
            page = self._page
            attr = getattr(page, name)

            if name in ("locator", "frame_locator", "get_by_role", "get_by_text",
                        "get_by_label", "get_by_placeholder", "get_by_alt_text",
                        "get_by_title", "get_by_test_id"):
                def _locate(*args, **kwargs):
                    locator = attr(*args, **kwargs)
                    source = f"{name}({args[0]!r})" if args else name
                    return _RecLocator(locator, source)
                return _locate

            watched = _PAGE_WATCHED.get(name)
            if watched is not None:
                async def _watched(*args, **kwargs):
                    if name == "wait_for_timeout":
                        self._recorder.record("wait", f"{args[0]}ms" if args else "")
                    elif name == "press" and len(args) > 1:
                        self._recorder.record("press", f"{args[0]} ⏎ {args[1]}")
                    elif args:
                        self._recorder.record(watched, args[0])
                    else:
                        self._recorder.record(watched, "")
                    if args:
                        await self._recorder.capture_target(str(args[0]))
                    result = attr(*args, **kwargs)
                    if inspect.isawaitable(result):
                        result = await result
                    await self._recorder.flush()
                    return result
                return _watched

            return attr

    return _RecPage(page, recorder)


async def _run_flow_with_shots(
    page: Any, steps: list[dict[str, Any]], base_url: str, shots_dir: Any,
    runner_box: dict[str, Any], *, config: dict[str, Any], observer: Any = None,
) -> list[dict[str, Any]]:
    """跑声明式步骤，并把 FlowRunner 暴露给调用方（成功时清理逐步截图）。"""
    from backend.aitestpilot.flow_runtime import FlowRunner

    runner = FlowRunner(page, base_url, config=config, observer=observer, shot_dir=shots_dir)
    runner_box["runner"] = runner
    try:
        return await runner.run(steps)
    except BaseException as error:
        try:
            error.flow_results = list(runner.results)  # noqa: SLF001
            if observer is not None:
                error._atp_actions = list(getattr(observer, "actions", []) or [])  # noqa: SLF001
        except Exception:  # noqa: BLE001
            pass
        raise


class DBPlaywrightCaseWorker:
    """执行用例自带的声明式步骤；依赖不可用时显式跳过，绝不判通过。"""

    def __init__(self, artifacts_dir: Path, mode: str = "auto", timeout_seconds: int = 30):
        self.artifacts_dir = artifacts_dir
        self.mode = mode
        self.timeout_seconds = timeout_seconds

    def execute_steps(
        self,
        run: Any,                        # TestRun ORM
        test_case: Any,                  # TestCase ORM
        exec_steps: list[dict[str, Any]],  # 用例的执行步骤（唯一执行源）
        record_session: bool = False,  # 会话回放录制（enable_atp_session_replay），默认不录
        report_actions: Any = None,    # 实时动作回写回调 async (actions) -> None
        credentials: dict[str, Any] | None = None,  # M2-3：仅登录用例注入运行时凭证
        storage_state_path: str = "",  # M2-3：run 级登录态文件（登录用例写、其余用例读）
        is_login_case: bool = False,   # M2-3：本条是否为项目配置指定的登录用例
    ) -> WorkerOutcome:
        """同步执行入口 — 从线程池调用，内部可调用 asyncio.run。"""
        steps = list(exec_steps or [])
        if not steps:
            # 没有执行步骤不得进入真实执行（假绿红线）：显式跳过并说明
            return self._simulated_outcome(
                run, test_case, steps,
                status="SKIPPED",
                mode="未执行",
                error="该用例没有执行步骤（仅人工用例），不参与自动化执行。",
            )
        if self.mode == "simulated":
            return self._simulated_outcome(run, test_case, steps, status="PASSED", mode="模拟执行")
        if not self._playwright_available():
            if self.mode == "real":
                return self._simulated_outcome(
                    run, test_case, steps,
                    status="FAILED",
                    mode="真实执行",
                    error="未安装 Playwright 运行时，请先安装依赖和浏览器。",
                )
            # auto 模式：环境不具备时显式跳过，绝不静默判通过（bug单#21 口径）
            return self._simulated_outcome(
                run, test_case, steps,
                status="SKIPPED",
                mode="未执行",
                error="未安装 Playwright 运行时，无法执行真实测试（本地需 pip install playwright && playwright install chromium）。",
            )
        try:
            return asyncio.run(self._execute_real(
                run, test_case, steps, record_session, report_actions,
                credentials=credentials,
                storage_state_path=storage_state_path,
                is_login_case=is_login_case,
            ))
        except Exception as error:  # noqa: BLE001 - Worker 边界必须记录失败并继续生成结果
            from backend.aitestpilot.flow_runtime import FlowBlocked
            if isinstance(error, FlowBlocked):
                return WorkerOutcome(status="BLOCKED", duration_ms=sum(
                    item.get("duration_ms", 0) for item in getattr(error, "flow_results", [])),
                                     step_results=getattr(error, "flow_results", []),
                                     mode="真实执行", error=str(error),
                                     actions=getattr(error, "_atp_actions", []))
            if getattr(error, "flow_results", None):
                return WorkerOutcome(status="FAILED", duration_ms=sum(
                    item.get("duration_ms", 0) for item in error.flow_results),
                    step_results=error.flow_results, mode="真实执行",
                    error=str(error), actions=getattr(error, "_atp_actions", []))
            # 真实执行失败时动作轨迹挂在异常对象上（_execute_real 塞的 _atp_actions），
            # 这里提取回传——用户要能看到「执行到哪一步挂的」。
            actions = getattr(error, "_atp_actions", []) or []
            if self.mode == "auto" and self._is_infrastructure_error(error):
                # 基础设施错误（浏览器缺失/启动失败）不是产品缺陷：显式跳过，不判通过
                return self._simulated_outcome(
                    run, test_case, steps,
                    status="SKIPPED",
                    mode="未执行",
                    error=f"真实执行环境尚未就绪，未执行任何测试：{error}",
                    actions=actions,
                )
            return self._simulated_outcome(run, test_case, steps, status="FAILED", mode="真实执行",
                                           error=str(error), actions=actions)

    def diagnose(self) -> dict[str, Any]:
        available = self._playwright_available()
        return {
            "mode": self.mode,
            "timeout_seconds": self.timeout_seconds,
            "playwright_available": available,
            "status": "正常" if available else ("异常" if self.mode == "real" else "受限"),
            "message": (
                "Playwright 可用" if available
                else "Playwright 未安装：真实执行不可用，相关用例将显式跳过（不判通过）。本地需 pip install playwright && playwright install chromium"
            ),
        }

    async def _execute_real(
        self,
        run: Any,
        test_case: Any,
        steps: list[dict[str, Any]],
        record_session: bool = False,
        report_actions: Any = None,
        credentials: dict[str, Any] | None = None,
        storage_state_path: str = "",
        is_login_case: bool = False,
    ) -> WorkerOutcome:
        from playwright.async_api import async_playwright  # type: ignore
        from backend.aitestpilot.execution_recorder import ExecutionRecorder

        started = time.perf_counter()
        run_id = getattr(run, "id", "unknown")
        case_id = getattr(test_case, "id", "unknown")
        target_dir = self.artifacts_dir / "runs" / run_id / case_id
        target_dir.mkdir(parents=True, exist_ok=True)
        screenshot_path = target_dir / "final.png"
        trace_path = target_dir / "trace.zip"
        console_messages: list[str] = []

        env = self._get_env(run)
        base_url = str(env.get("base_url") or env.get("baseUrl") or "about:blank")
        browser_name = str(env.get("browser") or "chromium")
        viewport = env.get("viewport") if isinstance(env.get("viewport"), dict) else {}
        # M2-1：headless/超时可由项目环境配置注入（run 显式值优先，见 project_env）
        headless = self._launch_headless(env)
        step_timeout = self._script_timeout(env)

        # M5: 会话回放录制由 enable_atp_session_replay 控制（修复清单#14）——
        # 关闭时跳过视频/Trace/DOM 快照录制，只保留最终截图
        recorder = ExecutionRecorder(self.artifacts_dir) if record_session else None
        # 执行过程可视化：声明式执行器在每步真实动作前回调 —— 记录轨迹 + 采集定位指纹
        from backend.aitestpilot.selector_fingerprint import SelectorFingerprintBuilder

        _fp_builder = SelectorFingerprintBuilder()

        async def _capture_target(target: str):
            try:
                return await _fp_builder.build_from_locator_target(page, target)
            except Exception:  # noqa: BLE001 - 采集失败不影响执行
                return None

        action_recorder = _ActionRecorder(report=report_actions, on_target=_capture_target)

        async with async_playwright() as playwright:
            browser_type = getattr(playwright, browser_name, playwright.chromium)
            # --window-size：让窗口一开就是目标尺寸，避免"先按默认开再被撑大"的跳动
            viewport_w = int(viewport.get("width", 1440))
            viewport_h = int(viewport.get("height", 900))
            launch_args = [f"--window-size={viewport_w},{viewport_h}"] if not headless else []
            browser = await browser_type.launch(headless=headless, args=launch_args)
            # M2-3：复用 run 级登录态（登录用例执行后落盘），其余 DOM 用例不必各自登录。
            # 登录用例自身从干净上下文开始，避免复用上一次的（可能已失效的）会话。
            reuse_state = ""
            if not is_login_case and storage_state_path and os.path.exists(storage_state_path):
                reuse_state = storage_state_path
            context = await browser.new_context(
                viewport={
                    "width": int(viewport.get("width", 1440)),
                    "height": int(viewport.get("height", 900)),
                },
                record_video_dir=str(target_dir) if record_session else None,
                # 录像尺寸跟实际视口一致（原写死 1440x900，与项目视口不符会让回放变形）
                record_video_size=(
                    {"width": int(viewport.get("width", 1440)),
                     "height": int(viewport.get("height", 900))}
                    if record_session else None
                ),
                **({"storage_state": reuse_state} if reuse_state else {}),
            )
            # 单步动作超时取自项目配置：显式设定后，失败步骤会以
            # "Locator.click: Timeout" 形式返回并带上已完成步骤结果；
            # 否则会与下面的外层预算撞车、被整体掐断（步骤与截图全丢）。
            context.set_default_timeout(max(float(step_timeout), 1.0) * 1000)
            if record_session:
                await context.tracing.start(screenshots=True, snapshots=True, sources=True)
            page = await context.new_page()
            page.on("console", lambda message: console_messages.append(f"{message.type}: {message.text}"))

            # M5: 开始录制
            if recorder:
                await recorder.start(context, page, run_id, case_id)

            try:
                # M5: 执行前保存 DOM 快照
                if recorder:
                    await recorder.snapshot_dom(page, 0, "执行开始")

                # 唯一执行源：用例自带的声明式步骤由 flow_runtime 确定性执行。
                # shot_dir 承接「失败时逐步骤截图」：成功执行结束时统一清理。
                shots_dir = target_dir / "steps"
                runner_box: dict[str, Any] = {}
                # 外层预算 = 每步预算 × 步数 + 启动缓冲。必须明显大于单步动作超时，
                # 否则"某一步失败"会被外层当成整体超时掐断，步骤结果与截图全丢。
                outer_budget = max(float(step_timeout), 1.0) * max(len(steps), 1) + 30.0
                await asyncio.wait_for(
                    _run_flow_with_shots(
                        page, steps, base_url, shots_dir, runner_box,
                        config={
                            "credentials": dict(credentials or {}),
                            "variables": {},
                            "db_url": str((credentials or {}).get("ui_db_url") or ""),
                            "websdk_prefix": str((credentials or {}).get("websdk_prefix") or "[WebSDK]"),
                            "upload_root": str(self.artifacts_dir.parent / "aitestpilot" / "ui-uploads"),
                            "download_dir": str(target_dir / "downloads"),
                        },
                        observer=action_recorder,
                    ),
                    timeout=outer_budget,
                )

                # 执行成功：逐步截图已完成使命，连同步骤里的引用一起清掉，
                # 否则报告会引用已被删除的图（坏图）。
                runner = runner_box.get("runner")
                if runner is not None:
                    runner.discard_screenshots()
                    for item in runner.results:
                        item.pop("screenshot", None)
                        item.pop("screenshot_step", None)

                # M5: 执行后保存 DOM 快照
                if recorder:
                    await recorder.snapshot_dom(page, len(steps), "执行完成")

                if not getattr(page, "is_closed", lambda: False)():
                    await page.screenshot(path=screenshot_path, full_page=True)
                if record_session:
                    try:
                        await context.tracing.stop(path=trace_path)
                    except Exception:
                        pass
                    # M5: 停止录制
                    recording_result = await recorder.stop()

                # M2-3：登录用例成功后把浏览器登录态落盘，供同 run 后续用例复用。
                if is_login_case and storage_state_path:
                    try:
                        await context.storage_state(path=storage_state_path)
                    except Exception:  # noqa: BLE001 - 登录态导出失败不影响本条结果
                        pass

                # M2-5：指纹收集——优先用执行过程中即时采集的（覆盖多页流程），
                # 轨迹兜底采集补齐（过程中采不到的，如末页元素）。
                fingerprints_json = (await self._collect_fingerprints(
                    page, action_recorder.actions,
                    captured=action_recorder.captured_fingerprints,
                )) if not getattr(page, "is_closed", lambda: False)() else ""

                await context.close()
                await browser.close()
                duration_ms = int((time.perf_counter() - started) * 1000)
                return WorkerOutcome(
                    status="PASSED",
                    duration_ms=duration_ms,
                    step_results=getattr(page, "_atp_flow_results", None) or self._step_results(steps, "PASSED"),
                    screenshots=[self._to_url(screenshot_path)] if screenshot_path.exists() else [],
                    video_url=recording_result.video_url if record_session else "",
                    trace_url=self._to_url(trace_path) if record_session else "",
                    console_logs="\n".join(console_messages) or "真实 Playwright 执行完成，未捕获控制台日志。",
                    mode="真实执行",
                    recording=recording_result.to_dict() if record_session else None,
                    actions=list(action_recorder.actions[-200:]),
                    selector_fingerprints_json=fingerprints_json,
                )
            except Exception as exc:
                # 失败：保留逐步截图（报告要展示失败步及之前的页面）
                runner = runner_box.get("runner")
                if runner is not None:
                    runner.keep_screenshots()
                    # 外层 wait_for 超时不会带 flow_results，这里按已完成步骤补齐，
                    # 保证结果里仍是真实步骤明细（而不是 UNKNOWN 占位）。
                    if not getattr(exc, "flow_results", None) and runner.results:
                        exc.flow_results = list(runner.results)  # noqa: SLF001
                # M5: 失败时保存 DOM 快照
                try:
                    if recorder:
                        await recorder.snapshot_dom(page, 0, "执行失败")
                except Exception:
                    pass
                # 执行过程可视化：失败也要带回动作轨迹（挂到异常对象上，execute() 提取）
                try:
                    exc._atp_actions = list(action_recorder.actions[-200:])  # noqa: SLF001
                except Exception:
                    pass
                try:
                    if not getattr(page, "is_closed", lambda: False)():
                        await page.screenshot(path=screenshot_path, full_page=True)
                finally:
                    if record_session:
                        try:
                            await context.tracing.stop(path=trace_path)
                        except Exception:
                            pass
                        # M5: 即使失败也保存录制
                        try:
                            recording_result = await recorder.stop()
                        except Exception:
                            recording_result = None
                    else:
                        recording_result = None
                    await context.close()
                    await browser.close()
                raise

    @staticmethod
    def _launch_headless(env: dict[str, Any]) -> bool:
        """M2-1：env.headless 缺省 True；run 显式 False 时可见浏览器窗口。"""
        return bool(env.get("headless", True))

    def _script_timeout(self, env: dict[str, Any]) -> float:
        """M2-1：env.timeout_seconds 可覆盖构造器默认（项目配置注入 / run 显式单次值）。

        非法或非正值回落构造器默认，保证执行永不失去超时保护。
        """
        try:
            value = float(env.get("timeout_seconds"))
        except (TypeError, ValueError):
            return self.timeout_seconds
        return value if value > 0 else self.timeout_seconds

    def _simulated_outcome(
        self,
        run: Any,
        test_case: Any,
        steps: list[dict[str, Any]],
        status: str,
        mode: str,
        error: str = "",
        actions: list[dict[str, Any]] | None = None,
    ) -> WorkerOutcome:
        run_id = getattr(run, "id", "unknown")
        case_id = getattr(test_case, "id", "unknown")
        title = getattr(test_case, "title", "未知用例")
        target_dir = self.artifacts_dir / "runs" / run_id / case_id
        target_dir.mkdir(parents=True, exist_ok=True)
        screenshot_path = target_dir / f"simulated-{uuid4().hex}.png"
        passed = status == "PASSED"
        self._write_simulated_screenshot(screenshot_path, title, mode, passed, error)
        env = self._get_env(run)
        return WorkerOutcome(
            status=status,
            duration_ms=500 + len(steps) * 120,
            step_results=self._step_results(steps, status),
            screenshots=[self._to_url(screenshot_path)],
            console_logs=f"{mode}；执行环境：{env}；{error}".strip("；"),
            mode=mode,
            error=error,
            actions=list(actions or []),
        )

    async def _collect_fingerprints(
        self, page: Any, actions: list[dict[str, Any]],
        captured: list[Any] | None = None,
    ) -> str:
        """M2-5：按真实执行轨迹采集选择器指纹，返回 JSON 字符串（失败返回空串）。

        轨迹里的定位表达式就是脚本**实际命中**的定位方式（M2-6 之后脚本选择器来自
        真实 DOM），所以这里的指纹才具备自愈价值——而不是从中文步骤猜选择器。
        仅采集仍存在于当前 DOM 的元素（前序步骤关闭的弹窗等采不到属正常）。
        """
        try:
            from backend.aitestpilot.selector_fingerprint import (
                SelectorFingerprintBuilder,
                fingerprints_to_json,
                parse_trace_target,
            )
        except Exception:  # noqa: BLE001 - 采集能力缺失不影响执行结果
            return ""

        # 第一来源：执行过程中即时采集的指纹（覆盖多页流程，价值最高）
        fingerprints: list[Any] = [fp for fp in (captured or []) if fp is not None]
        seen = {getattr(fp, "primary_selector", "") for fp in fingerprints}

        # 第二来源（兜底）：执行结束时按轨迹补采当前页仍存在的元素
        targets: list[str] = []
        for action in actions or []:
            detail = str(action.get("detail") or "")
            if not detail or detail in targets or detail in seen:
                continue
            # 只认定位表达式；goto 的 URL 等非定位 detail 由解析器自然过滤
            if parse_trace_target(detail)[0]:
                targets.append(detail)

        if targets:
            try:
                builder = SelectorFingerprintBuilder()
                for index, target in enumerate(targets, start=len(fingerprints) + 1):
                    fp = await builder.build_from_locator_target(
                        page, target, step_index=index,
                    )
                    if fp is not None:
                        fingerprints.append(fp)
            except Exception:  # noqa: BLE001 - 兜底采集失败不影响已有结果
                pass

        if not fingerprints:
            return ""
        try:
            return fingerprints_to_json(fingerprints)
        except Exception:  # noqa: BLE001
            return ""

    def _playwright_available(self) -> bool:
        try:
            import playwright.async_api  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def _step_results(self, steps: list[dict[str, Any]], status: str) -> list[dict[str, Any]]:
        # 脚本为整体执行，没有逐步骤的真实状态：除 PASSED/SKIPPED 外一律标 UNKNOWN，
        # 不伪造「前 n-1 步通过」的假象。
        step_status = {"PASSED": "PASSED", "SKIPPED": "SKIPPED"}.get(status, "UNKNOWN")
        return [
            {
                "step_no": step.get("step_no", step.get("step", step_index)),
                "action": step.get("action"),
                "expected_result": step.get("expected_result", step.get("expected", "")),
                "status": step_status,
            }
            for step_index, step in enumerate(steps, start=1)
        ]

    def _to_url(self, path: Path) -> str:
        return "/artifacts/" + path.relative_to(self.artifacts_dir).as_posix()

    def _is_infrastructure_error(self, error: Exception) -> bool:
        text = str(error).lower()
        return any(
            marker in text
            for marker in [
                "executable doesn't exist",
                "playwright install",
                "no module named",
                "browser has been closed",
                "failed to launch",
            ]
        )

    def _get_env(self, run: Any) -> dict[str, Any]:
        """从 DB TestRun 模型中提取环境变量。"""
        import json
        env = getattr(run, "env_json", None)
        if env:
            try:
                return json.loads(env) if isinstance(env, str) else env
            except (json.JSONDecodeError, TypeError):
                pass
        return {}

    def _write_simulated_screenshot(
        self, path: Path, title: str, mode: str, passed: bool, error: str
    ) -> None:
        image = Image.new("RGB", (960, 540), "#f8fafc")
        draw = ImageDraw.Draw(image)
        color = "#16a34a" if passed else "#dc2626"
        draw.rectangle((0, 0, 960, 84), fill=color)
        draw.text((32, 28), f"AITestPilot {mode}", fill="white")
        draw.text((32, 130), f"用例：{title}", fill="#0f172a")
        draw.text((32, 178), f"结果：{'通过' if passed else '失败'}", fill=color)
        if error:
            draw.text((32, 226), f"说明：{error[:120]}", fill="#475569")
        image.save(path)
