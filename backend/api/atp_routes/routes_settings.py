"""ATP 设置 API — /api/atp/settings

提供 LLM 配置同步端点，与 CaseMind 共享同一套 OpenRouter 授权。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request

from backend.db import get_db, Repository
from backend.core.llm import _resolve_api_key

log = logging.getLogger(__name__)

router = APIRouter()


@router.get("/settings/llm")
async def read_llm_config():
    """读取当前生效的 LLM 配置（不含 API Key 明文）。

    供前端各 AI 页面显示「当前模型」徽标。解析优先级与
    core.llm.get_llm_config 一致：ATP Settings 表最后一行 > config.py 默认值。
    """
    from backend.config import settings as app_settings

    model = ""
    base_url = ""
    api_key_configured = False

    async for db in get_db():
        try:
            repo = Repository("settings", db)
            rows = await repo.list()
            if rows:
                s = rows[-1]
                model = (getattr(s, "model", "") or "").strip()
                base_url = (getattr(s, "base_url", "") or "").strip()
                api_key_configured = bool((getattr(s, "api_key_ref", "") or "").strip())
        except Exception as e:
            log.exception("读取 LLM 配置失败")
            raise HTTPException(500, f"读取设置失败: {e}")

    return {
        "model": model or app_settings.default_model,
        "base_url": base_url or app_settings.default_openrouter_base,
        "api_key_configured": api_key_configured,
    }


@router.put("/settings/llm")
async def save_llm_config(req: Request):
    """同步 LLM 配置到 ATP Settings 表。

    前端在「设置」页保存 LLM 配置时调用此端点，
    将 base_url / model / api_key 写入 ATP Settings 表，
    使 AITestPilot 的所有 AI 功能（用例生成、需求解析、
    根因分析等）都能使用同一套 API Key。

    请求体：
        {
            "base_url": "https://openrouter.ai/api/v1",
            "model": "anthropic/claude-sonnet-4.5",
            "api_key_ref": "sk-or-v1-xxx"  // 或环境变量引用 ${env:OPENROUTER_API_KEY}
        }
    """
    try:
        body = await req.json()
    except Exception:
        raise HTTPException(400, "请求体不是合法 JSON")

    base_url = (body.get("base_url") or "").strip()
    model = (body.get("model") or "").strip()
    api_key_ref = (body.get("api_key_ref") or "").strip()

    async for db in get_db():
        repo = Repository("settings", db)
        existing = await repo.list()

        data = {
            "base_url": base_url,
            "model": model,
            "api_key_ref": api_key_ref,
        }

        try:
            if existing:
                # 更新已有记录
                s = existing[-1]
                await repo.update(s.id, data)
                return {"status": "updated", "id": s.id}
            else:
                # 新建记录
                from ._helpers import _uid
                data["id"] = _uid()
                obj = await repo.create(data)
                return {"status": "created", "id": obj.id}
        except HTTPException:
            raise
        except Exception as e:
            log.exception("保存 LLM 配置失败")
            raise HTTPException(500, f"保存设置失败: {e}")