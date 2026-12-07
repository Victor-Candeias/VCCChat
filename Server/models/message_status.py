from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    String, ForeignKey, DateTime,
    UniqueConstraint
)
from sqlalchemy.orm import Mapped, mapped_column

from Server.database.connection import Base


class MessageStatus(Base):

    __tablename__ = "message_status"

    __table_args__ = (
        UniqueConstraint(
            "message_id",
            "user_id",
            name="uq_message_status_user"
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4())
    )

    message_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey(
            "messages.id",
            ondelete="CASCADE"
        ),
        index=True
    )

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id"),
        index=True
    )

    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
