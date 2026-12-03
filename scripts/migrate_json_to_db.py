"""将 JSON 数据一次性导入 CaseMindPilot SQLite。

覆盖所有已数据库化的模块：项目、文件夹、文件索引、向量元数据、构建日志、
版本历史、历史用例/XMind/反哺候选/列映射/风格画像。

默认行为：先将每个待迁移 JSON 复制到项目内的
``_legacy_backup_<timestamp>/``，再写入数据库；全部成功后才删除原 JSON。
可重复执行：未删除旧 JSON 时会以其内容覆盖对应项目的表。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, TypeVar

from pydantic import BaseModel, ValidationError

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.config import settings
from backend.core import conflict_store, feedback_store, kp_store
from backend.core.legacy import legacy_store as ls
from backend.db.models import (
    BuildLog, BuildLogLine, InferredKP, LegacyCase, LegacyCaseFile,
    LegacyColumnMapping, LegacyStyleProfile, LegacyXMindFile, LegacyXMindTree,
    MemoryVersion, Project, Sequence,
)
from backend.db.session import ensure_schema, session_scope
from backend.schemas.conflict import ConflictPair
from backend.schemas.feedback import FeedbackRecord
from backend.schemas.inferred_kp import InferredKnowledgePoint
from backend.schemas.knowledge_point import KnowledgePoint
from backend.schemas.legacy_case import LegacyCase as LegacyCaseSchema
from backend.schemas.legacy_case import LegacyCaseFile as LegacyCaseFileSchema
from backend.schemas.legacy_xmind import LegacyXMindTree as LegacyXMindTreeSchema
from backend.schemas.style_profile import StyleProfile

MODEL = TypeVar("MODEL", bound=BaseModel)

# 核心迁移文件（KP/冲突/反馈）
CORE_FILES = (
    kp_store.KP_FILE,
    kp_store.SEQ_FILE,
    conflict_store.CONFLICTS_FILE,
    conflict_store.SEQ_FILE,
    feedback_store.FEEDBACK_FILE,
    feedback_store.SEQ_FILE,
)

# 新增迁移文件
EXTRA_FILES = (
    "folders.json",
    "file_index.json",
    "project.json",
)

LEGACY_FILES = (
    "cases.json",
    "xmind.json",
    "column_mapping.json",
    "style_profile.json",
    "inferred_kps.json",
)

BUILD_FILES = ("builds/builds.json",)

VERSION_FILES = ("versions/versions.json",)


@dataclass
class MigrationReport:
    project: str
    knowledge_points: int = 0
    conflicts: int = 0
    feedback: int = 0
    folders: int = 0
    file_index_entries: int = 0
    vector_chunks: int = 0
    legacy_cases: int = 0
    legacy_xmind: int = 0
    inferred_kps: int = 0
    builds: int = 0
    versions: int = 0
    skipped_records: int = 0
    files_archived: list[str] = field(default_factory=list)


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取 {path}: {exc}") from exc


def _read_models(path: Path, model_type: type[MODEL]) -> tuple[list[MODEL], int]:
    data = _read_json(path, [])
    if not isinstance(data, list):
        raise RuntimeError(f"{path} 应为 JSON 数组")
    models: list[MODEL] = []
    skipped = 0
    for item in data:
        try:
            models.append(model_type.model_validate(item))
        except ValidationError:
            skipped += 1
    return models, skipped


def _read_kp_sequences(path: Path) -> dict[str, dict[str, int]]:
    data = _read_json(path, {})
    if not isinstance(data, dict):
        raise RuntimeError(f"{path} 应为 JSON 对象")
    result: dict[str, dict[str, int]] = {}
    for module, values in data.items():
        if not isinstance(values, dict):
            continue
        result[str(module)] = {
            str(kind): int(value)
            for kind, value in values.items()
            if isinstance(value, int) and value >= 0
        }
    return result


def _read_scalar_sequence(path: Path) -> int | None:
    data = _read_json(path, {})
    value = data.get("seq") if isinstance(data, dict) else None
    return value if isinstance(value, int) and value >= 0 else None


def _save_scalar_sequence(project: str, name: str, value: int | None) -> None:
    if value is None:
        return
    with session_scope() as session:
        row = session.get(Sequence, {"project": project, "name": name})
        if row is None:
            session.add(Sequence(project=project, name=name, next_value=value + 1))
        else:
            row.next_value = max(row.next_value, value + 1)


def _upsert_project_metadata(project: str, directory: Path) -> None:
    raw = _read_json(directory / "project.json", {})
    if not isinstance(raw, dict):
        raw = {}
    with session_scope() as session:
        row = session.get(Project, project)
        if row is None:
            row = Project(project=project)
            session.add(row)
        row.created_at = str(raw.get("created_at") or row.created_at or "")
        row.owner = str(raw.get("owner") or row.owner or "")
        row.password_hash = str(raw.get("password_hash") or row.password_hash or "")


def _archive_files(directory: Path, backup_dir: Path, paths: Iterable[Path]) -> list[Path]:
    suffix = 1
    candidate = backup_dir
    while candidate.exists():
        candidate = backup_dir.with_name(f"{backup_dir.name}_{suffix}")
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=False)
    archived: list[Path] = []
    for path in paths:
        if path.exists():
            destination = candidate / path.name
            shutil.copy2(path, destination)
            archived.append(path)
    return archived


def _migrate_folders(project: str, directory: Path) -> int:
    """导入 folders.json → source_folders 表。"""
    data = _read_json(directory / "folders.json", {})
    folders = data.get("folders", []) if isinstance(data, dict) else []
    if not folders:
        return 0
    from backend.db.models import SourceFolder
    with session_scope() as session:
        from sqlalchemy import delete
        session.execute(delete(SourceFolder).where(SourceFolder.project == project))
        for path in folders:
            session.add(SourceFolder(project=project, path=str(path)))
    return len(folders)


def _migrate_file_index(project: str, directory: Path) -> int:
    """导入 file_index.json → file_index 表。"""
    data = _read_json(directory / "file_index.json", {})
    files = data.get("files", {}) if isinstance(data, dict) else {}
    if not files:
        return 0
    from backend.db.models import FileIndexEntry
    with session_scope() as session:
        from sqlalchemy import delete
        session.execute(delete(FileIndexEntry).where(FileIndexEntry.project == project))
        for path, entry in files.items():
            if not isinstance(entry, dict):
                continue
            session.add(FileIndexEntry(
                project=project,
                path=path,
                size=entry.get("size", 0),
                mtime=entry.get("mtime", 0.0),
                hash=entry.get("hash", ""),
                ingested_at=entry.get("ingested_at", ""),
                summary_path=entry.get("summary_path", ""),
            ))
    return len(files)


def _migrate_vector_chunks(project: str, directory: Path) -> int:
    """导入 *.meta.jsonl → vector_chunks 表。"""
    count = 0
    from backend.db.models import VectorChunk
    for meta_path in sorted(settings.vector_dir.glob(f"{project}*.meta.jsonl")):
        namespace = "chunks"
        stem = meta_path.name
        if stem.startswith(f"{project}."):
            # e.g. demo.knowledge_points.meta.jsonl → namespace = "knowledge_points"
            namespace = stem[len(project) + 1:].replace(".meta.jsonl", "")
        with session_scope() as session:
            from sqlalchemy import delete
            session.execute(
                delete(VectorChunk).where(
                    VectorChunk.project == project,
                    VectorChunk.namespace == namespace,
                )
            )
            for idx, line in enumerate(meta_path.read_text(encoding="utf-8").splitlines()):
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                session.add(VectorChunk(
                    project=project,
                    namespace=namespace,
                    chunk_id=data.get("id", ""),
                    row_index=idx,
                    text=data.get("text", ""),
                    source=data.get("source", ""),
                    chunk_index=data.get("index", 0),
                    version=data.get("version", "v1"),
                    metadata_=data.get("metadata", {}),
                ))
                count += 1
    return count


def _migrate_build_logs(project: str, directory: Path) -> int:
    """导入 builds.json + build_*.json → build_logs + build_log_lines 表。"""
    idx_path = directory / "builds" / "builds.json"
    data = _read_json(idx_path, {})
    builds = data.get("builds", []) if isinstance(data, dict) else []
    if not builds:
        return 0
    with session_scope() as session:
        from sqlalchemy import delete
        session.execute(delete(BuildLog).where(BuildLog.project == project))
        for b in builds:
            if not isinstance(b, dict):
                continue
            bid = b.get("id", 0)
            session.add(BuildLog(
                project=project, build_id=bid,
                started_at=b.get("started_at", ""),
                finished_at=b.get("finished_at"),
                status=b.get("status", ""),
                type=b.get("type", ""),
                summary=b.get("summary", ""),
                version_id=b.get("version_id"),
            ))
            # 导入日志行
            log_path = directory / "builds" / f"build_{bid}.json"
            log_data = _read_json(log_path, {})
            lines = log_data.get("log", []) if isinstance(log_data, dict) else []
            for seq, line in enumerate(lines, 1):
                session.add(BuildLogLine(
                    project=project, build_id=bid, seq=seq,
                    logged_at="", line=str(line),
                ))
        # 保存序列
        next_id = data.get("next_id", 1)
        if isinstance(next_id, int):
            row = session.get(Sequence, {"project": project, "name": "build"})
            if row is None:
                session.add(Sequence(project=project, name="build", next_value=next_id))
            else:
                row.next_value = max(row.next_value, next_id)
    return len(builds)


def _migrate_versions(project: str, directory: Path) -> int:
    """导入 versions.json → memory_versions 表。"""
    idx_path = directory / "versions" / "versions.json"
    data = _read_json(idx_path, {})
    versions = data.get("versions", []) if isinstance(data, dict) else []
    if not versions:
        return 0
    current = data.get("current")
    with session_scope() as session:
        from sqlalchemy import delete
        session.execute(delete(MemoryVersion).where(MemoryVersion.project == project))
        for v in versions:
            if not isinstance(v, dict):
                continue
            session.add(MemoryVersion(
                project=project,
                version_id=v.get("id", ""),
                created_at=v.get("created_at", ""),
                source=v.get("source", ""),
                summary=v.get("summary", ""),
                is_current=(v.get("id") == current),
            ))
    return len(versions)


def _migrate_legacy_cases(project: str, directory: Path) -> int:
    """导入 legacy/cases.json + cases/<file_id>.json → legacy_case_files + legacy_cases。"""
    legacy_dir = directory / "legacy"
    cases_idx = _read_json(legacy_dir / "cases.json", [])
    if not isinstance(cases_idx, list):
        return 0
    count = 0
    with session_scope() as session:
        from sqlalchemy import delete
        session.execute(delete(LegacyCase).where(LegacyCase.project == project))
        session.execute(delete(LegacyCaseFile).where(LegacyCaseFile.project == project))
        for meta_raw in cases_idx:
            try:
                meta = LegacyCaseFileSchema.model_validate(meta_raw)
            except ValidationError:
                continue
            session.add(LegacyCaseFile(
                project=project, file_id=meta.file_id, name=meta.name, ext=meta.ext,
                size=meta.size, mtime=meta.mtime, uploaded_at=meta.uploaded_at,
                case_count=meta.case_count, analyzed=meta.analyzed,
                analyzed_at=meta.analyzed_at, payload=meta.model_dump(),
            ))
            # 导入每条用例
            cases_data = _read_json(legacy_dir / "cases" / f"{meta.file_id}.json", [])
            for idx, c_raw in enumerate(cases_data if isinstance(cases_data, list) else []):
                try:
                    c = LegacyCaseSchema.model_validate(c_raw)
                except ValidationError:
                    continue
                session.add(LegacyCase(
                    project=project, file_id=meta.file_id, case_idx=idx,
                    case_id=c.case_id, module=c.module, sub_item=c.sub_item,
                    priority=c.priority, case_type=c.case_type,
                    source_row=c.source_row, payload=c.model_dump(),
                ))
                count += 1
    return count


def _migrate_legacy_xmind(project: str, directory: Path) -> int:
    """导入 legacy/xmind.json + xmind/<file_id>.json → legacy_xmind_files + legacy_xmind_trees。"""
    legacy_dir = directory / "legacy"
    xmind_idx = _read_json(legacy_dir / "xmind.json", [])
    if not isinstance(xmind_idx, list):
        return 0
    count = 0
    with session_scope() as session:
        from sqlalchemy import delete
        session.execute(delete(LegacyXMindTree).where(LegacyXMindTree.project == project))
        session.execute(delete(LegacyXMindFile).where(LegacyXMindFile.project == project))
        for f in xmind_idx:
            if not isinstance(f, dict):
                continue
            file_id = f.get("file_id", "")
            session.add(LegacyXMindFile(
                project=project, file_id=file_id,
                name=f.get("name", ""), ext=f.get("ext", ""),
                size=f.get("size", 0), mtime=f.get("mtime", 0.0),
                uploaded_at=f.get("uploaded_at", ""),
                node_count=f.get("node_count", 0),
                analyzed=f.get("analyzed", False),
                analyzed_at=f.get("analyzed_at"),
            ))
            tree_data = _read_json(legacy_dir / "xmind" / f"{file_id}.json", None)
            if tree_data is not None:
                session.add(LegacyXMindTree(
                    project=project, file_id=file_id, tree=tree_data,
                ))
                count += 1
    return count


def _migrate_legacy_misc(project: str, directory: Path) -> tuple[int, int, int]:
    """导入 column_mapping.json, style_profile.json, inferred_kps.json。"""
    legacy_dir = directory / "legacy"
    cm_count = 0
    sp_count = 0
    ikp_count = 0

    # 列映射
    cm_data = _read_json(legacy_dir / "column_mapping.json", None)
    if cm_data is not None and isinstance(cm_data, dict):
        with session_scope() as session:
            existing = session.get(LegacyColumnMapping, project)
            if existing is not None:
                session.delete(existing)
            session.add(LegacyColumnMapping(project=project, payload=cm_data))
            cm_count = 1

    # 风格画像
    sp_data = _read_json(legacy_dir / "style_profile.json", None)
    if sp_data is not None and isinstance(sp_data, dict):
        try:
            profile = StyleProfile.model_validate(sp_data)
        except ValidationError:
            profile = None
        if profile is not None:
            with session_scope() as session:
                existing = session.get(LegacyStyleProfile, project)
                if existing is not None:
                    session.delete(existing)
                session.add(LegacyStyleProfile(
                    project=project, generated_at=profile.generated_at,
                    payload=profile.model_dump(),
                ))
                sp_count = 1

    # 反哺候选
    ikp_data = _read_json(legacy_dir / "inferred_kps.json", [])
    if isinstance(ikp_data, list) and ikp_data:
        with session_scope() as session:
            from sqlalchemy import delete
            session.execute(delete(InferredKP).where(InferredKP.project == project))
            for it in ikp_data:
                if not isinstance(it, dict):
                    continue
                try:
                    ikp = InferredKnowledgePoint.model_validate(it)
                except ValidationError:
                    continue
                session.add(InferredKP(
                    project=project, inferred_id=ikp.inferred_id,
                    type=ikp.type, module=ikp.module,
                    review_status=ikp.review_status, confidence=ikp.confidence,
                    auto_accepted=ikp.auto_accepted,
                    extracted_at=ikp.extracted_at, reviewed_at=ikp.reviewed_at,
                    promoted_kp_id=ikp.promoted_kp_id, payload=ikp.model_dump(),
                ))
                ikp_count += 1

    return cm_count, sp_count, ikp_count


def migrate_project(project: str, *, dry_run: bool, keep_json: bool) -> MigrationReport:
    directory = settings.memory_dir / project
    report = MigrationReport(project=project)

    # 核心数据（KP/冲突/反馈）
    kps, skipped_kps = _read_models(directory / kp_store.KP_FILE, KnowledgePoint)
    conflicts, skipped_conflicts = _read_models(directory / conflict_store.CONFLICTS_FILE, ConflictPair)
    feedback, skipped_feedback = _read_models(directory / feedback_store.FEEDBACK_FILE, FeedbackRecord)
    report.knowledge_points = len({item.kp_id for item in kps})
    report.conflicts = len({item.conflict_id for item in conflicts})
    report.feedback = len({item.feedback_id for item in feedback})

    # 新增模块
    report.folders = len(_read_json(directory / "folders.json", {}).get("folders", []))
    report.file_index_entries = len(_read_json(directory / "file_index.json", {}).get("files", {}))
    report.legacy_cases = sum(1 for _ in _read_json(directory / "legacy" / "cases.json", []))
    report.legacy_xmind = sum(1 for _ in _read_json(directory / "legacy" / "xmind.json", []))
    report.inferred_kps = sum(1 for _ in _read_json(directory / "legacy" / "inferred_kps.json", []))
    report.builds = sum(1 for _ in _read_json(directory / "builds" / "builds.json", {}).get("builds", []))
    report.versions = sum(1 for _ in _read_json(directory / "versions" / "versions.json", {}).get("versions", []))
    report.skipped_records = skipped_kps + skipped_conflicts + skipped_feedback

    has_source = any((directory / name).exists() for name in CORE_FILES)
    if dry_run or not has_source:
        return report

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = directory / f"_legacy_backup_{timestamp}"

    # 收集所有源文件
    source_paths = [directory / name for name in CORE_FILES]
    source_paths.extend(directory / name for name in EXTRA_FILES)
    source_paths.extend(directory / "legacy" / name for name in LEGACY_FILES)
    source_paths.extend(directory / name for name in BUILD_FILES)
    source_paths.extend(directory / name for name in VERSION_FILES)
    # 添加 legacy cases 和 xmind 子文件
    for legacy_name in ("cases", "xmind"):
        sub_dir = directory / "legacy" / legacy_name
        if sub_dir.exists():
            source_paths.extend(sub_dir.glob("*.json"))
    # 添加 build_*.json
    builds_sub = directory / "builds"
    if builds_sub.exists():
        source_paths.extend(builds_sub.glob("build_*.json"))

    archived_paths = _archive_files(directory, backup_dir, source_paths)
    try:
        _upsert_project_metadata(project, directory)
        kp_store.save_all(project, kps)
        kp_store.save_seq(project, _read_kp_sequences(directory / kp_store.SEQ_FILE))
        conflict_store.save_all(project, conflicts)
        feedback_store.save_all(project, feedback)
        _save_scalar_sequence(project, "conflict", _read_scalar_sequence(directory / conflict_store.SEQ_FILE))
        _save_scalar_sequence(project, "feedback", _read_scalar_sequence(directory / feedback_store.SEQ_FILE))
        # 新增模块
        _migrate_folders(project, directory)
        _migrate_file_index(project, directory)
        _migrate_vector_chunks(project, directory)
        _migrate_build_logs(project, directory)
        _migrate_versions(project, directory)
        _migrate_legacy_cases(project, directory)
        _migrate_legacy_xmind(project, directory)
        _migrate_legacy_misc(project, directory)
    except Exception:
        raise

    report.files_archived = [path.name for path in archived_paths]
    if not keep_json:
        for path in archived_paths:
            path.unlink()
    return report


def _discover_projects(selected_project: str | None) -> list[str]:
    if selected_project:
        return [selected_project]
    projects: list[str] = []
    for directory in sorted(settings.memory_dir.iterdir()):
        if not directory.is_dir() or directory.name.startswith("_"):
            continue
        if any((directory / filename).exists() for filename in CORE_FILES):
            projects.append(directory.name)
    return projects


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", help="仅迁移指定项目")
    parser.add_argument("--dry-run", action="store_true", help="仅校验并输出统计，不改文件或数据库")
    parser.add_argument("--keep-json", action="store_true", help="导入后保留原 JSON（仍会创建备份）")
    args = parser.parse_args()

    ensure_schema()
    projects = _discover_projects(args.project)
    if not projects:
        print("没有发现待迁移的 JSON 数据。")
        return 0
    for project in projects:
        report = migrate_project(project, dry_run=args.dry_run, keep_json=args.keep_json)
        print(
            f"{project}: "
            f"KP={report.knowledge_points}, 冲突={report.conflicts}, 反馈={report.feedback}, "
            f"文件夹={report.folders}, 文件索引={report.file_index_entries}, "
            f"向量chunk={report.vector_chunks}, "
            f"用例={report.legacy_cases}, XMind={report.legacy_xmind}, "
            f"反哺={report.inferred_kps}, 构建={report.builds}, 版本={report.versions}, "
            f"跳过={report.skipped_records}"
        )
        if report.files_archived:
            print(f"  已备份: {len(report.files_archived)} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())