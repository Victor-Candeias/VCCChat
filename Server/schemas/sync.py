from pydantic import BaseModel

from Server.schemas.conversation import (
    ConversationResponse
)

from Server.schemas.message import (
    MessageResponse,
    MessageStatusResponse
)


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
