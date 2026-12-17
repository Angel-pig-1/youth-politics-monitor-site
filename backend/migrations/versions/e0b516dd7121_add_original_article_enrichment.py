"""add original article enrichment

Revision ID: e0b516dd7121
Revises: 8e022924c0e0
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e0b516dd7121"
down_revision: Union[str, Sequence[str], None] = "8e022924c0e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "article_contents" not in inspector.get_table_names():
        op.create_table(
            "article_contents",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("candidate_id", sa.String(length=36), nullable=False),
            sa.Column("url", sa.Text(), nullable=False),
            sa.Column("final_url", sa.Text(), nullable=True),
            sa.Column("http_status", sa.Integer(), nullable=True),
            sa.Column("title_original", sa.Text(), nullable=True),
            sa.Column("content_text", sa.Text(), nullable=True),
            sa.Column("raw_path", sa.Text(), nullable=True),
            sa.Column("sha256", sa.String(length=64), nullable=True),
            sa.Column("content_status", sa.String(length=40), nullable=False),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("generated_json", sa.JSON(), nullable=True),
            sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["candidate_id"], ["bulk_candidates.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_article_contents_candidate_id", "article_contents", ["candidate_id"], unique=True)
        op.create_index("ix_article_contents_content_status", "article_contents", ["content_status"], unique=False)
    columns = [column["name"] for column in sa.inspect(op.get_bind()).get_columns("event_candidates")]
    if "analysis_text" not in columns:
        op.add_column("event_candidates", sa.Column("analysis_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("event_candidates", "analysis_text")
    op.drop_index("ix_article_contents_content_status", table_name="article_contents")
    op.drop_index("ix_article_contents_candidate_id", table_name="article_contents")
    op.drop_table("article_contents")
