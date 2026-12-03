"""SQLAlchemy 2.x ORM 模型。

设计原则（见 plan radiant-sparking-kazoo.md §3）：
  - 所有业务表都带 `project: VARCHAR(64)` 列 + FK 到 `projects.project`（ON DELETE CASCADE）
  - 过滤/连接键拆成独立列（kp_id / source_chunk_id / source_file / module / type
    / edited_by_user / orphan / status / hash 等）
  - Pydantic 嵌套结构整体存 JSON 列（source / metadata / payload / extra）
  - 还原时 `Model.model_validate({**普通列, **payload})`

字段命名尽量贴近原 Pydantic schema，便于 store 模块互转。

⚠️ 改这里 → 必须用 Alembic 生成 migration，不要靠 create_all 隐式建表。
"""
from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.dialects.mysql import LONGTEXT, MEDIUMTEXT, LONGBLOB
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """所有 ORM 模型的共同基类。Alembic 通过 Base.metadata 发现表。"""


# MySQL utf8mb4 索引长度上限是 3072 字节 = 768 字符；String(1024) 做 PK/UK 会超限。
# 用这个别名标注"用于路径类主键的字符串长度"，一处改集中收敛。
# 512 字符 = 2048 字节，留出足够余量给未来的复合索引扩展。
_PATH_KEY_LEN = 512

# 大 JSON / 长文本字段。在 MySQL 上映射到 MEDIUMTEXT（16MB），
# SQLite 上仍是 TEXT。避免 memory/xmind 树、构建日志、chat 消息撑爆 64KB TEXT。
_MediumText = Text().with_variant(MEDIUMTEXT(), "mysql")
# 极端大的（几百 MB 级）用 LONGTEXT——目前未使用，留着备用
_LongText = Text().with_variant(LONGTEXT(), "mysql")


# =============================================================================
# P0 核心：项目元数据、序号、知识点、向量元数据
# =============================================================================


class Project(Base):
    """项目主表（替代 memory/<project>/project.json）。

    PK 用项目名字符串（PROJECT_NAME_RE 限定 64 字符 ASCII+CJK），不需要代理键。
    业务表通过 `project` 列 FK 关联到这里，删除项目时级联清理。
    """
    __tablename__ = "projects"

    project = Column(String(64), primary_key=True)
    created_at = Column(String(32), default="")
    owner = Column(String(128), default="")
    password_hash = Column(String(256), default="")  # 形如 "<salt>:<pbkdf2_hex>"


class Sequence(Base):
    """统一序号表（替代 *.seq.json）。

    name 的命名约定：
      - 'kp:<module_slug>:<type_abbr>' —— 知识点（每模块×类型一个序号空间）
      - 'conflict'                      —— 冲突 ID
      - 'feedback'                      —— 反馈 ID
      - 'memory_version'                —— 内存版本号
      - 'build'                         —— 构建日志 ID

    取号在单事务内 SELECT...FOR UPDATE + UPDATE，避免并发跳号/重号。
    """
    __tablename__ = "sequences"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    name = Column(String(96), primary_key=True)
    next_value = Column(Integer, nullable=False, default=1)


class KnowledgePoint(Base):
    """知识点（替代 memory/<project>/knowledge_points.json）。

    与 schemas/knowledge_point.py:KnowledgePoint 字段一一对应：
      - 过滤/检索常用字段拆列（type / module / edited_by_user / orphan / source.*）
      - aliases / source 完整结构存 JSON 列，便于无损还原
      - extra 兜底未来 Pydantic 加新字段
    """
    __tablename__ = "knowledge_points"

    # 历史 kp_id 只在项目内唯一，例如多个项目都可能有
    # ``KP_权限_br_0001``。因此主键必须包含 project。
    kp_id = Column(String(96), primary_key=True)
    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     nullable=False, primary_key=True, index=True)
    type = Column(String(32), nullable=False)
    content = Column(Text, nullable=False)
    module = Column(String(128), nullable=False, default="")
    aliases = Column(JSON, nullable=False, default=list)  # list[str]
    source = Column(JSON, nullable=False, default=dict)   # KPSource 完整 dump
    source_file = Column(String(512), nullable=False, default="")
    source_chunk_id = Column(String(256), nullable=False, default="")
    doc_version = Column(String(64), nullable=False, default="")
    confidence = Column(Float, nullable=False, default=0.9)
    extracted_at = Column(String(32), nullable=False, default="")
    edited_by_user = Column(Boolean, nullable=False, default=False)
    orphan = Column(Boolean, nullable=False, default=False)
    extra = Column(JSON, nullable=False, default=dict)    # 未来字段兜底

    __table_args__ = (
        Index("ix_kp_project_chunk", "project", "source_chunk_id"),
        Index("ix_kp_project_file", "project", "source_file"),
        Index("ix_kp_project_module_type", "project", "module", "type"),
        Index("ix_kp_edited", "project", "edited_by_user"),
        Index("ix_kp_orphan", "project", "orphan"),
    )


