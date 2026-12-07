from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    String, ForeignKey, DateTime,
    UniqueConstraint, CheckConstraint
)
from sqlalchemy.orm import Mapped, mapped_column

from Server.database.connection import Base


class ConversationMember(Base):

    __tablename__ = "conversation_members"

    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "user_id",
            name="uq_conversation_member"
        ),
        CheckConstraint(
            "role IN ('owner', 'admin', 'member')",
            name="ck_conversation_members_role"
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

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id"),
        index=True
    )

    role: Mapped[str] = mapped_column(
        String(20),
        default="member"
    )

    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc)
    )
