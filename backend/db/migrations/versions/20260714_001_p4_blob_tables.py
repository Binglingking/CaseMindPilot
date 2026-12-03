"""P4 blob-storage tables

Revision ID: 20260714_001
Revises: 20260713_002
Create Date: 2026-07-14

Adds the six BLOB / big-text tables introduced by the "文件系统 → DB" refactor
(models.py §P4)：

  * vector_blobs         — 向量索引二进制（faiss/.npy/.pkl）
  * generated_artifacts  — 生成物（testcase/xmind/req_analysis/atp_*）
  * uploaded_documents   — 用户上传原始文档（memory/<project>/uploads/*）
  * memory_version_files — memory 版本快照文本
  * per_doc_summaries    — LLM 单文档摘要
  * legacy_attachments   — 历史用例附件原始二进制

The models existed in ``models.py`` but no migration was ever written for them,
so ``alembic upgrade head`` on a fresh SQLite DB left them missing. The upload
route (folder_service → document_store.upload) then blew up with
``sqlite3.OperationalError: no such table: uploaded_documents``.

MySQL 首次部署走 ensure_schema() 的 create_all + stamp head，本 migration
在 MySQL 上是 no-op；只对 SQLite 生效（本地开发 & 测试）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260714_001"
down_revision: Union[str, None] = "20260713_002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _fk(target: str) -> sa.ForeignKey:
    return sa.ForeignKey(target, ondelete="CASCADE")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        # MySQL 走 ensure_schema() 的 create_all，本 migration 跳过
        return

    # ---- vector_blobs -----------------------------------------------------
    op.create_table(
        "vector_blobs",
        sa.Column("project", sa.String(64), _fk("projects.project"), primary_key=True),
        sa.Column("namespace", sa.String(48), primary_key=True),
        sa.Column("backend", sa.String(16), primary_key=True),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False, server_default=""),
    )

    # ---- generated_artifacts ---------------------------------------------
    op.create_table(
        "generated_artifacts",
        sa.Column("project", sa.String(64), _fk("projects.project"), primary_key=True),
        sa.Column("kind", sa.String(32), primary_key=True),
        sa.Column("filename", sa.String(512), primary_key=True),
        sa.Column("mime", sa.String(128), nullable=False,
                  server_default="application/octet-stream"),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False, server_default=""),
        sa.Column("updated_at", sa.String(32), nullable=False, server_default=""),
    )

    # ---- uploaded_documents ----------------------------------------------
    op.create_table(
        "uploaded_documents",
        sa.Column("project", sa.String(64), _fk("projects.project"), primary_key=True),
        sa.Column("doc_id", sa.String(64), primary_key=True),
        sa.Column("filename", sa.String(512), nullable=False, server_default=""),
        sa.Column("ext", sa.String(16), nullable=False, server_default=""),
        sa.Column("mime", sa.String(128), nullable=False, server_default=""),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("uploaded_at", sa.String(32), nullable=False, server_default=""),
    )

    # ---- memory_version_files --------------------------------------------
    op.create_table(
        "memory_version_files",
        sa.Column("project", sa.String(64), _fk("projects.project"), primary_key=True),
        sa.Column("version_id", sa.String(16), primary_key=True),
        sa.Column("filename", sa.String(128), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False, server_default=""),
    )

    # ---- per_doc_summaries -----------------------------------------------
    op.create_table(
        "per_doc_summaries",
        sa.Column("project", sa.String(64), _fk("projects.project"), primary_key=True),
        sa.Column("doc_hash", sa.String(64), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False, server_default=""),
    )

    # ---- legacy_attachments ----------------------------------------------
    op.create_table(
        "legacy_attachments",
        sa.Column("project", sa.String(64), _fk("projects.project"), primary_key=True),
        sa.Column("file_id", sa.String(64), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False, server_default=""),
        sa.Column("filename", sa.String(512), nullable=False, server_default=""),
        sa.Column("content", sa.LargeBinary(), nullable=False),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    op.drop_table("legacy_attachments")
    op.drop_table("per_doc_summaries")
    op.drop_table("memory_version_files")
    op.drop_table("uploaded_documents")
    op.drop_table("generated_artifacts")
    op.drop_table("vector_blobs")