class KPExtractionCache(Base):
    """KP 抽取的 chunk 级缓存（替代 memory/<project>/kp_cache/<chunk>.json）。

    幂等键 content_hash：同一 chunk 内容未变就直接复用，省 LLM 调用。
    成功路径写 payload，失败路径写 error_payload（互斥；不会同时非空）。
    """
    __tablename__ = "kp_extraction_cache"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    chunk_id = Column(String(256), primary_key=True)
    content_hash = Column(String(64), nullable=False, default="", index=True)
    payload = Column(JSON, nullable=True)        # 成功：[KPExtractItem, ...]
    error_payload = Column(JSON, nullable=True)  # 失败：{"error": "...", "raw": "..."}
    updated_at = Column(String(32), nullable=False, default="")


class VectorChunk(Base):
    """向量索引的元数据（替代 vector_store/<project>.<ns>.meta.jsonl）。

    向量本身仍存 .faiss / .npy（专项格式更高效），DB 只存它们的"目录"。
    row_index 是向量在 .npy/.faiss 内的行号；删除某 source 时按 row_index 重建。
    """
    __tablename__ = "vector_chunks"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    namespace = Column(String(48), primary_key=True, default="chunks")
    chunk_id = Column(String(256), primary_key=True)
    row_index = Column(Integer, nullable=False)
    text = Column(Text, nullable=False, default="")
    source = Column(String(512), nullable=False, default="")
    chunk_index = Column(Integer, nullable=False, default=0)
    version = Column(String(16), nullable=False, default="v1")
    # 注：metadata 是 SQLAlchemy 保留字段名，列名仍叫 metadata 但属性名加下划线
    metadata_ = Column("metadata", JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_vc_project_ns", "project", "namespace"),
        Index("ix_vc_project_source", "project", "source"),
    )


# =============================================================================
# P1：冲突、反馈、文件索引、源文件夹、历史用例 / XMind / 反哺
# =============================================================================


class Conflict(Base):
    """跨文档冲突对（替代 memory/<project>/conflicts.json）。

    kp_ids 双元对存为两个独立列，便于按 KP 查反向冲突列表。
    完整 ConflictPair（含 description / evidence / kp_contents / detector_version
    / resolution_note 等）存 payload 兜底无损。
    """
    __tablename__ = "conflicts"

    conflict_id = Column(String(64), primary_key=True)
    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     nullable=False, primary_key=True, index=True)
    kp_id_a = Column(String(96), nullable=False, default="")
    kp_id_b = Column(String(96), nullable=False, default="")
    type = Column(String(32), nullable=False, default="other")
    severity = Column(String(16), nullable=False, default="medium")
    module = Column(String(128), nullable=True)
    resolution = Column(String(32), nullable=False, default="unresolved")
    detected_at = Column(String(32), nullable=False, default="")
    resolved_at = Column(String(32), nullable=True)
    payload = Column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_conflict_kp_a", "project", "kp_id_a"),
        Index("ix_conflict_kp_b", "project", "kp_id_b"),
        Index("ix_conflict_resolution", "project", "resolution"),
    )


class Feedback(Base):
    """用户反馈（替代 memory/<project>/feedback.json）。"""
    __tablename__ = "feedback"

    feedback_id = Column(String(64), primary_key=True)
    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     nullable=False, primary_key=True, index=True)
    target_type = Column(String(16), nullable=False, default="case")
    target_id = Column(String(128), nullable=False, default="")
    kind = Column(String(16), nullable=False, default="up")
    module = Column(String(128), nullable=True)
    pipeline_id = Column(String(64), nullable=True)
    created_at = Column(String(32), nullable=False, default="")
    payload = Column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_fb_target", "project", "target_type", "target_id"),
        Index("ix_fb_kind", "project", "kind"),
    )


