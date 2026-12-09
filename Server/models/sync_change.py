from datetime import datetime, timezone

from sqlalchemy import (
    Integer,
    String,
    DateTime,
    Index
)

from sqlalchemy.orm import (
    Mapped,
    mapped_column
)

from Server.database.connection import Base


class SyncChange(Base):

    __tablename__ = "sync_changes"

    __table_args__ = (
        Index(
            "ix_sync_changes_user_sequence",
            "user_id",
            "sequence_id"
        ),
        Index(
            "ix_sync_changes_created_at",
            "created_at"
        ),
        {
            "sqlite_autoincrement": True
        }
    )

    sequence_id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True
    )

    event_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False
    )

    conversation_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False
    )

    message_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True
    )

    user_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False
    )

    subject_user_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc)
    )
