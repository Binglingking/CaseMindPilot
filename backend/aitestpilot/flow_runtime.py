"""Deterministic execution of recorded UI flow steps."""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urljoin

from backend.aitestpilot.action_catalog import ACTION_CATALOG, validate_action
from backend.aitestpilot.smoke_executor import _render_value, _resolve_json_path, _MISSING


class FlowBlocked(RuntimeError):
    """An unavailable external dependency is not a test failure."""


Plugin = Callable[[dict[str, Any], dict[str, Any]], Awaitable[Any]]
PLUGINS: dict[str, Plugin] = {}
UPLOAD_ROOT = Path(__file__).resolve().parents[2] / "outputs" / "aitestpilot" / "ui-uploads"


def register_plugin(action: str, plugin: Plugin) -> None:
    if action not in ACTION_CATALOG or not ACTION_CATALOG[action]["external"]:
        raise ValueError("插件动作无效")
    PLUGINS[action] = plugin


def _ARTIFACTS_ROOT() -> Path:
    """artifacts 根目录（与 db_worker 的 artifacts_dir 同源）。"""
    return Path(__file__).resolve().parents[2] / "outputs" / "aitestpilot"


def _file_paths(value: Any) -> list[str]:
    paths = [Path(str(item)).expanduser().resolve() for item in (value if isinstance(value, list) else [value])]
    if not paths or any(not path.is_file() for path in paths):
        raise FlowBlocked("上传文件不存在或目录为空")
    return [str(path) for path in paths]


