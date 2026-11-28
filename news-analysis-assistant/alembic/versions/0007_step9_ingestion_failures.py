"""Step 9 ingestion failures table preserving all Steps 1–8 tables and data.

Revision ID: 0007_step9_ingestion_failures
Revises: 0006_step8_rss_provenance
Create Date: 2026-11-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_step9_ingestion_failures"
down_revision = "0006_step8_rss_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "ingestion_failures" not in existing_tables:
        op.create_table(
            "ingestion_failures",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("url", sa.String(length=2048), nullable=False),
            sa.Column("outlet_name", sa.String(length=255), nullable=True),
            sa.Column(
                "ingest_mode",
                sa.String(length=32),
                nullable=False,
                server_default="url",
            ),
            sa.Column(
                "stage",
                sa.String(length=64),
                nullable=False,
                server_default="url_fetch",
            ),
            sa.Column(
                "status",
                sa.String(length=32),
                nullable=False,
                server_default="partial",
            ),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("error_message", sa.Text(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "ingestion_failures" in existing_tables:
        op.drop_table("ingestion_failures")
