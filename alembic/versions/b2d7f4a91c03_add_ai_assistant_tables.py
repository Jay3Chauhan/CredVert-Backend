"""add AI assistant tables, pgvector, and full-text search

Revision ID: b2d7f4a91c03
Revises: f1e2d3c4b5a6
Create Date: 2026-12-26 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.ai import EMBEDDING_DIMENSIONS, Vector


revision: str = "b2d7f4a91c03"
down_revision: Union[str, None] = "f1e2d3c4b5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    is_postgres = op.get_bind().dialect.name == "postgresql"
    if is_postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "ai_documents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("source_key", sa.String(220), nullable=False, unique=True),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("section", sa.String(50), nullable=False),
        sa.Column("card_id", sa.Integer(), sa.ForeignKey("credit_cards.id", ondelete="CASCADE"), nullable=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("source_url", sa.String(500), nullable=True),
        sa.Column("embedding", Vector(EMBEDDING_DIMENSIONS), nullable=True),
        sa.Column("embedding_model", sa.String(80), nullable=True),
        *_timestamps(),
    )
    op.create_index("ix_ai_documents_source_type", "ai_documents", ["source_type"])
    op.create_index("ix_ai_documents_card_id", "ai_documents", ["card_id"])
    if is_postgres:
        op.execute(
            "ALTER TABLE ai_documents ADD COLUMN tsv tsvector GENERATED ALWAYS AS "
            "(setweight(to_tsvector('english', title), 'A') || to_tsvector('english', content)) STORED"
        )
        op.execute("CREATE INDEX ix_ai_documents_tsv ON ai_documents USING gin (tsv)")
        # No vector index on purpose. An exact scan of a few thousand rows takes
        # milliseconds and has perfect recall. Add HNSW past roughly 50,000 rows.

    op.create_table(
        "ai_conversations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("title", sa.String(120), nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_ai_conversations_user_id", "ai_conversations", ["user_id"])

    op.create_table(
        "ai_messages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "conversation_id",
            sa.String(36),
            sa.ForeignKey("ai_conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("model", sa.String(120), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("feedback", sa.String(500), nullable=True),
        *_timestamps(),
    )
    op.create_index("ix_ai_messages_conversation_id", "ai_messages", ["conversation_id"])


def downgrade() -> None:
    # The vector extension stays: other tables may use it by then.
    op.drop_table("ai_messages")
    op.drop_table("ai_conversations")
    op.drop_table("ai_documents")