class FileIndexEntry(Base):
    """增量构建用的文件索引（替代 memory/<project>/file_index.json）。

    PK = (project, path)。hash 加索引以便快速判断"另一处是否已有相同内容"。
    """
    __tablename__ = "file_index"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    # MySQL utf8mb4 单列 index 上限 3072 字节 = 768 字符，
    # 复合 PK (project 64 + path) 需再留余量，因此 path 缩到 _PATH_KEY_LEN (512)。
    path = Column(String(_PATH_KEY_LEN), primary_key=True)
    size = Column(Integer, nullable=False, default=0)
    mtime = Column(Float, nullable=False, default=0.0)
    hash = Column(String(64), nullable=False, default="", index=True)
    ingested_at = Column(String(32), nullable=False, default="")
    summary_path = Column(String(512), nullable=False, default="")  # 相对 mem_dir


class SourceFolder(Base):
    """项目登记的源文件夹（替代 memory/<project>/folders.json）。"""
    __tablename__ = "source_folders"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    # 同 FileIndexEntry.path：MySQL utf8mb4 单列 index 上限限制，收敛到 512 字符
    path = Column(String(_PATH_KEY_LEN), primary_key=True)


class LegacyCaseFile(Base):
    """历史用例文件元信息（替代 memory/<project>/legacy/cases.json）。"""
    __tablename__ = "legacy_case_files"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    file_id = Column(String(64), primary_key=True)
    name = Column(String(512), nullable=False, default="")
    ext = Column(String(16), nullable=False, default="")
    size = Column(Integer, nullable=False, default=0)
    mtime = Column(Float, nullable=False, default=0.0)
    uploaded_at = Column(String(32), nullable=False, default="")
    case_count = Column(Integer, nullable=False, default=0)
    analyzed = Column(Boolean, nullable=False, default=False)
    analyzed_at = Column(String(32), nullable=True)
    payload = Column(JSON, nullable=False, default=dict)  # 完整 LegacyCaseFile dump


class LegacyCase(Base):
    """单条历史用例（替代 memory/<project>/legacy/cases/<file_id>.json）。

    一份文件的所有用例打散到独立行，便于按 module / priority 过滤检索。
    case_idx 是该文件内的顺序号（从 0 起），保证 PK 唯一。
    """
    __tablename__ = "legacy_cases"

    project = Column(String(64), primary_key=True)
    file_id = Column(String(64), primary_key=True)
    case_idx = Column(Integer, primary_key=True)
    case_id = Column(String(64), nullable=False, default="", index=True)
    module = Column(String(128), nullable=False, default="")
    sub_item = Column(String(256), nullable=False, default="")
    priority = Column(String(16), nullable=False, default="")
    case_type = Column(String(64), nullable=False, default="")
    source_row = Column(Integer, nullable=False, default=0)
    payload = Column(JSON, nullable=False, default=dict)  # 完整 LegacyCase dump

    __table_args__ = (
        ForeignKeyConstraint(
            ["project", "file_id"],
            ["legacy_case_files.project", "legacy_case_files.file_id"],
            ondelete="CASCADE",
        ),
        Index("ix_legacy_cases_module", "project", "module"),
    )


class LegacyXMindFile(Base):
    """历史 XMind 文件元信息（替代 memory/<project>/legacy/xmind.json）。"""
    __tablename__ = "legacy_xmind_files"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    file_id = Column(String(64), primary_key=True)
    name = Column(String(512), nullable=False, default="")
    ext = Column(String(16), nullable=False, default="")
    size = Column(Integer, nullable=False, default=0)
    mtime = Column(Float, nullable=False, default=0.0)
    uploaded_at = Column(String(32), nullable=False, default="")
    node_count = Column(Integer, nullable=False, default=0)
    analyzed = Column(Boolean, nullable=False, default=False)
    analyzed_at = Column(String(32), nullable=True)


class LegacyXMindTree(Base):
    """历史 XMind 树结构（替代 memory/<project>/legacy/xmind/<file_id>.json）。

    整棵树 + 节点列表存一个 JSON 列。树规模通常几百到几千节点，
    单 JSON 列足够；将来需要按节点查询可拆 LegacyXMindNode 表。
    """
    __tablename__ = "legacy_xmind_trees"

    project = Column(String(64), primary_key=True)
    file_id = Column(String(64), primary_key=True)
    tree = Column(JSON, nullable=False, default=dict)  # 完整 LegacyXMindTree dump

    __table_args__ = (
        ForeignKeyConstraint(
            ["project", "file_id"],
            ["legacy_xmind_files.project", "legacy_xmind_files.file_id"],
            ondelete="CASCADE",
        ),
    )


