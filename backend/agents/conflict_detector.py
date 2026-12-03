"""ConflictDetector — 跨文档需求冲突检测 Agent。

流程（增量友好）：
  1. 载入项目全部 KP，过滤掉 orphan 与低噪类型（api_spec / data_field）。
  2. 按 `module` 分桶（冲突大概率在同模块）；空/未分类 KP 归入 "_none_" 桶单独处理。
  3. 按模块或共同别名找候选，使用余弦相似度缩小范围，排除相同文本。
  4. 去掉已在 conflict_store 里记录过的 (a,b) 对，避免重复建档。
  5. 把候选对喂给 LLM 批量裁判（单次请求多对），严格 JSON 输出。
  6. is_conflict=True 的对，生成 ConflictPair 并 upsert。

feature flag 检查留给上层（routes_conflict / conflict_service），本 Agent 只做纯逻辑。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from backend.agents.base import load_prompt
from backend.core import conflict_store
from backend.core import embeddings as _emb_mod
from backend.core import kp_store
from backend.core import llm as _llm_mod
from backend.core.llm import LLMConfig, SchemaValidationError, parse_with_schema
from backend.core.timeutil import utc_iso_z
from backend.schemas.conflict import (
    ConflictJudgeOutput,
    ConflictPair,
)
from backend.schemas.knowledge_point import KnowledgePoint


logger = logging.getLogger(__name__)

DETECTOR_VERSION = "v2"

# 进入候选相似度的区间
SIM_LOW_DEFAULT = 0.75
SIM_HIGH_DEFAULT = 1.0

# LLM 一次最多判多少对（控制 token 预算）
JUDGE_BATCH = 12

# 哪些 KP 类型参与冲突检测——其余类型很少出现需求冲突
ELIGIBLE_TYPES = {
    "business_rule", "input_constraint", "boundary",
    "exception_flow", "acceptance_criteria",
}


DEFAULT_JUDGE_SYS = (
    "你是资深需求评审员。用户会给你若干 <A,B> 知识点对，来源可能相同。"
    "请逐一判断它们是否在描述同一事物时相互冲突（数值/枚举/规则/流程/验收标准）。"
    "注意：语义等价或互补都不算冲突；仅当 A 与 B 同时成立会导致测试结论冲突时，才判冲突。"
    "严格按 JSON 返回 {\"items\":[{...}, ...]}，每项必须原样回传对应 pair_id。"
)


# ---- 数据结构 ---------------------------------------------------------------

@dataclass
class DetectStats:
    total_kps: int = 0
    eligible_kps: int = 0
    candidate_pairs: int = 0
    judged_pairs: int = 0
    new_conflicts: int = 0
    skipped_existing: int = 0
    unjudged_pairs: int = 0


@dataclass
class _Candidate:
    a: KnowledgePoint
    b: KnowledgePoint
    sim: float


# ---- 内部辅助 --------------------------------------------------------------

def _now_iso() -> str:
    return utc_iso_z()


def _filter_kps(kps: list[KnowledgePoint]) -> list[KnowledgePoint]:
    return [kp for kp in kps if not kp.orphan and kp.type in ELIGIBLE_TYPES]


def matches_current(conflict: ConflictPair, active: dict[str, KnowledgePoint]) -> bool:
    points = [active.get(kp_id) for kp_id in conflict.kp_ids]
    if any(point is None or point.orphan for point in points):
        return False
    if conflict.kp_contents and conflict.kp_contents != [point.content for point in points]:
        return False
    return not conflict.kp_versions or conflict.kp_versions == [point.doc_version for point in points]


def _group_by_module(kps: list[KnowledgePoint]) -> dict[str, list[KnowledgePoint]]:
    buckets: dict[str, list[KnowledgePoint]] = {}
    for kp in kps:
        key = (kp.module or "").strip() or "_none_"
        buckets.setdefault(key, []).append(kp)
    return buckets


def _pairs_from_bucket(
    bucket: list[KnowledgePoint],
    *,
    sim_low: float,
    sim_high: float,
    existing_keys: set[tuple[str, str]],
) -> list[_Candidate]:
    n = len(bucket)
    if n < 2:
        return []
    texts = [kp.content for kp in bucket]
    vecs = _emb_mod.embed(texts)                   # (n, d) 归一化
    sims = vecs @ vecs.T                           # cosine via dot
    out: list[_Candidate] = []
    for i in range(n):
        for j in range(i + 1, n):
            s = float(sims[i, j])
            if s < sim_low or (sim_high < 1.0 and s >= sim_high):
                continue
            a, b = bucket[i], bucket[j]
            if " ".join(a.content.split()).casefold() == " ".join(b.content.split()).casefold():
                continue
            key = conflict_store.pair_key(a.kp_id, b.kp_id)
            if key in existing_keys:
                continue
            out.append(_Candidate(a=a, b=b, sim=s))
    # 相似度高的优先（更像值得审的冲突）
    out.sort(key=lambda c: -c.sim)
    return out


def _format_judge_prompt(cands: list[_Candidate]) -> str:
    lines = ["请逐对判断是否冲突，items 长度必须等于输入对数。\n\n候选对列表："]
    for i, c in enumerate(cands):
        lines.append(
            f"\n--- 第 {i+1} 对 --- pair_id=P{i+1}\n"
            f"A. kp_id={c.a.kp_id}  module={c.a.module}  type={c.a.type}\n"
            f"   来源={c.a.source.file}  版本={c.a.doc_version}  内容: {c.a.content}\n"
            f"B. kp_id={c.b.kp_id}  module={c.b.module}  type={c.b.type}\n"
            f"   来源={c.b.source.file}  版本={c.b.doc_version}  内容: {c.b.content}\n"
        )
    lines.append(
        '\n请返回 JSON：{"items":[{"pair_id":"P1","is_conflict":true/false,'
        '"type":"numeric|enum|rule|flow|acceptance|other",'
        '"severity":"high|medium|low","description":"一句话诊断","evidence":"关键片段"}, ...]}'
    )
    return "\n".join(lines)


def _infer_severity(kp_a: KnowledgePoint, kp_b: KnowledgePoint,
                    llm_severity: str) -> str:
    """LLM 给的 severity 优先；它返回 "" / 不合法值时按类型兜底。"""
    if llm_severity in ("high", "medium", "low"):
        return llm_severity
    high_types = {"business_rule", "acceptance_criteria"}
    if kp_a.type in high_types or kp_b.type in high_types:
        return "high"
    return "medium"


# ---- Agent ----------------------------------------------------------------

class ConflictDetector:
    """线程内同步检测器。单个项目一次调用扫完。"""

    def __init__(self, project: str):
        self.project = project

    def detect(
        self,
        llm_cfg: LLMConfig,
        *,
        sim_low: float = SIM_LOW_DEFAULT,
        sim_high: float = SIM_HIGH_DEFAULT,
        modules: Optional[list[str]] = None,
    ) -> tuple[list[ConflictPair], DetectStats]:
        """运行检测，返回 (本次新增的冲突列表, 统计)。

        - `modules` 若给定，只处理这些模块（其余跳过）。
        - 新增冲突会直接持久化进 conflict_store。
        - 已存在的对直接跳过，不重复判。
        """
        stats = DetectStats()
        kps_all = kp_store.load_all(self.project)
        stats.total_kps = len(kps_all)
        kps = _filter_kps(kps_all)
        if modules:
            mset = set(modules)
            kps = [kp for kp in kps if (kp.module or "") in mset]
        stats.eligible_kps = len(kps)
        if len(kps) < 2:
            return [], stats

        current_points = {kp.kp_id: kp for kp in kps_all}
        existing_keys = {conflict_store.pair_key(*record.kp_ids) for record in conflict_store.load_all(self.project)
                         if matches_current(record, current_points)}

        # --- 候选对 ---
        candidates: list[_Candidate] = []
        buckets = list(_group_by_module(kps).values())
        alias_buckets: dict[str, list[KnowledgePoint]] = {}
        for kp in kps:
            for alias in {value.strip().casefold() for value in kp.aliases if len(value.strip()) >= 2}:
                alias_buckets.setdefault(alias, []).append(kp)
        buckets.extend(bucket for bucket in alias_buckets.values() if len({kp.module for kp in bucket}) > 1)
        seen = set(existing_keys)
        for bucket in buckets:
            cands = _pairs_from_bucket(
                bucket,
                sim_low=sim_low, sim_high=sim_high,
                existing_keys=seen,
            )
            candidates.extend(cands)
            seen.update(conflict_store.pair_key(candidate.a.kp_id, candidate.b.kp_id) for candidate in cands)
        stats.candidate_pairs = len(candidates)
        if not candidates:
            return [], stats

        # --- LLM 裁判（分批） ---
        new_conflicts: list[ConflictPair] = []
        sys_prompt = load_prompt("detect/conflict.txt") or DEFAULT_JUDGE_SYS

        for start in range(0, len(candidates), JUDGE_BATCH):
            batch = candidates[start:start + JUDGE_BATCH]
            messages = [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": _format_judge_prompt(batch)},
            ]
            try:
                raw = _llm_mod.chat(
                    messages=messages, cfg=llm_cfg,
                    temperature=0.1, json_mode=True,
                )
            except Exception as e:
                logger.warning("conflict judge LLM call failed: %r", e)
                continue

            try:
                parsed: ConflictJudgeOutput = parse_with_schema(
                    raw, ConflictJudgeOutput,
                    retry_cfg=llm_cfg, retry_messages=messages, max_retries=1,
                )
            except SchemaValidationError as e:
                logger.warning("conflict judge schema invalid: %s", e.validation_error)
                continue

            by_pair = {}
            duplicate_ids = set()
            for item in parsed.items:
                if item.pair_id in by_pair:
                    duplicate_ids.add(item.pair_id)
                by_pair[item.pair_id] = item
            for pos, cand in enumerate(batch, 1):
                pair_id = f"P{pos}"
                item = by_pair.get(pair_id)
                if item is None or pair_id in duplicate_ids:
                    continue
                stats.judged_pairs += 1
                if not item.is_conflict:
                    continue
                cid = conflict_store.next_conflict_id(self.project)
                cp = ConflictPair(
                    conflict_id=cid,
                    kp_ids=list(conflict_store.pair_key(cand.a.kp_id, cand.b.kp_id)),
                    type=item.type,
                    severity=_infer_severity(cand.a, cand.b, item.severity),
                    module=cand.a.module or cand.b.module,
                    description=item.description or f"{cand.a.kp_id} 与 {cand.b.kp_id} 可能冲突",
                    evidence=item.evidence or None,
                    detected_at=_now_iso(),
                    detector_version=DETECTOR_VERSION,
                    kp_contents=[cand.a.content, cand.b.content],
                    kp_versions=[cand.a.doc_version, cand.b.doc_version],
                )
                # 需要 kp_ids 的顺序与 kp_contents 对齐
                ordered = conflict_store.pair_key(cand.a.kp_id, cand.b.kp_id)
                if ordered[0] == cand.b.kp_id:
                    cp.kp_contents = [cand.b.content, cand.a.content]
                    cp.kp_versions = [cand.b.doc_version, cand.a.doc_version]
                conflict_store.upsert_one(self.project, cp)
                new_conflicts.append(cp)

        stats.new_conflicts = len(new_conflicts)
        stats.skipped_existing = len(existing_keys)
        stats.unjudged_pairs = len(candidates) - stats.judged_pairs
        return new_conflicts, stats
