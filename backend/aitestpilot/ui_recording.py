"""Interactive Chromium recording sessions for UI flows."""
from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from backend.aitestpilot.action_catalog import ACTION_CATALOG, validate_action
from backend.aitestpilot.element_library import build_candidates
from backend.aitestpilot.flow_recipe import bind_steps_to_library


_CAPTURE_SCRIPT = r"""(() => {
  if (window.__atpRecordingInstalled) return;
  window.__atpRecordingInstalled = true;
  const css = (el) => {
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 5) {
      let part = el.tagName.toLowerCase();
      const testid = el.getAttribute('data-testid');
      if (testid) return '[data-testid="' + CSS.escape(testid) + '"]';
      const parent = el.parentElement;
      if (parent) {
        const siblings = [...parent.children].filter(child => child.tagName === el.tagName);
        if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(el) + 1) + ')';
      }
      parts.unshift(part); el = parent;
    }
    return parts.join(' > ');
  };
  const target = (el) => ({tag: el.tagName.toLowerCase(), id: el.id || '',
    testid: el.getAttribute('data-testid') || '', aria: el.getAttribute('aria-label') || '',
    name: el.getAttribute('name') || '', placeholder: el.getAttribute('placeholder') || '',
    text: (el.textContent || '').trim().slice(0, 60), cssPath: css(el),
    type: el.getAttribute('type') || ''});
  const emit = (action, el, value) => {
    if (!el || !el.tagName) return;
    window.__atpRecord({action, target: target(el), value, url: location.href}).catch(() => {});
  };
  document.addEventListener('click', event => emit('click', event.target.closest('button,a,input,select,[role=button],[role=link]') || event.target), true);
  document.addEventListener('dblclick', event => emit('double_click', event.target), true);
  document.addEventListener('contextmenu', event => emit('right_click', event.target), true);
  document.addEventListener('change', event => {
    const el = event.target;
    if (el.type === 'file') emit('upload_file', el, '{{file_path}}');
    else if (el.tagName === 'SELECT') emit('select_option', el, el.value);
    else if (el.matches('input,textarea')) emit('input_text', el, el.type === 'password' ? '{{credentials.password}}' : el.value);
  }, true);
  document.addEventListener('blur', event => {
    const el = event.target;
    if (el.matches && el.matches('input:not([type=file]),textarea'))
      emit('input_text', el, el.type === 'password' ? '{{credentials.password}}' : el.value);
  }, true);
  document.addEventListener('keydown', event => {
    if (['Control','Shift','Alt','Meta'].includes(event.key)) return;
    if (event.ctrlKey || event.altKey || event.metaKey) {
      const parts = [event.ctrlKey && 'Control', event.altKey && 'Alt', event.metaKey && 'Meta', event.shiftKey && 'Shift', event.key].filter(Boolean);
      window.__atpRecord({action:'keyboard_shortcut', value:parts.join('+'), url:location.href}).catch(() => {});
    } else if (['Enter','Escape','Tab'].includes(event.key))
      window.__atpRecord({action:'keyboard_shortcut', value:event.key, url:location.href}).catch(() => {});
  }, true);
  let hovered = '', lastHover = 0;
  document.addEventListener('mouseover', event => {
    const el = event.target.closest('[title],[role=menuitem]');
    if (el && Date.now() - lastHover > 700 && css(el) !== hovered) {
      hovered = css(el); lastHover = Date.now(); emit('hover', el);
    }
  }, true);
  const navigate = () => window.__atpRecord({action:'open', value:location.href, url:location.href}).catch(() => {});
  for (const method of ['pushState','replaceState']) {
    const original = history[method];
    history[method] = function(...args) { const result = original.apply(this, args); navigate(); return result; };
  }
  window.addEventListener('popstate', navigate);
  window.addEventListener('hashchange', navigate);
})()"""


