from uuid import UUID

from fastapi import HTTPException

from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from Server.models.conversation import Conversation

from Server.models.conversation_member import (
    ConversationMember
)

from Server.models.message import Message
from Server.models.message_status import MessageStatus

from Server.schemas.conversation import (
    ConversationResponse
)

from Server.schemas.message import (
    MessageStatusResponse
)

from Server.schemas.sync import (
    SyncConversationPage,
    SyncMessageItem,
    SyncMessagePage
)

from Server.services.conversation import (
    require_conversation
)

from Server.services.message import (
    list_messages
)


async def sync_conversations(
    db: AsyncSession,
    user_id: str,
    limit: int = 50,
    cursor: str | None = None
) -> SyncConversationPage:

    statement = (
        select(Conversation)
        .join(
            ConversationMember,
            ConversationMember.conversation_id
                == Conversation.id
        )
        .where(
            ConversationMember.user_id == user_id
        )
    )

    if cursor is not None:

        try:

            cursor_id = str(UUID(cursor))

        except ValueError:

            raise HTTPException(
                status_code=400,
                detail="Invalid conversation sync cursor"
            )

        statement = statement.where(
            Conversation.id > cursor_id
        )

    statement = (
        statement
        .order_by(Conversation.id.asc())
        .limit(limit + 1)
    )

    result = await db.execute(statement)

    conversations = list(
        result.scalars().all()
    )

    has_more = len(conversations) > limit

    conversations = conversations[:limit]

    next_cursor = None

    if has_more and conversations:

        next_cursor = conversations[-1].id

    return SyncConversationPage(
        items=[
            ConversationResponse.model_validate(
                conversation,
                from_attributes=True
            )
            for conversation in conversations
        ],
        next_cursor=next_cursor,
        has_more=has_more
    )


async def sync_messages(
    db: AsyncSession,
    conversation_id: str,
    user_id: str,
    limit: int = 50,
    cursor: str | None = None
) -> SyncMessagePage:

    page = await list_messages(
        db,
        conversation_id,
        user_id,
        limit,
        cursor
    )

    if not page.items:

        return SyncMessagePage(
            items=[],
            next_cursor=None,
            has_more=False
        )

    message_ids = [
        message.id
        for message in page.items
    ]

    statement = (
        select(MessageStatus)
        .join(
            Message,
            Message.id == MessageStatus.message_id
        )
        .join(
            ConversationMember,
            ConversationMember.conversation_id
                == Message.conversation_id
        )
        .where(
            Message.id.in_(message_ids),

            Message.conversation_id
                == conversation_id,

            ConversationMember.user_id == user_id,

            or_(
                Message.sender_id == user_id,
                MessageStatus.user_id == user_id
            )
        )
        .order_by(
            MessageStatus.message_id,
            MessageStatus.user_id
        )
    )

    result = await db.execute(statement)

    statuses_by_message = {}

    for status in result.scalars().all():

        statuses_by_message.setdefault(
            status.message_id,
            []
        ).append(
            MessageStatusResponse.model_validate(
                status
            )
        )

    # Revalidate membership before returning the page.

    await require_conversation(
        db,
        conversation_id,
        user_id
    )

    return SyncMessagePage(
        items=[
            SyncMessageItem(
                message=message,
                statuses=statuses_by_message.get(
                    message.id,
                    []
                )
            )
            for message in page.items
        ],
        next_cursor=page.next_cursor,
        has_more=page.has_more
    )
