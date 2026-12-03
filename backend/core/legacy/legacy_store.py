"""legacy/ 目录的读写门面（SQLite）。

原始上传文件仍保存在文件系统（raw/ 子目录）；
所有结构化元数据从 DB 的 legacy_* 表读写。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from sqlalchemy import delete, select

from backend.core.project import project_manager
from backend.db.models import (
    InferredKP,
    LegacyCase,
    LegacyCaseFile,
    LegacyColumnMapping,
    LegacyStyleProfile,
    LegacyXMindFile,
    LegacyXMindTree,
    Project,
)
from backend.db.session import session_scope
from backend.schemas.column_mapping import ProjectColumnMappingStore
from backend.schemas.inferred_kp import InferredKnowledgePoint
from backend.schemas.legacy_case import LegacyCase as LegacyCaseSchema
from backend.schemas.legacy_case import LegacyCaseFile as LegacyCaseFileSchema
from backend.schemas.legacy_xmind import LegacyXMindTree as LegacyXMindTreeSchema
from backend.schemas.style_profile import StyleProfile


# ---- 路径 ----

def legacy_dir(project: str) -> Path:
    d = project_manager.mem_dir(project) / "legacy"
    d.mkdir(parents=True, exist_ok=True)
    (d / "cases").mkdir(parents=True, exist_ok=True)
    (d / "xmind").mkdir(parents=True, exist_ok=True)
    (d / "raw").mkdir(parents=True, exist_ok=True)
    return d


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


# ---- 原始文件保存 ----

def save_raw(project: str, file_id: str, original: Path) -> Path:
    target = legacy_dir(project) / "raw" / f"{file_id}{original.suffix.lower()}"
    shutil.copyfile(original, target)
    return target


def get_raw_path(project: str, file_id: str, ext: str) -> Path | None:
    p = legacy_dir(project) / "raw" / f"{file_id}{ext.lower()}"
    return p if p.exists() else None


# ---- 历史用例 ----

def list_case_files(project: str) -> list[LegacyCaseFileSchema]:
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(LegacyCaseFile).where(LegacyCaseFile.project == project)
            ).all()
        out: list[LegacyCaseFileSchema] = []
        for row in rows:
            try:
                out.append(LegacyCaseFileSchema.model_validate(row.payload))
            except Exception:
                continue
        return out
    except Exception:
        return []


def save_case_files_index(project: str, files: list[LegacyCaseFileSchema]) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        session.execute(delete(LegacyCaseFile).where(LegacyCaseFile.project == project))
        session.flush()
        for f in files:
            session.add(LegacyCaseFile(
                project=project, file_id=f.file_id, name=f.name, ext=f.ext,
                size=f.size, mtime=f.mtime, uploaded_at=f.uploaded_at,
                case_count=f.case_count, analyzed=f.analyzed,
                analyzed_at=f.analyzed_at, payload=f.model_dump(),
            ))


def upsert_case_file(project: str, meta: LegacyCaseFileSchema, cases: list[LegacyCaseSchema]) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        # 先删旧 cases（避免 FK 冲突）
        session.execute(
            delete(LegacyCase).where(
                LegacyCase.project == project,
                LegacyCase.file_id == meta.file_id,
            )
        )
        # upsert case file
        row = session.get(LegacyCaseFile, {"project": project, "file_id": meta.file_id})
        if row is not None:
            session.delete(row)
            session.flush()
        session.add(LegacyCaseFile(
            project=project, file_id=meta.file_id, name=meta.name, ext=meta.ext,
            size=meta.size, mtime=meta.mtime, uploaded_at=meta.uploaded_at,
            case_count=meta.case_count, analyzed=meta.analyzed,
            analyzed_at=meta.analyzed_at, payload=meta.model_dump(),
        ))
        session.flush()
        # replace cases
        for idx, c in enumerate(cases):
            session.add(LegacyCase(
                project=project, file_id=meta.file_id, case_idx=idx,
                case_id=c.case_id, module=c.module, sub_item=c.sub_item,
                priority=c.priority, case_type=c.case_type,
                source_row=c.source_row, payload=c.model_dump(),
            ))


def load_cases(project: str, file_id: str) -> list[LegacyCaseSchema]:
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(LegacyCase)
                .where(LegacyCase.project == project, LegacyCase.file_id == file_id)
                .order_by(LegacyCase.case_idx)
            ).all()
        out: list[LegacyCaseSchema] = []
        for row in rows:
            try:
                out.append(LegacyCaseSchema.model_validate(row.payload))
            except Exception:
                continue
        return out
    except Exception:
        return []


def delete_case_file(project: str, file_id: str) -> None:
    with session_scope() as session:
        session.execute(
            delete(LegacyCase).where(
                LegacyCase.project == project, LegacyCase.file_id == file_id
            )
        )
        session.execute(
            delete(LegacyCaseFile).where(
                LegacyCaseFile.project == project, LegacyCaseFile.file_id == file_id
            )
        )


def all_cases(project: str) -> list[LegacyCaseSchema]:
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(LegacyCase).where(LegacyCase.project == project)
            ).all()
        out: list[LegacyCaseSchema] = []
        for row in rows:
            try:
                out.append(LegacyCaseSchema.model_validate(row.payload))
            except Exception:
                continue
        return out
    except Exception:
        return []


# ---- 历史 XMind ----

def list_xmind_files(project: str) -> list[dict]:
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(LegacyXMindFile).where(LegacyXMindFile.project == project)
            ).all()
        return [
            {
                "file_id": r.file_id, "name": r.name, "ext": r.ext,
                "size": r.size, "mtime": r.mtime, "uploaded_at": r.uploaded_at,
                "node_count": r.node_count, "analyzed": r.analyzed,
                "analyzed_at": r.analyzed_at,
            }
            for r in rows
        ]
    except Exception:
        return []


def save_xmind_files_index(project: str, files: list[dict]) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        session.execute(delete(LegacyXMindFile).where(LegacyXMindFile.project == project))
        for f in files:
            session.add(LegacyXMindFile(
                project=project, file_id=f.get("file_id", ""),
                name=f.get("name", ""), ext=f.get("ext", ""),
                size=f.get("size", 0), mtime=f.get("mtime", 0.0),
                uploaded_at=f.get("uploaded_at", ""),
                node_count=f.get("node_count", 0),
                analyzed=f.get("analyzed", False),
                analyzed_at=f.get("analyzed_at"),
            ))


def upsert_xmind_tree(project: str, tree: LegacyXMindTreeSchema) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        # 先删旧 tree（FK 依赖 index）
        session.execute(
            delete(LegacyXMindTree).where(
                LegacyXMindTree.project == project,
                LegacyXMindTree.file_id == tree.file_id,
            )
        )
        # upsert index
        idx_row = session.get(LegacyXMindFile, {"project": project, "file_id": tree.file_id})
        if idx_row is not None:
            session.delete(idx_row)
            session.flush()
        session.add(LegacyXMindFile(
            project=project, file_id=tree.file_id, name=tree.name, ext=tree.ext,
            size=tree.size, mtime=tree.mtime, uploaded_at=tree.uploaded_at,
            node_count=len(tree.nodes), analyzed=tree.analyzed,
            analyzed_at=tree.analyzed_at,
        ))
        session.flush()
        session.add(LegacyXMindTree(
            project=project, file_id=tree.file_id, tree=tree.model_dump(),
        ))


def load_xmind_tree(project: str, file_id: str) -> LegacyXMindTreeSchema | None:
    try:
        with session_scope() as session:
            row = session.get(LegacyXMindTree, {"project": project, "file_id": file_id})
        if row is None:
            return None
        return LegacyXMindTreeSchema.model_validate(row.tree)
    except Exception:
        return None


def delete_xmind_file(project: str, file_id: str) -> None:
    with session_scope() as session:
        session.execute(
            delete(LegacyXMindTree).where(
                LegacyXMindTree.project == project, LegacyXMindTree.file_id == file_id
            )
        )
        session.execute(
            delete(LegacyXMindFile).where(
                LegacyXMindFile.project == project, LegacyXMindFile.file_id == file_id
            )
        )


# ---- 列映射 ----

def load_column_mapping_store(project: str) -> ProjectColumnMappingStore:
    try:
        with session_scope() as session:
            row = session.get(LegacyColumnMapping, project)
        if row is None:
            return ProjectColumnMappingStore()
        return ProjectColumnMappingStore.model_validate(row.payload)
    except Exception:
        return ProjectColumnMappingStore()


def save_column_mapping_store(project: str, store: ProjectColumnMappingStore) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        existing = session.get(LegacyColumnMapping, project)
        if existing is not None:
            session.delete(existing)
            session.flush()
        session.add(LegacyColumnMapping(project=project, payload=store.model_dump()))


# ---- 风格画像 ----

def load_style_profile(project: str) -> StyleProfile | None:
    try:
        with session_scope() as session:
            row = session.get(LegacyStyleProfile, project)
        if row is None:
            return None
        return StyleProfile.model_validate(row.payload)
    except Exception:
        return None


def save_style_profile(project: str, profile: StyleProfile) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        existing = session.get(LegacyStyleProfile, project)
        if existing is not None:
            session.delete(existing)
            session.flush()
        session.add(LegacyStyleProfile(
            project=project, generated_at=profile.generated_at,
            payload=profile.model_dump(),
        ))


# ---- 反哺候选 ----

_LEGACY_STATUS_MAP = {
    "pending": "pending_review",
    "accepted": "ready_to_build",
    "auto_accepted": "ready_to_build",
}


def _migrate_inferred_status(it: dict) -> dict:
    """旧 review_status 值 → 新三态。"""
    status = it.get("review_status")
    if status in _LEGACY_STATUS_MAP:
        if status in ("accepted", "auto_accepted") and it.get("promoted_kp_id"):
            it["review_status"] = "promoted"
        else:
            it["review_status"] = _LEGACY_STATUS_MAP[status]
    return it


def load_inferred_kps(project: str) -> list[InferredKnowledgePoint]:
    """加载反哺候选。DB 优先，fallback 到 inferred_kps.json。"""
    out: list[InferredKnowledgePoint] = []
    try:
        with session_scope() as session:
            rows = session.scalars(
                select(InferredKP).where(InferredKP.project == project)
            ).all()
        if rows:
            for row in rows:
                try:
                    data = dict(row.payload)
                    data = _migrate_inferred_status(data)
                    out.append(InferredKnowledgePoint.model_validate(data))
                except Exception:
                    continue
            return out
    except Exception:
        pass

    # fallback: 旧 JSON 文件
    import json
    p = legacy_dir(project) / "inferred_kps.json"
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            for it in raw:
                try:
                    out.append(InferredKnowledgePoint.model_validate(_migrate_inferred_status(it)))
                except Exception:
                    continue
        except Exception:
            pass
    return out


def save_inferred_kps(project: str, items: list[InferredKnowledgePoint]) -> None:
    with session_scope() as session:
        _ensure_project(session, project)
        session.execute(delete(InferredKP).where(InferredKP.project == project))
        for it in items:
            session.add(InferredKP(
                project=project, inferred_id=it.inferred_id,
                type=it.type, module=it.module,
                review_status=it.review_status, confidence=it.confidence,
                auto_accepted=it.auto_accepted,
                extracted_at=it.extracted_at, reviewed_at=it.reviewed_at,
                promoted_kp_id=it.promoted_kp_id, payload=it.model_dump(),
            ))


def upsert_inferred_kps(project: str, items: list[InferredKnowledgePoint]) -> None:
    """按 inferred_id 覆盖式写入。"""
    with session_scope() as session:
        _ensure_project(session, project)
        for it in items:
            row = session.get(InferredKP, {"project": project, "inferred_id": it.inferred_id})
            if row is not None:
                session.delete(row)
            session.add(InferredKP(
                project=project, inferred_id=it.inferred_id,
                type=it.type, module=it.module,
                review_status=it.review_status, confidence=it.confidence,
                auto_accepted=it.auto_accepted,
                extracted_at=it.extracted_at, reviewed_at=it.reviewed_at,
                promoted_kp_id=it.promoted_kp_id, payload=it.model_dump(),
            ))