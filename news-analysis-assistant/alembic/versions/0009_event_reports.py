"""Persist fixed-template reports and reviewed claim selections.

Revision ID: 0009_event_reports
Revises: 0008_event_clusters
Create Date: 2026-11-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_event_reports"
down_revision = "0008_event_clusters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "reports" not in tables:
        op.create_table(
            "reports",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("event_cluster_id", sa.Integer(), sa.ForeignKey("event_clusters.id", ondelete="SET NULL"), nullable=True),
            sa.Column("template", sa.String(length=64), nullable=False),
            sa.Column("params_json", sa.Text(), nullable=False),
            sa.Column("content_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_reports_event_cluster_id", "reports", ["event_cluster_id"])

    tables = set(sa.inspect(bind).get_table_names())
    if "report_items" not in tables:
        op.create_table(
            "report_items",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("report_id", sa.Integer(), sa.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False),
            sa.Column("claim_id", sa.Integer(), sa.ForeignKey("claims.id", ondelete="SET NULL"), nullable=True),
            sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id", ondelete="SET NULL"), nullable=True),
            sa.Column("paragraph_index", sa.Integer(), nullable=False),
            sa.Column("ordinal", sa.Integer(), nullable=False),
            sa.UniqueConstraint("report_id", "ordinal", name="uq_report_items_report_ordinal"),
        )
        op.create_index("ix_report_items_report_id", "report_items", ["report_id"])
        op.create_index("ix_report_items_claim_id", "report_items", ["claim_id"])
        op.create_index("ix_report_items_article_id", "report_items", ["article_id"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "report_items" in tables:
        op.drop_table("report_items")
    tables = set(sa.inspect(bind).get_table_names())
    if "reports" in tables:
        op.drop_table("reports")
