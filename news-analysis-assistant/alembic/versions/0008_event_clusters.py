"""Add editable event clusters and unique article membership.

Revision ID: 0008_event_clusters
Revises: 0007_step9_ingestion_failures
Create Date: 2026-11-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_event_clusters"
down_revision = "0007_step9_ingestion_failures"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "event_clusters" not in existing:
        op.create_table(
            "event_clusters",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("label", sa.String(length=255), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
    existing = set(sa.inspect(bind).get_table_names())
    if "article_event_memberships" not in existing:
        op.create_table(
            "article_event_memberships",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("cluster_id", sa.Integer(), sa.ForeignKey("event_clusters.id", ondelete="CASCADE"), nullable=False),
            sa.Column("article_id", sa.Integer(), sa.ForeignKey("articles.id", ondelete="CASCADE"), nullable=False),
            sa.Column("similarity", sa.Float(), nullable=True),
            sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("article_id", name="uq_article_event_memberships_article"),
        )
        op.create_index("ix_article_event_memberships_cluster_id", "article_event_memberships", ["cluster_id"])
        op.create_index("ix_article_event_memberships_article_id", "article_event_memberships", ["article_id"])


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "article_event_memberships" in existing:
        op.drop_table("article_event_memberships")
    existing = set(sa.inspect(bind).get_table_names())
    if "event_clusters" in existing:
        op.drop_table("event_clusters")
