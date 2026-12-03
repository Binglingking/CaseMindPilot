"""特性开关（feature flags）读写接口。

全局开关，所有项目共享；持久化到 memory/_global/features.json。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend import config as _cfg
from backend.config import Features, settings
from backend.services import feature_store


router = APIRouter()


def _load_features() -> Features:
    """从统一 feature_store 读取（Redis L1 → 文件 L2）。

    保留函数名不变以最小化对调用方的影响；实际后端已切到 feature_store。
    """
    return feature_store.load_features()


def _save_features(features: Features) -> None:
    """写文件 + 主动失效 Redis 缓存。"""
    feature_store.save_features(features)


def get_runtime_features() -> Features:
    """供其他服务读取当前生效的 features（Redis 命中直返，未命中回文件）。

    其他模块用这个函数而不是直接读 settings.features，因为磁盘/Redis 值可能被用户改过。
    """
    return feature_store.load_features()


class FeaturesUpdateBody(BaseModel):
    """PUT 请求体——支持部分更新，只提供要改的字段即可。"""
    enable_knowledge_extraction: bool | None = None
    enable_hybrid_retrieval: bool | None = None
    enable_case_gen_pipeline: bool | None = None
    enable_coverage_report: bool | None = None
    enable_conflict_detection: bool | None = None
    enable_feedback_loop: bool | None = None
    enable_reranker: bool | None = None
    enable_legacy_style_reference: bool | None = None
    enable_legacy_inference: bool | None = None
    enable_legacy_inference_auto_accept: bool | None = None
    enable_feishu_integration: bool | None = None
    enable_aitestpilot: bool | None = None
    # ---- AITestPilot 子功能开关 ----
    enable_atp_self_healing: bool | None = None
    enable_atp_dual_mode: bool | None = None
    enable_atp_bug_clustering: bool | None = None
    enable_atp_session_replay: bool | None = None
    enable_atp_root_cause: bool | None = None
    enable_atp_risk_driven: bool | None = None
    enable_atp_ci_integration: bool | None = None
    enable_atp_api_platform: bool | None = None


@router.get("/features")
def read_features():
    return _load_features().model_dump()


@router.put("/features")
def update_features(body: FeaturesUpdateBody):
    current = _load_features()
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(400, "至少需要提供一个字段")
    merged = current.model_copy(update=updates)
    _save_features(merged)
    return merged.model_dump()


# ---- LLM 模型列表（全量更新，bug单#6） --------------------------------------
#
# 存 global_settings 表 key='llm_models'，value={"models": [...]}。
# 空列表/未配置时前端回退内置默认值（llmModels.js）。

_LLM_MODELS_KEY = "llm_models"


def _load_llm_models() -> list[str]:
    try:
        from backend.db.models import GlobalSetting
        from backend.db.session import session_scope
        with session_scope() as s:
            row = s.get(GlobalSetting, _LLM_MODELS_KEY)
            if row and isinstance(row.value, dict):
                models = row.value.get("models")
                if isinstance(models, list):
                    return [str(m).strip() for m in models if str(m).strip()]
    except Exception:
        pass
    return []


def _save_llm_models(models: list[str]) -> None:
    from datetime import datetime, timezone

    from backend.db.models import GlobalSetting
    from backend.db.session import session_scope
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with session_scope() as s:
        row = s.get(GlobalSetting, _LLM_MODELS_KEY)
        if row is None:
            s.add(GlobalSetting(key=_LLM_MODELS_KEY, value={"models": models}, updated_at=now))
        else:
            row.value = {"models": models}
            row.updated_at = now


class LlmModelsUpdateBody(BaseModel):
    """PUT 请求体——全量替换模型列表。"""
    models: list[str]


@router.get("/llm-models")
def read_llm_models():
    return {"models": _load_llm_models()}


@router.put("/llm-models")
def update_llm_models(body: LlmModelsUpdateBody):
    # 全量替换：trim → 去空 → 去重（保序）
    cleaned: list[str] = []
    seen: set[str] = set()
    for m in body.models:
        name = str(m or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        cleaned.append(name)
    if not cleaned:
        raise HTTPException(400, "模型列表不能为空")
    _save_llm_models(cleaned)
    return {"models": cleaned}


# ---- 图片识别模型（视觉兜底，bug单#29） ---------------------------------------
#
# 存 global_settings 表 key='image_model'，value={"model": "<模型ID>"}。
# 空串/未配置 = 不启用；llm.py 在「所选模型不支持图片输入」错误分支读取并重试。

_IMAGE_MODEL_KEY = "image_model"


def get_image_model() -> str:
    """读取图片识别模型配置；未配置/读取失败返回 ""（等价不启用）。"""
    try:
        from backend.db.models import GlobalSetting
        from backend.db.session import session_scope
        with session_scope() as s:
            row = s.get(GlobalSetting, _IMAGE_MODEL_KEY)
            if row and isinstance(row.value, dict):
                return str(row.value.get("model") or "").strip()
    except Exception:
        pass
    return ""


def _save_image_model(model: str) -> None:
    from datetime import datetime, timezone

    from backend.db.models import GlobalSetting
    from backend.db.session import session_scope
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with session_scope() as s:
        row = s.get(GlobalSetting, _IMAGE_MODEL_KEY)
        if row is None:
            s.add(GlobalSetting(key=_IMAGE_MODEL_KEY, value={"model": model}, updated_at=now))
        else:
            row.value = {"model": model}
            row.updated_at = now


class ImageModelUpdateBody(BaseModel):
    """PUT 请求体——空串/None = 清空（不启用）。"""
    model: str | None = None


@router.get("/image-model")
def read_image_model():
    return {"model": get_image_model()}


@router.put("/image-model")
def update_image_model(body: ImageModelUpdateBody):
    model = str(body.model or "").strip()
    # 不做模型白名单校验：列表可后改，只由前端限制候选
    _save_image_model(model)
    return {"model": model}