class FlowRunner:
    def __init__(self, page: Any, base_url: str = "", *, config: dict[str, Any] | None = None,
                 observer: Any = None, shot_dir: Path | None = None):
        # shot_dir：逐步截图目录。每一步执行前截图，**执行成功时全部删除**、
        # 失败时保留失败步及之前的截图（报告要「失败步逐步骤截图」），
        # 避免把每次成功执行都堆成一大堆图片。
        self.shot_dir = Path(shot_dir) if shot_dir else None
        self.page = getattr(page, "_page", page)
        self.root_page = self.page
        self.base_url = base_url.rstrip("/")
        self.config = config or {}
        # 执行可视化钩子（可选）：observer.record(action, detail) 记录动作轨迹，
        # observer.capture_target(selector) 在定位前采集选择器指纹。观测失败绝不影响执行。
        self.observer = observer
        self.frame: Any = None
        self.variables: dict[str, Any] = dict(self.config.get("variables") or {})
        self.results: list[dict[str, Any]] = []
        self.console: list[str] = []
        self.websdk: list[str] = []
        self.downloads: list[Any] = []
        self.dialog_action = "dismiss"
        self.dialog_prompt = ""
        self.page.context.on("page", self._watch_page)
        for current in self.page.context.pages:
            self._watch_page(current)

    def _watch_page(self, page: Any) -> None:
        page.on("console", lambda message: self._console_message(message))
        page.on("dialog", lambda dialog: asyncio.create_task(self._handle_dialog(dialog)))
        page.on("download", lambda download: self.downloads.append(download))

    def _console_message(self, message: Any) -> None:
        text = str(message.text)
        self.console.append(f"{message.type}: {text}")
        prefix = str(self.config.get("websdk_prefix") or "[WebSDK]")
        if prefix and prefix in text:
            self.websdk.append(text)

    async def _handle_dialog(self, dialog: Any) -> None:
        if self.dialog_action == "accept":
            await dialog.accept(prompt_text=self.dialog_prompt)
        else:
            await dialog.dismiss()

    async def _locator(self, step: dict[str, Any]) -> Any:
        selector = str((step.get("element") or {}).get("selector") or "")
        if not selector or (step.get("element") or {}).get("unbound"):
            raise FlowBlocked("元素尚未绑定到元素库")
        # 定位前采集指纹：此刻元素必定在场，执行结束后页面可能已切走。
        if self.observer is not None:
            try:
                await self.observer.capture_target(selector)
            except Exception:  # noqa: BLE001 - 采集失败不影响执行
                pass
        return (self.frame or self.page).locator(selector)

    def _record(self, action: str, detail: str = "") -> None:
        """记录动作轨迹（观测信息，绝不抛错影响执行）。"""
        if self.observer is None:
            return
        try:
            self.observer.record(action, detail)
        except Exception:  # noqa: BLE001
            pass

    def _render(self, value: Any) -> Any:
        return _render_value(value, {**self.variables, "credentials": self.config.get("credentials") or {}})

    async def run(self, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for index, step in enumerate(steps, start=1):
            step = self._legacy_step(step)
            action = str(step.get("action") or "")
            started = time.monotonic()
            result = {"step_no": index, "action": action, "status": "PASSED", "duration_ms": 0}
            try:
                if action not in {"expect_url", "expect_visible", "press", "check", "uncheck"}:
                    validate_action(step)
                detail = await self._execute(step)
                if detail:
                    result.update(detail)
            except FlowBlocked as error:
                result.update(status="BLOCKED", error=str(error))
            except Exception as error:
                message = type(error).__name__ if action in {"execute_db", "execute_api", "input_text", "keyboard_input"} else f"{type(error).__name__}: {error}"
                result.update(status="FAILED", error=message[:300])
            result["duration_ms"] = int((time.monotonic() - started) * 1000)
            shot = await self._step_screenshot(index)
            if shot:
                result["screenshot"] = shot
                result["screenshot_step"] = index
            # 执行可视化：把这一步真实发生的动作写进轨迹（输入值不进轨迹，可能含口令）
            element = step.get("element") or {}
            detail = str(element.get("selector") or element.get("name") or "")
            self._record(action, detail if detail else str(step.get("value", ""))[:160])
            self.results.append(result)
            self.root_page._atp_flow_results = list(self.results)
            if result["status"] != "PASSED":
                exception = FlowBlocked if result["status"] == "BLOCKED" else AssertionError
                failure = exception(f"第 {index} 步 {action}：{result['error']}")
                failure.flow_results = list(self.results)
                raise failure
        return self.results

    async def _step_screenshot(self, index: int) -> str:
        """为第 index 步截图（尽力而为，失败不影响执行）。

        返回该图在后端可访问路径下的相对 URL；未启用逐步截图时返回空串。
        """
        if self.shot_dir is None:
            return ""
        page = self.page
        if getattr(page, "is_closed", lambda: False)():
            return ""
        try:
            self.shot_dir.mkdir(parents=True, exist_ok=True)
            target = self.shot_dir / f"step-{index:03d}.png"
            await page.screenshot(path=str(target), full_page=False)
            return f"/artifacts/{target.relative_to(_ARTIFACTS_ROOT()).as_posix()}"
        except Exception:  # noqa: BLE001 - 截图失败绝不影响执行
            return ""

    def keep_screenshots(self) -> None:
        """失败收尾：保留已截好的逐步截图（无需额外动作，仅标注语义）。"""
        return None

    def discard_screenshots(self) -> None:
        """成功收尾：删掉逐步截图，只保留执行器自己的最终截图。"""
        if self.shot_dir is None:
            return
        try:
            for path in self.shot_dir.glob("step-*.png"):
                path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _legacy_step(step: dict[str, Any]) -> dict[str, Any]:
        aliases = {"goto": "open", "fill": "input_text", "expect_text": "assert_contains_text"}
        action = step.get("action")
        return {**step, "action": aliases[action]} if action in aliases else step

    async def _execute(self, step: dict[str, Any]) -> dict[str, Any]:
        action = step["action"]
        value = self._render(step.get("value", ""))
        expected = self._render(step.get("expected", ""))
        if action == "open":
            url = str(value) if str(value).startswith(("http://", "https://")) else urljoin(self.base_url + "/", str(value).lstrip("/"))
            await self.page.goto(url)
        elif action == "wait":
            if isinstance(value, str) and not value.isdigit():
                await self.page.locator(value).wait_for()
            else:
                await self.page.wait_for_timeout(min(max(int(value), 0), 60000))
        elif action == "refresh":
            await self.page.reload()
        elif action == "expect_url":
            from playwright.async_api import expect
            await expect(self.page).to_have_url(str(expected))
        elif action == "expect_visible":
            from playwright.async_api import expect
            await expect((await self._locator(step))).to_be_visible()
        elif action == "press":
            await (await self._locator(step)).press(str(value))
        elif action in {"check", "uncheck"}:
            await getattr((await self._locator(step)), action)()
        elif action == "switch_page":
            pages = self.page.context.pages
            matched = pages[int(value)] if str(value).isdigit() and int(value) < len(pages) else None
            if matched is None:
                for candidate in pages:
                    if str(value) in candidate.url or str(value) == await candidate.title():
                        matched = candidate
                        break
            if matched is None:
                raise FlowBlocked("未找到指定页面")
            self.page, self.frame = matched, None
        elif action == "close_page":
            context = self.page.context
            await self.page.close()
            self.page = next((page for page in context.pages if not page.is_closed()), self.page)
            self.frame = None
        elif action == "close_browser":
            await self.page.context.close()
        elif action == "scroll_to_element":
            await (await self._locator(step)).scroll_into_view_if_needed()
        elif action in {"click", "double_click", "right_click", "hover"}:
            locator = (await self._locator(step))
            if action == "double_click":
                await locator.dblclick()
            elif action == "right_click":
                await locator.click(button="right")
            else:
                await getattr(locator, action)()
        elif action == "select_option":
            await (await self._locator(step)).select_option(str(value))
        elif action == "input_text":
            await (await self._locator(step)).fill(str(value))
        elif action == "keyboard_input":
            await self.page.keyboard.type(str(value))
        elif action == "keyboard_shortcut":
            await self.page.keyboard.press(str(value))
        elif action == "keyboard_down":
            await self.page.keyboard.down(str(value))
        elif action == "keyboard_up":
            await self.page.keyboard.up(str(value))
        elif action == "set_variable":
            self.variables[str(step["name"])] = value
        elif action in {"assert_text", "assert_text_absent", "assert_contains_text", "assert_not_contains_text"}:
            if action in {"assert_text", "assert_text_absent"} and not step.get("element"):
                matched = await self.page.get_by_text(str(expected), exact=True).count()
                condition = (matched > 0) if action == "assert_text" else (matched == 0)
                text = "页面精确文本存在" if matched else "页面精确文本不存在"
            else:
                text = await (await self._locator(step)).inner_text()
                condition = {"assert_text": text == str(expected), "assert_text_absent": text != str(expected),
                             "assert_contains_text": str(expected) in text, "assert_not_contains_text": str(expected) not in text}[action]
            assert condition, "文本断言不满足"
            return {"actual": text[:200]}
        elif action in {"assert_element_exists", "assert_element_absent"}:
            count = await (await self._locator(step)).count()
            assert (count > 0) == (action == "assert_element_exists"), "元素存在性断言不满足"
        elif action in {"assert_console", "assert_websdk_console"}:
            logs = self.websdk if action == "assert_websdk_console" else self.console
            assert any(str(expected) in line for line in logs), "控制台未出现预期文本"
            return {"actual": "命中控制台文本"}
        elif action == "switch_iframe":
            frame = self.page.frame(name=str(value)) or next((item for item in self.page.frames if str(value) in item.url), None)
            if frame is None:
                frame = await self.page.locator(str(value)).element_handle()
                frame = await frame.content_frame() if frame else None
            if frame is None:
                raise FlowBlocked("iframe 不存在")
            self.frame = frame
        elif action == "exit_iframe":
            self.frame = None
        elif action == "handle_alert":
            self.dialog_action = "accept" if str(value).lower() in {"accept", "确定"} else "dismiss"
            self.dialog_prompt = str(step.get("prompt") or "")
        elif action == "get_element_text":
            self.variables[str(step["name"])] = await (await self._locator(step)).inner_text()
            return {"actual": "文本已保存到变量"}
        elif action == "execute_api":
            return await self._api(step)
        elif action == "execute_db":
            return await self._db(step)
        elif action in {"upload_file", "upload_file_chooser", "upload_directory_chooser"}:
            upload_root = Path(str(self.config.get("upload_root") or UPLOAD_ROOT)).resolve()
            if action == "upload_directory_chooser":
                directory = Path(str(value)).expanduser().resolve()
                if not directory.is_relative_to(upload_root):
                    raise FlowBlocked("目录未经过平台暂存")
                if not directory.is_dir() or not any(path.is_file() for path in directory.rglob("*")):
                    raise FlowBlocked("上传目录不存在或为空")
                files: str | list[str] = str(directory)
            else:
                files = _file_paths(value)
                if any(not Path(path).is_relative_to(upload_root) for path in files):
                    raise FlowBlocked("文件未经过平台暂存")
            if action == "upload_file":
                await (await self._locator(step)).set_input_files(files)
            else:
                async with self.page.expect_file_chooser() as chooser:
                    await (await self._locator(step)).click()
                await (await chooser.value).set_files(files)
        elif action == "download_file":
            if not self.downloads:
                raise FlowBlocked("没有可保存的下载事件；请先触发下载")
            download = self.downloads.pop(0)
            if str(value) not in download.suggested_filename:
                raise AssertionError("下载文件名不符合预期")
            target_dir = Path(str(self.config.get("download_dir") or "outputs/aitestpilot/downloads")).resolve()
            target_dir.mkdir(parents=True, exist_ok=True)
            await download.save_as(target_dir / Path(download.suggested_filename).name)
            return {"actual": "下载完成"}
        elif ACTION_CATALOG[action]["external"]:
            plugin = PLUGINS.get(action)
            if plugin is None:
                raise FlowBlocked(f"{action} 尚未配置外部连接器")
            output = await plugin(step, self.config)
            if action == "assert_email_contains_text":
                assert str(expected) in str(output), "邮件未包含预期文本"
            elif step.get("name"):
                self.variables[str(step["name"])] = output
            return {"actual": "外部连接器执行完成"}
        return {}

    async def _api(self, step: dict[str, Any]) -> dict[str, Any]:
        request = self._render(step["request"])
        if not isinstance(request, dict):
            raise ValueError("request 必须是对象")
        method = str(request.get("method") or "GET").upper()
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
            raise ValueError("HTTP 方法非法")
        raw_url = str(request.get("url") or request.get("path") or "")
        url = raw_url if raw_url.startswith(("http://", "https://")) else urljoin(self.base_url + "/", raw_url.lstrip("/"))
        response = await self.page.context.request.fetch(url, method=method, headers=request.get("headers"), data=request.get("body"))
        expected = step.get("expect") or {}
        if "status" in expected and response.status != int(self._render(expected["status"])):
            raise AssertionError(f"HTTP 状态码 {response.status} 不符合预期")
        if "contains" in expected and str(self._render(expected["contains"])) not in await response.text():
            raise AssertionError("API 响应未包含预期文本")
        if step.get("capture"):
            payload = await response.json()
            for name, path in step["capture"].items():
                captured = _resolve_json_path(payload, str(path))
                if captured is _MISSING:
                    raise AssertionError(f"API 取值路径不存在：{path}")
                self.variables[name] = captured
        return {"actual": f"HTTP {response.status}"}

    async def _db(self, step: dict[str, Any]) -> dict[str, Any]:
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine

        sql = str(self._render(step["sql"])).strip()
        if not re.match(r"^SELECT\b", sql, flags=re.IGNORECASE) or ";" in sql.rstrip(";"):
            raise ValueError("DB 步骤只允许单条 SELECT 查询")
        url = str(self.config.get("db_url") or (self.config.get("credentials") or {}).get("ui_db_url") or "")
        if not url:
            raise FlowBlocked("项目未配置 UI 流程专用数据库连接")
        engine = create_async_engine(url)
        try:
            async with engine.connect() as connection:
                if url.startswith("sqlite"):
                    await connection.execute(text("PRAGMA query_only = ON"))
                rows = (await connection.execute(text(sql))).mappings().all()
            data = [dict(row) for row in rows[:100]]
            for name, path in (step.get("capture") or {}).items():
                captured = _resolve_json_path(data, str(path))
                if captured is _MISSING:
                    raise AssertionError(f"DB 取值路径不存在：{path}")
                self.variables[name] = captured
            expected = step.get("expect") or {}
            if "count" in expected:
                assert len(rows) == int(self._render(expected["count"])), "DB 行数不符合预期"
            return {"actual": f"返回 {len(rows)} 行"}
        finally:
            await engine.dispose()


async def run_flow(page: Any, steps: list[dict[str, Any]], base_url: str = "",
                   config: dict[str, Any] | None = None,
                   observer: Any = None) -> list[dict[str, Any]]:
    runner = FlowRunner(page, base_url, config=config, observer=observer)
    try:
        return await runner.run(steps)
    except BaseException as error:
        # 失败/阻塞时把已完成步骤与动作轨迹挂到异常上，调用方据此回传执行结果
        try:
            error.flow_results = list(runner.results)  # noqa: SLF001
            if observer is not None:
                error._atp_actions = list(getattr(observer, "actions", []) or [])  # noqa: SLF001
        except Exception:  # noqa: BLE001
            pass
        raise
