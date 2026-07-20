"""feedback items and themes

Revision ID: 004
Revises: 003
Create Date: 2026-07-18

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "feedback_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Text(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("end_user_email", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.UniqueConstraint("project_id", "number", name="uq_feedback_number"),
    )
    op.create_index("ix_feedback_items_project_id", "feedback_items", ["project_id"])
    op.create_index("ix_feedback_items_status", "feedback_items", ["status"])

    op.create_table(
        "themes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Text(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("theme_type", sa.Text(), nullable=False),
        sa.Column("priority", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("feature_area", sa.Text(), nullable=True),
        sa.Column("assignee", sa.Text(), nullable=True),
        sa.Column("brief", sa.Text(), nullable=False),
        sa.Column("linked_work_orders", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
    )
    op.create_index("ix_themes_project_id", "themes", ["project_id"])
    op.create_index("ix_themes_status", "themes", ["status"])

    op.create_table(
        "theme_evidence",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("theme_id", sa.Uuid(), sa.ForeignKey("themes.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "feedback_id",
            sa.Uuid(),
            sa.ForeignKey("feedback_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
    )
    op.create_index("ix_theme_evidence_theme_id", "theme_evidence", ["theme_id"])
    op.create_index("ix_theme_evidence_feedback_id", "theme_evidence", ["feedback_id"])


def downgrade() -> None:
    op.drop_table("theme_evidence")
    op.drop_table("themes")
    op.drop_table("feedback_items")
