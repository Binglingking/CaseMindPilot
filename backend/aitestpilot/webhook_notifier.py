"""Webhook 回调通知器 — 执行完成/Bug 创建/覆盖率下降时回调。

设计原则：
- 最多重试 3 次，指数退避（1s, 2s, 4s）
- 失败不影响主流程
- 支持 HMAC-SHA256 签名验证
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from datetime import datetime
from typing import Any

import httpx


class WebhookNotifier:
    """Webhook 回调通知器。

    使用方式：
        notifier = WebhookNotifier()
        await notifier.notify_run_complete(project_id, run, report)
        await notifier.notify_bug_created(project_id, bug)
        await notifier.notify_coverage_drop(project_id, coverage_data)
    """

    MAX_RETRIES = 3
    RETRY_BASE_DELAY = 1.0  # 秒

    async def _get_webhooks(self, project_id: str) -> list[dict[str, Any]]:
        """获取项目的所有已启用 Webhook 配置。"""
        try:
            from backend.db.engine import async_session_factory
            from backend.db.repository import Repository

            async with async_session_factory() as session:
                repo = Repository("webhook_configs", session)
                configs = await repo.list(project_id=project_id)
                return [
                    {
                        "id": c.id,
                        "url": getattr(c, "url", ""),
                        "events": getattr(c, "events", []),
                        "secret": getattr(c, "secret", ""),
                    }
                    for c in configs
                    if getattr(c, "enabled", True)
                ]
        except Exception:
            return []

    def _sign_payload(self, payload: bytes, secret: str) -> str:
        """生成 HMAC-SHA256 签名。"""
        if not secret:
            return ""
        return hmac.new(
            secret.encode("utf-8"), payload, hashlib.sha256
        ).hexdigest()

    async def _post_with_retry(
        self, url: str, payload: dict[str, Any], secret: str = ""
    ) -> bool:
        """带重试的 POST 请求。"""
        payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AITestPilot-Webhook/1.0",
        }
        if secret:
            headers["X-Webhook-Signature"] = f"sha256={self._sign_payload(payload_bytes, secret)}"

        last_error = ""
        for attempt in range(1, self.MAX_RETRIES + 1):
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    resp = await client.post(url, content=payload_bytes, headers=headers)
                    if 200 <= resp.status_code < 300:
                        return True
                    last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            except Exception as e:
                last_error = str(e)[:200]

            if attempt < self.MAX_RETRIES:
                await asyncio.sleep(self.RETRY_BASE_DELAY * (2 ** (attempt - 1)))

        return False

    async def _send_to_matching(
        self,
        project_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        """向匹配事件类型的 webhook 发送通知。返回成功发送数。"""
        webhooks = await self._get_webhooks(project_id)
        matching = [
            w for w in webhooks
            if not w["events"] or event_type in w["events"]
        ]
        if not matching:
            return 0

        results = await asyncio.gather(
            *[self._post_with_retry(w["url"], payload, w["secret"]) for w in matching],
            return_exceptions=True,
        )
        return sum(1 for r in results if r is True)

    # ---- 事件通知方法 ----

    async def notify_run_complete(
        self, project_id: str, run: Any, report: Any = None
    ) -> int:
        """执行完成后回调。

        Args:
            project_id: 项目 ID
            run: TestRun ORM 对象
            report: Report ORM 对象（可选）

        Returns:
            成功发送数
        """
        summary = json.loads(getattr(run, "summary_json", "{}") or "{}")
        payload = {
            "event": "run.completed",
            "timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data": {
                "run_id": run.id,
                "project_id": project_id,
                "name": getattr(run, "name", ""),
                "status": getattr(run, "status", ""),
                "execution_mode": getattr(run, "execution_mode", "full"),
                "triggered_by": getattr(run, "triggered_by", "manual"),
                "summary": summary,
                "report_url": getattr(report, "html_url", "") if report else "",
                "started_at": getattr(run, "started_at", ""),
                "finished_at": getattr(run, "finished_at", ""),
            },
        }
        return await self._send_to_matching(project_id, "run.completed", payload)

    async def notify_bug_created(self, project_id: str, bug: Any) -> int:
        """Bug 创建时回调。

        Args:
            project_id: 项目 ID
            bug: Bug ORM 对象

        Returns:
            成功发送数
        """
        payload = {
            "event": "bug.created",
            "timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data": {
                "bug_id": bug.id,
                "project_id": project_id,
                "title": getattr(bug, "title", ""),
                "description": getattr(bug, "description", ""),
                "severity": getattr(bug, "severity", "MAJOR"),
                "bug_type": getattr(bug, "bug_type", "FUNCTIONAL"),
                "status": getattr(bug, "status", "OPEN"),
                "ai_confidence": getattr(bug, "ai_confidence", 75),
                "created_at": getattr(bug, "created_at", ""),
            },
        }
        return await self._send_to_matching(project_id, "bug.created", payload)

    async def notify_bug_lifecycle(self, project_id: str, bug: Any, event_type: str) -> int:
        """M4-5：Bug 更新、复验、关闭等生命周期事件。"""
        allowed = {"bug.updated", "bug.verified", "bug.closed", "bug.reopened"}
        if event_type not in allowed:
            return 0
        payload = {
            "event": event_type,
            "timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data": {
                "bug_id": getattr(bug, "id", ""),
                "project_id": project_id,
                "title": getattr(bug, "title", ""),
                "status": getattr(bug, "status", ""),
                "assignee": getattr(bug, "assignee", ""),
                "verified_run_id": getattr(bug, "verified_run_id", ""),
                "updated_at": getattr(bug, "updated_at", ""),
            },
        }
        return await self._send_to_matching(project_id, event_type, payload)

    async def notify_coverage_drop(
        self, project_id: str, coverage_data: dict[str, Any]
    ) -> int:
        """覆盖率下降时回调。

        Args:
            project_id: 项目 ID
            coverage_data: 覆盖率数据（包含 mapping_rate, previous_rate 等）

        Returns:
            成功发送数
        """
        payload = {
            "event": "coverage.dropped",
            "timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data": {
                "project_id": project_id,
                "current_rate": coverage_data.get("mapping_rate", 0),
                "previous_rate": coverage_data.get("previous_rate", 0),
                "drop_amount": coverage_data.get("drop_amount", 0),
                "test_points_total": coverage_data.get("test_point_total", 0),
                "mapped_test_points": coverage_data.get("mapped_test_point_total", 0),
            },
        }
        return await self._send_to_matching(project_id, "coverage.dropped", payload)

    async def notify_all(
        self, project_id: str, event_type: str, data: dict[str, Any]
    ) -> int:
        """通用通知方法。

        Args:
            project_id: 项目 ID
            event_type: 事件类型字符串
            data: 事件数据

        Returns:
            成功发送数
        """
        payload = {
            "event": event_type,
            "timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data": data,
        }
        return await self._send_to_matching(project_id, event_type, payload)


# 模块级单例
_notifier: WebhookNotifier | None = None


def get_notifier() -> WebhookNotifier:
    """获取全局 WebhookNotifier 单例。"""
    global _notifier
    if _notifier is None:
        _notifier = WebhookNotifier()
    return _notifier