class InferredKP(Base):
    """反哺候选（替代 memory/<project>/legacy/inferred_kps.json）。

    review_status 是核心过滤字段，单独建索引；promoted_kp_id 在审核通过
    并完成提升时回填，可用于反向追溯"这条正式 KP 来自哪条历史用例"。
    """
    __tablename__ = "inferred_kps"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    inferred_id = Column(String(64), primary_key=True)
    type = Column(String(32), nullable=False, default="business_rule")
    module = Column(String(128), nullable=False, default="")
    review_status = Column(String(32), nullable=False, default="pending_review")
    confidence = Column(Float, nullable=False, default=0.7)
    auto_accepted = Column(Boolean, nullable=False, default=False)
    extracted_at = Column(String(32), nullable=False, default="")
    reviewed_at = Column(String(32), nullable=True)
    promoted_kp_id = Column(String(96), nullable=True)
    payload = Column(JSON, nullable=False, default=dict)  # 完整 InferredKnowledgePoint dump

    __table_args__ = (
        Index("ix_inferred_status", "project", "review_status"),
        Index("ix_inferred_promoted", "project", "promoted_kp_id"),
    )


class LegacyColumnMapping(Base):
    """Excel 列映射（替代 memory/<project>/legacy/column_mapping.json）。

    每个项目一行；完整 ProjectColumnMappingStore dump 存 payload。
    """
    __tablename__ = "legacy_column_mappings"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    payload = Column(JSON, nullable=False, default=dict)


class LegacyStyleProfile(Base):
    """团队风格画像（替代 memory/<project>/legacy/style_profile.json）。"""
    __tablename__ = "legacy_style_profiles"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    generated_at = Column(String(32), nullable=False, default="")
    payload = Column(JSON, nullable=False, default=dict)


# =============================================================================
# P2：内存版本、构建日志、全局设置
# =============================================================================


class MemoryVersion(Base):
    """内存版本索引（替代 memory/<project>/versions/versions.json）。

    实际 memory.md / memory_prompt.txt 内容仍存
    memory/<project>/versions/<version_id>/ 下的文件，DB 只存元数据。
    """
    __tablename__ = "memory_versions"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    version_id = Column(String(16), primary_key=True)  # 'v001' 等
    created_at = Column(String(32), nullable=False, default="")
    source = Column(String(32), nullable=False, default="ai_build")
    summary = Column(Text, nullable=False, default="")
    is_current = Column(Boolean, nullable=False, default=False)
    payload = Column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_memver_current", "project", "is_current"),
    )


class BuildLog(Base):
    """构建日志元数据（替代 memory/<project>/builds/builds.json）。"""
    __tablename__ = "build_logs"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    build_id = Column(Integer, primary_key=True)
    started_at = Column(String(32), nullable=False, default="")
    finished_at = Column(String(32), nullable=True)
    status = Column(String(16), nullable=False, default="running")
    type = Column(String(32), nullable=False, default="incremental")
    summary = Column(Text, nullable=False, default="")
    version_id = Column(String(16), nullable=True)
    payload = Column(JSON, nullable=False, default=dict)


class BuildLogLine(Base):
    """构建日志的明细行（替代 memory/<project>/builds/build_<id>.json）。"""
    __tablename__ = "build_log_lines"

    project = Column(String(64), primary_key=True)
    build_id = Column(Integer, primary_key=True)
    seq = Column(Integer, primary_key=True)  # 行号，0-based
    logged_at = Column(String(32), nullable=False, default="")
    # traceback / 大对象 dump 可能超过 64KB TEXT 上限，MySQL 侧升级为 MEDIUMTEXT (16MB)
    line = Column(_MediumText, nullable=False, default="")

    __table_args__ = (
        ForeignKeyConstraint(
            ["project", "build_id"],
            ["build_logs.project", "build_logs.build_id"],
            ondelete="CASCADE",
        ),
    )


class GlobalSetting(Base):
    """全局键值（替代 memory/_global/features.json）。

    一行一个键，value 用 JSON 列存任意结构。当前用键：
      - 'features' → Features.model_dump()
    """
    __tablename__ = "global_settings"

    key = Column(String(64), primary_key=True)
    value = Column(JSON, nullable=False, default=dict)
    updated_at = Column(String(32), nullable=False, default="")


class Chat(Base):
    """AI 对话历史（替代 memory/<project>/chats/chats.json 和前端 localStorage）。

    每个项目一行；完整聊天列表 + active_id 存 payload JSON 列。
    前端每次切换/新建/删除对话时整体读写。
    """
    __tablename__ = "chats"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    payload = Column(JSON, nullable=False, default=dict)
    # payload 结构: {"chats": [...], "active_id": "..."}
    updated_at = Column(String(32), nullable=False, default="")


# =============================================================================
# P4：文件目录 → MySQL BLOB。容器重启数据零丢失，不再依赖文件系统。
# =============================================================================

