from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    String, Text, ForeignKey, DateTime,
    Index, UniqueConstraint, CheckConstraint
)
from sqlalchemy.orm import Mapped, mapped_column

from Server.database.connection import Base


class Message(Base):

    __tablename__ = "messages"

    __table_args__ = (
        UniqueConstraint(
            "sender_id",
            "client_message_id",
            name="uq_messages_client_id"
        ),
        Index(
            "ix_messages_conversation_created",
            "conversation_id",
            "created_at"
        ),
        CheckConstraint(
            "message_type IN "
            "('text', 'image', 'video', 'audio', 'document')",
            name="ck_messages_type"
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4())
    )

    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "conversations.id",
            ondelete="CASCADE"
        ),
        index=True
    )

    sender_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id"),
        index=True
    )

    client_message_id: Mapped[str] = mapped_column(
        String(36)
    )

    content: Mapped[str] = mapped_column(
        Text
    )

    message_type: Mapped[str] = mapped_column(
        String(20),
        default="text"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc)
    )

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
