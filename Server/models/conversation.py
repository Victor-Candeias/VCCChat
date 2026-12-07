from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    String, ForeignKey, DateTime, CheckConstraint
)
from sqlalchemy.orm import Mapped, mapped_column

from Server.database.connection import Base


class Conversation(Base):

    __tablename__ = "conversations"

    __table_args__ = (
        CheckConstraint(
            "type IN ('private', 'group')",
            name="ck_conversations_type"
        ),
        CheckConstraint(
            "(type = 'private' AND private_key IS NOT NULL) "
            "OR (type = 'group' AND private_key IS NULL)",
            name="ck_conversations_private_key"
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4())
    )

    type: Mapped[str] = mapped_column(
        String(20)
    )

    name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True
    )

    created_by: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id"),
        index=True
    )

    private_key: Mapped[str | None] = mapped_column(
        String(73),
        unique=True,
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc)
    )
