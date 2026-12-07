import logging
import time

from sqlalchemy import select, or_

from Server.database.connection import (
    AsyncSessionLocal
)

from Server.models.user import User
from Server.models.session import UserSession
from Server.models.message import Message
from Server.models.message_status import MessageStatus

from Server.models.conversation_member import (
    ConversationMember
)

from Server.schemas.message import (
    MessageResponse,
    MessageStatusResponse
)

from Server.realtime.connection_manager import (
    Connection,
    ConnectionManager
)

from Server.realtime.events import (
    EventType,
    create_event
)


logger = logging.getLogger(__name__)


async def get_message_recipient_ids(
    message: MessageResponse
) -> set[str]:

    async with AsyncSessionLocal() as db:

        result = await db.execute(
            select(MessageStatus.user_id).where(
                MessageStatus.message_id == message.id
            )
        )

        recipient_ids = set(
            result.scalars().all()
        )

    recipient_ids.add(message.sender_id)

    return recipient_ids


async def can_receive_message(
    connection: Connection,
    message: MessageResponse,
    *,
    allow_deleted: bool = False,
    status_user_id: str | None = None
) -> bool:

    if not connection.active:
        return False

    if connection.session_id is None:
        return False

    if connection.expires_at is None:
        return False

    if status_user_id is not None:

        if connection.user_id not in (
            message.sender_id,
            status_user_id
        ):
            return False

    now = time.time()

    if connection.expires_at <= now:
        return False

    async with AsyncSessionLocal() as db:

        statement = (
            select(UserSession.id)

            .join(
                User,
                User.id == UserSession.user_id
            )

            .join(
                ConversationMember,
                ConversationMember.user_id == User.id
            )

            .join(
                Message,
                Message.conversation_id
                    == ConversationMember.conversation_id
            )

            .where(
                UserSession.id
                    == connection.session_id,

                UserSession.user_id
                    == connection.user_id,

                UserSession.revoked_at.is_(None),

                UserSession.expires_at > now,

                User.is_active.is_(True),

                ConversationMember.conversation_id
                    == message.conversation_id,

                Message.id == message.id,

                (
                    Message.deleted_at.is_not(None)
                    if allow_deleted
                    else Message.deleted_at.is_(None)
                ),

                or_(
                    Message.sender_id
                        == connection.user_id,

                    select(MessageStatus.id)
                    .where(
                        MessageStatus.message_id
                            == Message.id,

                        MessageStatus.user_id
                            == connection.user_id
                    )
                    .correlate(Message)
                    .exists()
                )
            )
        )

        result = await db.execute(statement)

        authorized = (
            result.scalar_one_or_none() is not None
        )

    return (
        authorized
        and connection.active
        and connection.expires_at > time.time()
    )


async def publish_message_created(
    manager: ConnectionManager,
    message: MessageResponse
) -> int:

    try:

        recipient_ids = (
            await get_message_recipient_ids(message)
        )

        event = create_event(
            EventType.MESSAGE_CREATED,
            message.model_dump(mode="json")
        )

        async def authorize(
            connection: Connection
        ) -> bool:

            return await can_receive_message(
                connection,
                message
            )

        sent_count = await manager.send_to_users(
            recipient_ids,
            event,
            authorize=authorize
        )

        logger.debug(
            "Message event published: message=%s devices=%s",
            message.id,
            sent_count
        )

        return sent_count

    except Exception:

        logger.exception(
            "Message event publication failed: message=%s",
            message.id
        )

        return 0


async def publish_message_status(
    manager: ConnectionManager,
    status: MessageStatusResponse,
    event_type: EventType
) -> int:

    try:

        if event_type not in (
            EventType.MESSAGE_DELIVERED,
            EventType.MESSAGE_READ
        ):
            raise ValueError("Invalid status event type")

        async with AsyncSessionLocal() as db:

            message = await db.get(
                Message,
                status.message_id
            )

            if (
                message is None
                or message.deleted_at is not None
            ):
                return 0

            message_response = (
                MessageResponse.model_validate(
                    message
                )
            )

        recipient_ids = {
            message_response.sender_id,
            status.user_id
        }

        event = create_event(
            event_type,
            status.model_dump(mode="json")
        )

        async def authorize(
            connection: Connection
        ) -> bool:

            return await can_receive_message(
                connection,
                message_response,
                status_user_id=status.user_id
            )

        sent_count = await manager.send_to_users(
            recipient_ids,
            event,
            authorize=authorize
        )

        logger.debug(
            "Status event published: message=%s type=%s devices=%s",
            status.message_id,
            event_type.value,
            sent_count
        )

        return sent_count

    except Exception:

        logger.exception(
            "Message status publication failed: message=%s",
            status.message_id
        )

        return 0


async def publish_message_deleted(
    manager: ConnectionManager,
    message: MessageResponse
) -> int:

    try:

        if message.deleted_at is None:
            return 0

        recipient_ids = (
            await get_message_recipient_ids(message)
        )

        payload = message.model_dump(mode="json")

        # Never expose deleted message content.

        payload["content"] = None

        event = create_event(
            EventType.MESSAGE_DELETED,
            payload
        )

        async def authorize(
            connection: Connection
        ) -> bool:

            return await can_receive_message(
                connection,
                message,
                allow_deleted=True
            )

        sent_count = await manager.send_to_users(
            recipient_ids,
            event,
            authorize=authorize
        )

        logger.debug(
            "Deletion event published: message=%s devices=%s",
            message.id,
            sent_count
        )

        return sent_count

    except Exception:

        logger.exception(
            "Message deletion publication failed: message=%s",
            message.id
        )

        return 0
