"""Step 1 initial schema: sources, articles, paragraphs, and runs.

Revision ID: 0001_step1_initial_schema
Revises:
Create Date: 2026-11-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0001_step1_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("sources"):
        op.create_table(
            "sources",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("domain", sa.String(length=255), nullable=True, unique=True),
            sa.Column("quality_notes", sa.Text(), nullable=True),
        )

    if not inspector.has_table("articles"):
        op.create_table(
            "articles",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("url", sa.String(length=2048), nullable=True),
            sa.Column(
                "outlet_id",
                sa.Integer(),
                sa.ForeignKey("sources.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("title", sa.String(length=512), nullable=True),
            sa.Column("author", sa.String(length=255), nullable=True),
            sa.Column("published_at", sa.String(length=128), nullable=True),
            sa.Column("raw_text", sa.Text(), nullable=False),
            sa.Column("content_hash", sa.String(length=64), nullable=False),
            sa.Column("raw_html_hash", sa.String(length=64), nullable=True),
            sa.Column("language", sa.String(length=32), nullable=True),
            sa.Column("ingest_mode", sa.String(length=32), nullable=False, server_default="manual"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="ingested"),
            sa.Column("summary_json", sa.Text(), nullable=True),
            sa.Column("summary_prompt_version", sa.String(length=64), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_articles_content_hash", "articles", ["content_hash"])

    if not inspector.has_table("paragraphs"):
        op.create_table(
            "paragraphs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "article_id",
                sa.Integer(),
                sa.ForeignKey("articles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("index", sa.Integer(), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.UniqueConstraint("article_id", "index", name="uq_paragraphs_article_index"),
        )
        op.create_index("ix_paragraphs_article_id", "paragraphs", ["article_id"])

    if not inspector.has_table("runs"):
        op.create_table(
            "runs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "article_id",
                sa.Integer(),
                sa.ForeignKey("articles.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("provider", sa.String(length=128), nullable=False),
            sa.Column("model", sa.String(length=255), nullable=False),
            sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cost", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("latency", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("prompt_version", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_runs_article_id", "runs", ["article_id"])


def downgrade() -> None:
    op.drop_index("ix_runs_article_id", table_name="runs")
    op.drop_table("runs")
    op.drop_index("ix_paragraphs_article_id", table_name="paragraphs")
    op.drop_table("paragraphs")
    op.drop_index("ix_articles_content_hash", table_name="articles")
    op.drop_table("articles")
    op.drop_table("sources")
