from uuid import uuid4

from sqlalchemy import String, ForeignKey, BigInteger
from sqlalchemy.orm import Mapped, mapped_column

from Server.database.connection import Base


class UserSession(Base):

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid4())
    )

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True
    )

    refresh_token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True
    )

    created_at: Mapped[int] = mapped_column(BigInteger)

    expires_at: Mapped[int] = mapped_column(BigInteger)

    revoked_at: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True
    )
