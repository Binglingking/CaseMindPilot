"""Batch generation schemas.

A batch is a chat-driven generation request split into multiple
independent units. Each unit produces one output file (json for
testcase, md for xmind). Manifest lives at
`outputs/<kind>s/<project>/<batch_dir>/manifest.json`.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


BatchKind = Literal["testcase", "xmind"]
UnitStatus = Literal["pending", "running", "done", "failed"]
BatchStatus = Literal["draft", "running", "done", "failed", "partial"]


class BatchUnit(BaseModel):
    unit_id: str = Field(..., description="Stable id, used as filename prefix")
    name: str
    description: str = ""
    estimated_cases: int = 0
    status: UnitStatus = "pending"
    output_file: Optional[str] = None  # relative filename within batch dir
    error: Optional[str] = None
    llm_calls: int = 0
    duration_ms: int = 0
    case_count: int = 0  # actual cases generated (testcase only)
    node_count: int = 0  # node count for xmind only


class BatchManifest(BaseModel):
    batch_id: str
    project: str
    kind: BatchKind
    question: str
    batch_name: str  # folder name
    created_at: str
    updated_at: str
    status: BatchStatus = "draft"
    max_parallel: int = 1
    units: list[BatchUnit] = Field(default_factory=list)
    # raw mention payload re-runs need
    mentions: list[dict] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    llm_model: Optional[str] = None
    llm_base_url: Optional[str] = None
    error: Optional[str] = None
    # bug单#9: 用户确认后的需求大纲（xmind 流程），生成时注入约束；旧 manifest 无此字段走默认值
    outline: str = ""
    # bug单#9: 模块评审结果存档（AI 评审 + 用户补充意见），便于追溯
    unit_review: dict = Field(default_factory=dict)


class SplitDraft(BaseModel):
    """Splitter output before user confirmation. Not persisted."""
    question: str
    kind: BatchKind
    units: list[BatchUnit]
    rationale: str = ""
    fallback: bool = False  # true when splitter failed and we returned [single unit]


# ---- bug单#9：模块评审（unit review）schemas ----

class UnitIssue(BaseModel):
    """一条模块评审问题。"""
    unit_id: str = ""  # 关联模块；空表示全局问题
    severity: Literal["high", "medium", "low"] = "medium"
    type: str = ""  # coverage | granularity | overlap | dependency | naming | other
    comment: str = ""  # 问题描述
    suggestion: str = ""  # 优化建议


class UnitReview(BaseModel):
    """模块评审结果（AI 输出 + 用户可补充）。"""
    summary: str = ""
    overall_ok: bool = False  # true = 评审认为无需重新优化
    issues: list[UnitIssue] = Field(default_factory=list)