# 二进制大字段在 MySQL 上是 LONGBLOB (4GB)，SQLite 上是 LargeBinary
_BigBinary = LargeBinary().with_variant(LONGBLOB(), "mysql")


class VectorBlob(Base):
    """向量索引二进制（替代 vector_store/<project>.<ns>.faiss/.npy/.pkl）。

    namespace 如 "chunks" / "kps"；backend 如 "faiss" / "npy" / "bm25"。
    每个 (project, namespace, backend) 一行，payload 存完整二进制。
    """
    __tablename__ = "vector_blobs"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    namespace = Column(String(48), primary_key=True)
    backend = Column(String(16), primary_key=True)      # "faiss" | "npy" | "bm25"
    payload = Column(_BigBinary, nullable=False)
    updated_at = Column(String(32), nullable=False, default="")


class GeneratedArtifact(Base):
    """生成物（替代 outputs/{testcases,xmind,req_analysis,aitestpilot}/*）。

    kind 如 "testcase" / "xmind" / "req_analysis" / "atp_report" / "atp_screenshot"。
    """
    __tablename__ = "generated_artifacts"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    kind = Column(String(32), primary_key=True)
    filename = Column(String(512), primary_key=True)
    mime = Column(String(128), nullable=False, default="application/octet-stream")
    size = Column(Integer, nullable=False, default=0)
    content = Column(_BigBinary, nullable=False)
    created_at = Column(String(32), nullable=False, default="")
    updated_at = Column(String(32), nullable=False, default="")


class UploadedDocument(Base):
    """用户上传原始文档（替代 memory/<project>/uploads/*）。

    doc_id 是 content 的 sha256，用于去重。
    """
    __tablename__ = "uploaded_documents"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    doc_id = Column(String(64), primary_key=True)
    filename = Column(String(512), nullable=False, default="")
    ext = Column(String(16), nullable=False, default="")
    mime = Column(String(128), nullable=False, default="")
    size = Column(Integer, nullable=False, default=0)
    content = Column(_BigBinary, nullable=False)
    uploaded_at = Column(String(32), nullable=False, default="")


class MemoryVersionFile(Base):
    """memory 版本快照文本（替代 memory/<project>/versions/<vid>/memory.md 等）。

    每个版本一行（filename 固定为 "memory.md" 或 "memory_prompt.txt"）。
    """
    __tablename__ = "memory_version_files"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    version_id = Column(String(16), primary_key=True)
    filename = Column(String(128), primary_key=True)
    content = Column(_MediumText, nullable=False)
    created_at = Column(String(32), nullable=False, default="")


class PerDocSummary(Base):
    """单文档摘要（替代 memory/<project>/per_doc/<hash>.md）。

    LLM 生成的逐文档摘要，删除重建成本高，建议持久化。
    """
    __tablename__ = "per_doc_summaries"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    doc_hash = Column(String(64), primary_key=True)
    content = Column(_MediumText, nullable=False)
    updated_at = Column(String(32), nullable=False, default="")


class LegacyAttachment(Base):
    """历史用例附件（替代 memory/<project>/legacy/ 下的 xlsx/xmind 原文件）。

    元信息在 legacy_case_files / legacy_xmind_files 表；本表存原始二进制。
    """
    __tablename__ = "legacy_attachments"

    project = Column(String(64),
                     ForeignKey("projects.project", ondelete="CASCADE"),
                     primary_key=True)
    file_id = Column(String(64), primary_key=True)
    kind = Column(String(16), nullable=False, default="")  # "xmind" | "excel"
    filename = Column(String(512), nullable=False, default="")
    content = Column(_BigBinary, nullable=False)


# 给 Alembic env.py 使用：导入此变量即可发现所有表。
target_metadata = Base.metadata


__all__ = [
    "Base",
    "target_metadata",
    "Project",
    "Sequence",
    "KnowledgePoint",
    "KPExtractionCache",
    "VectorChunk",
    "Conflict",
    "Feedback",
    "FileIndexEntry",
    "SourceFolder",
    "LegacyCaseFile",
    "LegacyCase",
    "LegacyXMindFile",
    "LegacyXMindTree",
    "InferredKP",
    "LegacyColumnMapping",
    "LegacyStyleProfile",
    "MemoryVersion",
    "BuildLog",
    "BuildLogLine",
    "GlobalSetting",
    "Chat",
    "VectorBlob",
    "GeneratedArtifact",
    "UploadedDocument",
    "MemoryVersionFile",
    "PerDocSummary",
    "LegacyAttachment",
]
