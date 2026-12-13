from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator
)


from Server.schemas.conversation import (
    ConversationResponse
)

from Server.schemas.message import (
    MessageResponse,
    MessageStatusResponse
)

SyncEventType = Literal[
    "conversation.created",
    "conversation.member_added",
    "conversation.member_removed",
    "message.created",
    "message.delivered",
    "message.read",
    "message.deleted"
]


SyncCursor = Annotated[
    str,
    Field(
        min_length=71,
        max_length=71,
        pattern=r"^[A-Za-z0-9_-]{71}$"
    )
]


class SyncCheckpointResponse(BaseModel):

    cursor: SyncCursor


class SyncChangeResponse(BaseModel):

    model_config = ConfigDict(
        from_attributes=True
    )

    event_type: SyncEventType

    conversation_id: UUID

    message_id: UUID | None = None

    subject_user_id: UUID | None = None

    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def normalize_datetime(
        cls,
        value: datetime
    ) -> datetime:

        if value.tzinfo is None:

            return value.replace(
                tzinfo=timezone.utc
            )

        return value.astimezone(
            timezone.utc
        )


class SyncChangesResponse(BaseModel):

    items: list[SyncChangeResponse]

    next_cursor: SyncCursor

    has_more: bool


class SyncConversationPage(BaseModel):

    items: list[ConversationResponse]

    next_cursor: str | None = None

    has_more: bool = False


class SyncMessageItem(BaseModel):

    message: MessageResponse

    statuses: list[MessageStatusResponse]


class SyncMessagePage(BaseModel):

    items: list[SyncMessageItem]

    next_cursor: str | None = None

    has_more: bool = False
