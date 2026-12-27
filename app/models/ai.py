"""
AI assistant models: the searchable knowledge index, conversations, and messages.

Privacy: message text is redacted (card numbers, CVV, OTP, phone, email, PAN) before it
is stored. Conversations expire; see AI_RETENTION_DAYS_* in the settings.
"""

import uuid
from typing import Any, Optional

from sqlalchemy import JSON, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import UserDefinedType

from app.models.base import Base, TimestampMixin

EMBEDDING_DIMENSIONS = 768


class Vector(UserDefinedType):
    """Minimal pgvector column. Avoids the pgvector package, which pulls in numpy."""

    cache_ok = True

    def __init__(self, dimensions: int):
        self.dimensions = dimensions

    def get_col_spec(self, **_: Any) -> str:
        return f"vector({self.dimensions})"

    def bind_processor(self, dialect: Any):
        return lambda value: None if value is None else to_vector_literal(value)

    def result_processor(self, dialect: Any, coltype: Any):
        return lambda value: None if value is None else [float(x) for x in value[1:-1].split(",")]


def to_vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


class AiDocument(Base, TimestampMixin):
    """One retrievable passage: part of a card, or one question and answer."""

    __tablename__ = "ai_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_key: Mapped[str] = mapped_column(String(220), unique=True, nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), index=True, nullable=False)  # card, guide
    section: Mapped[str] = mapped_column(String(50), nullable=False)
    card_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("credit_cards.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    embedding: Mapped[Optional[list[float]]] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS), nullable=True, deferred=True
    )
    embedding_model: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)


class AiConversation(Base, TimestampMixin):
    __tablename__ = "ai_conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)

    messages: Mapped[list["AiMessage"]] = relationship(
        "AiMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="AiMessage.id",
    )


class AiMessage(Base, TimestampMixin):
    __tablename__ = "ai_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("ai_conversations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)  # user, assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Assistant only: cards, sources, suggestions, grounding, and the query plan.
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rating: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 1 or -1
    feedback: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    conversation: Mapped["AiConversation"] = relationship(
        "AiConversation", back_populates="messages"
    )
