from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator
)


class MessageCreate(BaseModel):

    model_config = ConfigDict(extra="forbid")

    client_message_id: UUID

    content: str = Field(
        min_length=1,
        max_length=10000
    )

    message_type: Literal["text"] = "text"

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:

        if not value.strip():
            raise ValueError(
                "Message content cannot be empty"
            )

        return value


class MessageResponse(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    sender_id: str
    client_message_id: str

    content: str | None

    message_type: str

    created_at: datetime
    deleted_at: datetime | None = None

    @field_validator(
        "created_at",
        "deleted_at"
    )
    @classmethod
    def normalize_datetime(
        cls,
        value: datetime | None
    ) -> datetime | None:

        if value is not None:

            if value.tzinfo is None:
                return value.replace(
                    tzinfo=timezone.utc
                )

            return value.astimezone(
                timezone.utc
            )

        return value


class MessagePageResponse(BaseModel):

    items: list[MessageResponse]

    next_cursor: str | None = None

    has_more: bool


class MessageStatusResponse(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: str
    message_id: str
    user_id: str

    delivered_at: datetime | None = None
    read_at: datetime | None = None

    @field_validator("delivered_at", "read_at")
    @classmethod
    def normalize_datetime(
        cls,
        value: datetime | None
    ) -> datetime | None:

        if value is not None:

            if value.tzinfo is None:
                return value.replace(
                    tzinfo=timezone.utc
                )

            return value.astimezone(
                timezone.utc
            )

        return value

    @computed_field
    @property
    def status(self) -> Literal["sent", "delivered", "read"]:

        if self.read_at is not None:
            return "read"

        if self.delivered_at is not None:
            return "delivered"

        return "sent"