class RecordingSession:
    def __init__(self, project_id: str, name: str, base_url: str, elements: list[dict[str, Any]],
                 viewport: dict[str, Any] | None = None):
        self.id = uuid4().hex
        self.project_id = project_id
        self.name = name
        self.base_url = base_url
        self.elements = elements
        # 录制视口：与项目测试环境配置一致，避免录制窗口与执行窗口尺寸来回跳
        vp = viewport if isinstance(viewport, dict) else {}
        self.viewport = {
            "width": int(vp.get("width") or 1440),
            "height": int(vp.get("height") or 900),
        }
        self.verified_targets: dict[tuple[str, str], dict[str, Any]] = {}
        self.steps: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.state = "STARTING"
        self.error = ""
        self.current_url = ""
        self.current_frame = ""
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.playwright: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        try:
            self.playwright = await async_playwright().start()
            # --window-size 让浏览器窗口一开就是目标尺寸（否则先按默认 1280x720 开、
            # 再被 viewport 撑大，视觉上就是"窗口跳一下"）。
            width, height = self.viewport["width"], self.viewport["height"]
            self.browser = await self.playwright.chromium.launch(
                headless=False,
                args=[f"--window-size={width},{height}"],
            )
            self.browser.on("disconnected", lambda: asyncio.create_task(self.append(
                {"action": "close_browser"}, captured=True)) if self.state == "RECORDING" else None)
            self.context = await self.browser.new_context(
                viewport={"width": width, "height": height},
                # 录制窗口不再额外受限：用户手改窗口大小时页面跟着变
                accept_downloads=True,
            )
            await self.context.expose_binding("__atpRecord", self._record_binding)
            await self.context.add_init_script(_CAPTURE_SCRIPT)
            self.context.on("page", self._watch_page)
            self.page = await self.context.new_page()
            await self.page.goto(self.base_url, wait_until="domcontentloaded")
            self.current_url = self.page.url
            self.state = "RECORDING"
            # 续录时已有步骤（含首个 open），不再重复补一条初始导航
            if not self.steps:
                await self.append({"action": "open", "value": self.current_url}, captured=True)
        except Exception as error:
            self.error = f"{type(error).__name__}: {error}"
            self.state = "ERROR"
            await self.close()
            raise

    def _watch_page(self, page: Any) -> None:
        page.on("framenavigated", lambda frame: asyncio.create_task(self._navigation(page, frame)))
        page.on("close", lambda: asyncio.create_task(self._page_closed(page)))
        page.on("dialog", lambda dialog: asyncio.create_task(self._dialog(dialog)))
        page.on("download", lambda download: asyncio.create_task(self.append(
            {"action": "download_file", "value": download.suggested_filename}, captured=True)))

    async def _navigation(self, page: Any, frame: Any) -> None:
        if frame != page.main_frame or self.state != "RECORDING" or not page.url.startswith(("http://", "https://")):
            return
        if not self.steps and self.current_url == page.url:
            return
        if self.steps and self.steps[-1].get("action") == "open" and self.steps[-1].get("value") == page.url:
            return
        if page != self.page:
            self.page = page
            await self.append({"action": "switch_page", "value": page.url}, captured=True)
        elif self.current_url == page.url:
            await self.append({"action": "refresh"}, captured=True)
        else:
            await self.append({"action": "open", "value": page.url}, captured=True)
        self.current_url = page.url

    async def _page_closed(self, page: Any) -> None:
        if self.state == "RECORDING":
            await self.append({"action": "close_page", "value": page.url}, captured=True)

    async def _dialog(self, dialog: Any) -> None:
        if self.state == "RECORDING":
            await self.append({"action": "handle_alert", "value": "dismiss"}, captured=True)
        await dialog.dismiss()

    async def _record_binding(self, source: dict[str, Any], event: dict[str, Any]) -> None:
        if self.state != "RECORDING" or not isinstance(event, dict):
            return
        action = str(event.get("action") or "")
        if action not in ACTION_CATALOG:
            return
        frame = source.get("frame")
        page = source.get("page")
        frame_url = frame.url if frame is not None and page is not None and frame != page.main_frame else ""
        if frame_url != self.current_frame:
            if self.current_frame:
                await self.append({"action": "exit_iframe"}, captured=True)
            if frame_url:
                await self.append({"action": "switch_iframe", "value": frame_url}, captured=True)
            self.current_frame = frame_url
        target = event.get("target")
        step: dict[str, Any] = {"action": action}
        if isinstance(target, dict):
            candidates = build_candidates(target)
            if not candidates:
                return
            step["element"] = {"selector": candidates[0]["selector"], "name": target.get("aria") or target.get("text") or target.get("name") or target.get("tag"),
                               "candidates": candidates, "page_url": event.get("url", "")}
            try:
                if frame is not None and await frame.locator(candidates[0]["selector"]).count() == 1:
                    key = (str(event.get("url") or ""), candidates[0]["selector"])
                    self.verified_targets[key] = dict(step["element"])
            except Exception:
                pass
        if event.get("value") is not None:
            step["value"] = str(event["value"])[:2048]
        if action == "open":
            self.current_url = str(event.get("url") or self.current_url)
        await self.append(step, captured=True)

    async def append(self, step: dict[str, Any], *, captured: bool = False) -> None:
        async with self.lock:
            if self.state not in {"RECORDING", "PAUSED"}:
                raise ValueError("录制会话已结束")
            if captured and self.state != "RECORDING":
                return
            if len(self.steps) >= 500:
                self.state = "PAUSED"
                self.error = "录制已达 500 步上限，请停止保存或删除不需要的步骤"
                return
            step = dict(step)
            step["step_no"] = len(self.steps) + 1
            validate_action(step)
            if step.get("element"):
                bound, warnings = bind_steps_to_library([step], self.elements)
                step = bound[0]
                self.warnings.extend(warnings)
            if self.steps and step["action"] in {"input_text", "open", "refresh"}:
                previous = self.steps[-1]
                if previous["action"] == step["action"] and previous.get("element") == step.get("element") and previous.get("value") == step.get("value"):
                    return
            if step["action"] == "double_click":
                for _ in range(2):
                    if self.steps and self.steps[-1]["action"] == "click" and (self.steps[-1].get("element") or {}).get("selector") == (step.get("element") or {}).get("selector"):
                        self.steps.pop()
            step["step_no"] = len(self.steps) + 1
            self.steps.append(step)

    def snapshot(self) -> dict[str, Any]:
        return {"id": self.id, "project_id": self.project_id, "name": self.name,
                "base_url": self.base_url, "state": self.state, "current_url": self.current_url,
                "steps": list(self.steps), "warnings": list(self.warnings[-50:]),
                "error": self.error, "created_at": self.created_at}

    async def close(self) -> None:
        if self.context:
            try:
                await self.context.close()
            except Exception:
                pass
            self.context = None
        if self.browser:
            try:
                await self.browser.close()
            except Exception:
                pass
            self.browser = None
        if self.playwright:
            try:
                await self.playwright.stop()
            except Exception:
                pass
            self.playwright = None


SESSIONS: dict[str, RecordingSession] = {}


def playwright_install_hint() -> str:
    """把浏览器缺失/无桌面等常见原因转成可执行指引（不含内部堆栈）。"""
    return ("请确认：① 已在后端虚拟环境执行 playwright install chromium；"
            "② 后端所在机器有图形桌面，能弹出浏览器窗口（远程/容器部署需改用本地后端）。")


def stable_key_for(page_url: str, selector: str) -> str:
    digest = hashlib.sha256(f"{page_url}\n{selector}".encode("utf-8")).hexdigest()[:16]
    return f"recorded.{digest}"
