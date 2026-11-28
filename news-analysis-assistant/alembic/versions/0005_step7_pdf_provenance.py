"""Step 7 PDF upload provenance table preserving all existing Steps 1–6 tables and data.

Revision ID: 0005_step7_pdf_provenance
Revises: 0004_step5_deduplication
Create Date: 2026-11-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0005_step7_pdf_provenance"
down_revision = "0004_step5_deduplication"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("article_upload_provenance"):
        op.create_table(
            "article_upload_provenance",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "article_id",
                sa.Integer(),
                sa.ForeignKey("articles.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("source_filename", sa.String(length=512), nullable=False),
            sa.Column("raw_file_hash", sa.String(length=64), nullable=False),
            sa.Column("page_count", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_article_upload_provenance_article_id",
            "article_upload_provenance",
            ["article_id"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("article_upload_provenance"):
        op.drop_index(
            "ix_article_upload_provenance_article_id",
            table_name="article_upload_provenance",
        )
        op.drop_table("article_upload_provenance")
