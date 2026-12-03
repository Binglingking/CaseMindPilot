"""API v1 认证中间件 — API Key 验证。

提供 `require_api_key` 依赖注入，从 X-API-Key 请求头验证 API Key。
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from fastapi import Depends, HTTPException, Request

from backend.db.engine import async_session_factory
from backend.db.repository import Repository

HEADER_API_KEY = "X-API-Key"


async def _extract_api_key(request: Request) -> str:
    """从请求头提取 API Key 原始值。"""
    key = request.headers.get(HEADER_API_KEY, "")
    if not key:
        raise HTTPException(status_code=401, detail="API Key required. Pass X-API-Key header.")
    return key.strip()


def hash_key(raw_key: str) -> str:
    """对 API Key 做 SHA256 哈希。"""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


async def verify_api_key(
    request: Request,
    raw_key: str = Depends(_extract_api_key),
) -> dict[str, Any]:
    """验证 API Key 并返回 key 记录字典。

    用法：
        @router.get("/v1/...")
        async def handler(api_key: dict = Depends(verify_api_key)):
            ...

    返回的字典包含：
        - id: 密钥 ID
        - project_id: 关联项目 ID
        - permissions: 权限列表 ["read", "write", "admin"]
        - name: 密钥名称
    """
    key_hash = hash_key(raw_key)

    async with async_session_factory() as session:
        repo = Repository("api_keys", session)
        # 查找匹配的 API Key（list 返回所有，手动过滤）
        all_keys = await repo.list()
        for k in all_keys:
            stored_hash = getattr(k, "key_hash", "")
            enabled = getattr(k, "enabled", True)
            if stored_hash == key_hash and enabled:
                # 更新最后使用时间
                await repo.update(k.id, {
                    "last_used_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
                return {
                    "id": k.id,
                    "project_id": getattr(k, "project_id", ""),
                    "permissions": getattr(k, "permissions", ["read"]) or ["read"],
                    "name": getattr(k, "name", ""),
                }

    raise HTTPException(status_code=403, detail="Invalid or disabled API Key.")


def require_permission(*required: str):
    """生成权限检查依赖。

    用法：
        @router.get("/v1/...")
        async def handler(api_key: dict = Depends(require_permission("read", "write"))):
            ...
    """
    async def check(
        request: Request,
        raw_key: str = Depends(_extract_api_key),
    ) -> dict[str, Any]:
        api_key = await verify_api_key(request, raw_key)
        user_perms = set(api_key.get("permissions", []))
        if not user_perms.intersection(required) and "admin" not in user_perms:
            raise HTTPException(status_code=403, detail=f"Insufficient permissions. Required: {required}")
        return api_key
    return check