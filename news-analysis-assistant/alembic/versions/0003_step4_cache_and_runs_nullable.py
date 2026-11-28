"""Step 4 persistent model cache, removed-claim review tombstones, and nullable run usage fields.

Revision ID: 0003_step4_cache_and_runs_nullable
Revises: 0002_step2_claims
Create Date: 2026-11-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0003_step4_cache_and_runs_nullable"
down_revision = "0002_step2_claims"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("model_cache"):
        op.create_table(
            "model_cache",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("operation", sa.String(length=64), nullable=False),
            sa.Column("content_hash", sa.String(length=64), nullable=False),
            sa.Column("provider", sa.String(length=128), nullable=False),
            sa.Column("model", sa.String(length=255), nullable=False),
            sa.Column("prompt_version", sa.String(length=64), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "operation",
                "content_hash",
                "provider",
                "model",
                "prompt_version",
                name="uq_model_cache_key",
            ),
        )

    if not inspector.has_table("removed_claims"):
        op.create_table(
            "removed_claims",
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
            sa.Column("removed_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "article_id",
                "paragraph_index",
                "quote",
                "claim_text",
                name="uq_removed_claims_identity",
            ),
        )
        op.create_index("ix_removed_claims_article_id", "removed_claims", ["article_id"])

    # Make runs.tokens and runs.cost nullable so unavailable usage metadata is stored as NULL.
    if inspector.has_table("runs"):
        cols = {col["name"]: col for col in inspector.get_columns("runs")}
        needs_tokens = "tokens" in cols and not cols["tokens"].get("nullable", True)
        needs_cost = "cost" in cols and not cols["cost"].get("nullable", True)
        if needs_tokens or needs_cost:
            with op.batch_alter_table("runs") as batch_op:
                if needs_tokens:
                    batch_op.alter_column(
                        "tokens",
                        existing_type=sa.Integer(),
                        nullable=True,
                        server_default=None,
                    )
                if needs_cost:
                    batch_op.alter_column(
                        "cost",
                        existing_type=sa.Float(),
                        nullable=True,
                        server_default=None,
                    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("removed_claims"):
        op.drop_index("ix_removed_claims_article_id", table_name="removed_claims")
        op.drop_table("removed_claims")

    if inspector.has_table("model_cache"):
        op.drop_table("model_cache")

    if inspector.has_table("runs"):
        op.execute("UPDATE runs SET tokens = 0 WHERE tokens IS NULL")
        op.execute("UPDATE runs SET cost = 0.0 WHERE cost IS NULL")
        with op.batch_alter_table("runs") as batch_op:
            batch_op.alter_column(
                "tokens",
                existing_type=sa.Integer(),
                nullable=False,
                server_default="0",
            )
            batch_op.alter_column(
                "cost",
                existing_type=sa.Float(),
                nullable=False,
                server_default="0.0",
            )
