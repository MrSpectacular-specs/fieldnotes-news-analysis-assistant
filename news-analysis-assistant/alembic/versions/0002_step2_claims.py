"""Step 2 claims table tied to articles and paragraph indexes.

Revision ID: 0002_step2_claims
Revises: 0001_step1_initial_schema
Create Date: 2026-11-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0002_step2_claims"
down_revision = "0001_step1_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("claims"):
        op.create_table(
            "claims",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "article_id",
                sa.Integer(),
                sa.ForeignKey("articles.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("paragraph_index", sa.Integer(), nullable=False),
            sa.Column("quote", sa.Text(), nullable=False),
            sa.Column("claim_text", sa.Text(), nullable=False),
            sa.Column("claim_type", sa.String(length=64), nullable=True),
            sa.Column("source_flag", sa.String(length=32), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["article_id", "paragraph_index"],
                ["paragraphs.article_id", "paragraphs.index"],
                name="fk_claims_article_paragraph",
                ondelete="CASCADE",
            ),
        )
        op.create_index("ix_claims_article_id", "claims", ["article_id"])
        op.create_index(
            "ix_claims_article_paragraph",
            "claims",
            ["article_id", "paragraph_index"],
        )


def downgrade() -> None:
    op.drop_index("ix_claims_article_paragraph", table_name="claims")
    op.drop_index("ix_claims_article_id", table_name="claims")
    op.drop_table("claims")
