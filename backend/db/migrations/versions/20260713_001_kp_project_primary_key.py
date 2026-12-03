"""make core record identities project-scoped

Revision ID: 20260713_001
Revises: 151cd1fec0de
Create Date: 2026-07-13
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260713_001"
down_revision: Union[str, None] = "151cd1fec0de"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # MySQL 首次部署走 ensure_schema() 里的 create_all + stamp head，
    # 不会执行这些 migration。SQLite 专属：PRAGMA + _new 表 rename hack。
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    # SQLite 不支持 ALTER PRIMARY KEY，且初始 migration 中的主键未命名。
    # 显式重建表可稳定保留所有业务列、外键和索引。
    op.execute("PRAGMA foreign_keys=OFF")
    op.execute("""
        CREATE TABLE knowledge_points_new (
            kp_id VARCHAR(96) NOT NULL,
            project VARCHAR(64) NOT NULL,
            type VARCHAR(32) NOT NULL,
            content TEXT NOT NULL,
            module VARCHAR(128) NOT NULL,
            aliases JSON NOT NULL,
            source JSON NOT NULL,
            source_file VARCHAR(512) NOT NULL,
            source_chunk_id VARCHAR(256) NOT NULL,
            doc_version VARCHAR(64) NOT NULL,
            confidence FLOAT NOT NULL,
            extracted_at VARCHAR(32) NOT NULL,
            edited_by_user BOOLEAN NOT NULL,
            orphan BOOLEAN NOT NULL,
            extra JSON NOT NULL,
            PRIMARY KEY (project, kp_id),
            FOREIGN KEY(project) REFERENCES projects (project) ON DELETE CASCADE
        )
    """)
    op.execute("""
        INSERT INTO knowledge_points_new (
            kp_id, project, type, content, module, aliases, source,
            source_file, source_chunk_id, doc_version, confidence,
            extracted_at, edited_by_user, orphan, extra
        )
        SELECT
            kp_id, project, type, content, module, aliases, source,
            source_file, source_chunk_id, doc_version, confidence,
            extracted_at, edited_by_user, orphan, extra
        FROM knowledge_points
    """)
    op.drop_table("knowledge_points")
    op.rename_table("knowledge_points_new", "knowledge_points")
    op.create_index("ix_knowledge_points_project", "knowledge_points", ["project"])
    op.create_index("ix_kp_edited", "knowledge_points", ["project", "edited_by_user"])
    op.create_index("ix_kp_orphan", "knowledge_points", ["project", "orphan"])
    op.create_index("ix_kp_project_chunk", "knowledge_points", ["project", "source_chunk_id"])
    op.create_index("ix_kp_project_file", "knowledge_points", ["project", "source_file"])
    op.create_index("ix_kp_project_module_type", "knowledge_points", ["project", "module", "type"])

    op.execute("""
        CREATE TABLE conflicts_new (
            conflict_id VARCHAR(64) NOT NULL,
            project VARCHAR(64) NOT NULL,
            kp_id_a VARCHAR(96) NOT NULL,
            kp_id_b VARCHAR(96) NOT NULL,
            type VARCHAR(32) NOT NULL,
            severity VARCHAR(16) NOT NULL,
            module VARCHAR(128),
            resolution VARCHAR(32) NOT NULL,
            detected_at VARCHAR(32) NOT NULL,
            resolved_at VARCHAR(32),
            payload JSON NOT NULL,
            PRIMARY KEY (project, conflict_id),
            FOREIGN KEY(project) REFERENCES projects (project) ON DELETE CASCADE
        )
    """)
    op.execute("""
        INSERT INTO conflicts_new (
            conflict_id, project, kp_id_a, kp_id_b, type, severity, module,
            resolution, detected_at, resolved_at, payload
        )
        SELECT
            conflict_id, project, kp_id_a, kp_id_b, type, severity, module,
            resolution, detected_at, resolved_at, payload
        FROM conflicts
    """)
    op.drop_table("conflicts")
    op.rename_table("conflicts_new", "conflicts")
    op.create_index("ix_conflicts_project", "conflicts", ["project"])
    op.create_index("ix_conflict_kp_a", "conflicts", ["project", "kp_id_a"])
    op.create_index("ix_conflict_kp_b", "conflicts", ["project", "kp_id_b"])
    op.create_index("ix_conflict_resolution", "conflicts", ["project", "resolution"])

    op.execute("""
        CREATE TABLE feedback_new (
            feedback_id VARCHAR(64) NOT NULL,
            project VARCHAR(64) NOT NULL,
            target_type VARCHAR(16) NOT NULL,
            target_id VARCHAR(128) NOT NULL,
            kind VARCHAR(16) NOT NULL,
            module VARCHAR(128),
            pipeline_id VARCHAR(64),
            created_at VARCHAR(32) NOT NULL,
            payload JSON NOT NULL,
            PRIMARY KEY (project, feedback_id),
            FOREIGN KEY(project) REFERENCES projects (project) ON DELETE CASCADE
        )
    """)
    op.execute("""
        INSERT INTO feedback_new (
            feedback_id, project, target_type, target_id, kind, module,
            pipeline_id, created_at, payload
        )
        SELECT
            feedback_id, project, target_type, target_id, kind, module,
            pipeline_id, created_at, payload
        FROM feedback
    """)
    op.drop_table("feedback")
    op.rename_table("feedback_new", "feedback")
    op.create_index("ix_feedback_project", "feedback", ["project"])
    op.create_index("ix_fb_target", "feedback", ["project", "target_type", "target_id"])
    op.create_index("ix_fb_kind", "feedback", ["project", "kind"])
    op.execute("PRAGMA foreign_keys=ON")


def downgrade() -> None:
    raise NotImplementedError(
        "Cannot safely downgrade project-scoped IDs when different projects "
        "may contain the same record ID."
    )
