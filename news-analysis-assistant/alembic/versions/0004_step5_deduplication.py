"""Step 5 article duplicate detection table preserving all existing Steps 1–4 tables and data.

Revision ID: 0004_step5_deduplication
Revises: 0003_step4_cache_and_runs_nullable
Create Date: 2026-11-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0004_step5_deduplication"
down_revision = "0003_step4_cache_and_runs_nullable"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("article_duplicates"):
        op.create_table(
            "article_duplicates",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "article_id",
                sa.Integer(),
                sa.ForeignKey("articles.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column(
                "canonical_article_id",
                sa.Integer(),
                sa.ForeignKey("articles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("duplicate_type", sa.String(length=16), nullable=True),
            sa.Column("similarity", sa.Float(), nullable=True),
            sa.Column(
                "near_dedup_status",
                sa.String(length=32),
                nullable=False,
                server_default="not_checked",
            ),
            sa.Column("near_dedup_error", sa.Text(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_article_duplicates_article_id",
            "article_duplicates",
            ["article_id"],
            unique=True,
        )
        op.create_index(
            "ix_article_duplicates_canonical_article_id",
            "article_duplicates",
            ["canonical_article_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("article_duplicates"):
        op.drop_index(
            "ix_article_duplicates_canonical_article_id",
            table_name="article_duplicates",
        )
        op.drop_index(
            "ix_article_duplicates_article_id",
            table_name="article_duplicates",
        )
        op.drop_table("article_duplicates")
