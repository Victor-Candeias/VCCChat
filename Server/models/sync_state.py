from uuid import uuid4

from sqlalchemy import (
    Integer,
    String,
    CheckConstraint
)

from sqlalchemy.orm import (
    Mapped,
    mapped_column
)

from Server.database.connection import Base


class SyncState(Base):

    __tablename__ = "sync_state"

    __table_args__ = (
        CheckConstraint(
            "id = 1",
            name="ck_sync_state_singleton"
        ),
        CheckConstraint(
            "last_sequence_id >= 0",
            name="ck_sync_state_last_sequence"
        ),
        CheckConstraint(
            "min_valid_sequence_id >= 0 "
            "AND min_valid_sequence_id <= last_sequence_id",
            name="ck_sync_state_valid_sequence"
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=False
    )

    last_sequence_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0
    )

    min_valid_sequence_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0
    )

    generation_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        default=lambda: str(uuid4())
    )
