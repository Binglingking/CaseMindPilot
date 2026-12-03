"""执行录制器 — 全程录制执行过程，支持回放和分享。

录制内容：
- 视频：WebM 格式（Playwright 内置 video）
- Trace：Playwright Trace Viewer 兼容格式
- DOM 快照：每步执行前的页面结构
- 网络日志：HAR 格式
- 控制台日志：由 db_worker 已有逻辑捕获

使用方式：
    recorder = ExecutionRecorder(artifacts_dir)
    await recorder.start(context, page, run_id, case_id)
    # ... 执行步骤 ...
    await recorder.snapshot_dom(page, step_no)
    # ... 更多步骤 ...
    result = await recorder.stop()
"""
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class RecordingResult:
    """录制完成后的结果。"""
    video_path: str = ""
    video_url: str = ""
    trace_url: str = ""
    har_data: dict[str, Any] = field(default_factory=dict)
    dom_snapshots: list[dict[str, Any]] = field(default_factory=list)
    share_token: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_url": self.video_url,
            "trace_url": self.trace_url,
            "har_data": self.har_data,
            "dom_snapshots": self.dom_snapshots,
            "share_token": self.share_token,
        }


class ExecutionRecorder:
    """全量执行录制器。

    在 Playwright 执行过程中捕获视频、网络请求、DOM 快照，
    失败时可用于回放和分享给开发人员。
    """

    def __init__(self, artifacts_dir: Path):
        self.artifacts_dir = artifacts_dir
        self._video_path: Path | None = None
        self._trace_path: Path | None = None
        self._dom_snapshots: list[dict[str, Any]] = []
        self._network_entries: list[dict[str, Any]] = []
        self._run_id: str = ""
        self._case_id: str = ""
        self._started: bool = False

    async def start(
        self,
        context: Any,  # Playwright BrowserContext
        page: Any,      # Playwright Page
        run_id: str,
        case_id: str,
    ) -> None:
        """开始录制。

        Args:
            context: Playwright BrowserContext（用于 trace 和 video）
            page: Playwright Page（用于网络拦截和 DOM 快照）
            run_id: 执行 ID
            case_id: 用例 ID
        """
        self._run_id = run_id
        self._case_id = case_id
        self._started = True

        target_dir = self.artifacts_dir / "runs" / run_id / case_id
        target_dir.mkdir(parents=True, exist_ok=True)

        # 视频路径（Playwright 会在 context 关闭时自动生成）
        self._video_path = target_dir / "recording.webm"
        self._trace_path = target_dir / "trace.zip"

        # 启动网络拦截（HAR 格式）
        try:
            await page.route("**/*", self._make_route_handler())
        except Exception:
            pass  # 网络拦截非必须

    async def snapshot_dom(self, page: Any, step_no: int, step_action: str = "") -> None:
        """保存当前 DOM 快照。

        Args:
            page: Playwright Page
            step_no: 步骤序号
            step_action: 步骤描述
        """
        if not self._started:
            return

        try:
            html = await page.evaluate("""() => {
                // 只保留交互元素的结构信息
                const clone = document.documentElement.cloneNode(true);
                // 移除 script 和 style
                clone.querySelectorAll('script, style, noscript, iframe, svg').forEach(el => el.remove());
                return clone.outerHTML.substring(0, 50000);
            }""")
            url = page.url
            title = await page.title()

            self._dom_snapshots.append({
                "step_no": step_no,
                "action": step_action[:200],
                "url": url,
                "title": title,
                "html": html or "",
                "timestamp": datetime.utcnow().isoformat(),
            })
        except Exception:
            pass

    async def stop(self) -> RecordingResult:
        """停止录制，返回 RecordingResult。"""
        self._started = False

        video_url = ""
        if self._video_path and self._video_path.exists():
            video_url = self._to_url(self._video_path)

        trace_url = ""
        if self._trace_path and self._trace_path.exists():
            trace_url = self._to_url(self._trace_path)

        har_data = self._build_har()

        share_token = secrets.token_urlsafe(24)

        return RecordingResult(
            video_path=str(self._video_path) if self._video_path else "",
            video_url=video_url,
            trace_url=trace_url,
            har_data=har_data,
            dom_snapshots=self._dom_snapshots,
            share_token=share_token,
        )

    def _make_route_handler(self):
        """创建 Playwright 网络拦截处理器。"""
        async def handler(route: Any) -> None:
            try:
                request = route.request
                entry = {
                    "url": request.url,
                    "method": request.method,
                    "headers": dict(request.headers),
                    "timestamp": datetime.utcnow().isoformat(),
                    "resource_type": request.resource_type,
                }
                # 尝试获取响应
                try:
                    response = await route.fetch()
                    entry["status"] = response.status
                    entry["response_headers"] = dict(response.headers)
                    entry["response_size"] = len(await response.body()) if response else 0
                    await route.fulfill(response=response)
                except Exception:
                    entry["status"] = -1
                    entry["error"] = "fetch failed"
                    await route.continue_()
                self._network_entries.append(entry)
            except Exception:
                try:
                    await route.continue_()
                except Exception:
                    pass

        return handler

    def _build_har(self) -> dict[str, Any]:
        """构建 HAR 格式的网络日志。"""
        return {
            "log": {
                "version": "1.2",
                "creator": {"name": "AITestPilot", "version": "1.0"},
                "entries": self._network_entries,
            }
        }

    def _to_url(self, path: Path) -> str:
        return "/artifacts/" + path.relative_to(self.artifacts_dir).as_posix()


def generate_share_token() -> str:
    """生成分享 token。"""
    return secrets.token_urlsafe(24)