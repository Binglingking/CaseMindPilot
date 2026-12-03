"""add chats table

Revision ID: 20260713_002_chats
Revises: 20260713_001_kp_project_primary_key
Create Date: 2026-07-13

AI 对话历史存储：替代 memory/<project>/chats/chats.json 和前端 localStorage。
每个项目一行，完整聊天列表 + active_id 存 payload JSON 列。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260713_002"
down_revision: Union[str, None] = "20260713_001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # MySQL 首次部署走 ensure_schema() 里的 create_all + stamp head，
    # 不会执行这个 migration。SQLite 专属。
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    op.create_table(
        "chats",
        sa.Column("project", sa.String(64), sa.ForeignKey("projects.project", ondelete="CASCADE"), primary_key=True),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("updated_at", sa.String(32), nullable=False, server_default=""),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    op.drop_table("chats")