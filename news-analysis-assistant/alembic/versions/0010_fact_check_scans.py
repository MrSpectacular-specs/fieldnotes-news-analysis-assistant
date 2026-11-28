"""Persist claim-level fact-check search results for the verification alerts UI.

Revision ID: 0010_fact_check_scans
Revises: 0009_event_reports
Create Date: 2026-11-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_fact_check_scans"
down_revision = "0009_event_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("articles")}
    if "fact_check_json" not in columns:
        op.add_column("articles", sa.Column("fact_check_json", sa.Text(), nullable=True))
    if "fact_check_checked_at" not in columns:
        op.add_column("articles", sa.Column("fact_check_checked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("articles")}
    if "fact_check_checked_at" in columns:
        op.drop_column("articles", "fact_check_checked_at")
    if "fact_check_json" in columns:
        op.drop_column("articles", "fact_check_json")
