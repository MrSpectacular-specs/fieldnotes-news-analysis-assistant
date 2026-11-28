"""Step 8 RSS feed provenance and partial-excerpt table preserving all Steps 1–7 tables and data.

Revision ID: 0006_step8_rss_provenance
Revises: 0005_step7_pdf_provenance
Create Date: 2026-11-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0006_step8_rss_provenance"
down_revision = "0005_step7_pdf_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("article_feed_provenance"):
        op.create_table(
            "article_feed_provenance",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "article_id",
                sa.Integer(),
                sa.ForeignKey("articles.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("feed_url", sa.String(length=2048), nullable=False),
            sa.Column("feed_title", sa.String(length=512), nullable=True),
            sa.Column("entry_guid", sa.String(length=1024), nullable=True),
            sa.Column(
                "is_partial_excerpt",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("fetch_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_article_feed_provenance_article_id",
            "article_feed_provenance",
            ["article_id"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("article_feed_provenance"):
        op.drop_index(
            "ix_article_feed_provenance_article_id",
            table_name="article_feed_provenance",
        )
        op.drop_table("article_feed_provenance")
