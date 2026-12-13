from uuid import uuid4

from fastapi import HTTPException

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from Server.models.message import Message
from Server.models.message_status import MessageStatus
from Server.models.conversation_member import ConversationMember

from Server.schemas.message import (
    MessageCreate,
    MessageResponse
)

from Server.services.conversation import (
    require_conversation
)

from Server.services.sync_changes import (
    record_sync_changes,
    record_conversation_sync_change
)


def serialize_message(
    message: Message
) -> MessageResponse:

    result = MessageResponse.model_validate(
        message
    )

    if message.deleted_at is not None:

        result.content = None

    return result


async def find_client_message(
    db: AsyncSession,
    sender_id: str,
    client_message_id: str
) -> Message | None:

    result = await db.execute(
        select(Message).where(
            Message.sender_id == sender_id,
            Message.client_message_id == client_message_id
        )
    )

    return result.scalar_one_or_none()


def validate_duplicate(
    existing: Message,
    conversation_id: str,
    data: MessageCreate
) -> None:

    if (
        existing.conversation_id != conversation_id
        or existing.content != data.content
        or existing.message_type != data.message_type
    ):

        raise HTTPException(
            status_code=409,
            detail="Client message ID already used"
        )


async def send_message(
    db: AsyncSession,
    conversation_id: str,
    sender_id: str,
    data: MessageCreate
) -> tuple[MessageResponse, bool]:

    await require_conversation(
        db,
        conversation_id,
        sender_id
    )

    client_message_id = str(
        data.client_message_id
    )

    existing = await find_client_message(
        db,
        sender_id,
        client_message_id
    )

    if existing is not None:

        validate_duplicate(
            existing,
            conversation_id,
            data
        )

        return serialize_message(existing), False

    message = Message(
        id=str(uuid4()),
        conversation_id=conversation_id,
        sender_id=sender_id,
        client_message_id=client_message_id,
        content=data.content,
        message_type=data.message_type
    )

    db.add(message)

    try:

        await db.flush()

        result = await db.execute(
            select(ConversationMember.user_id).where(
                ConversationMember.conversation_id
                    == conversation_id,
                ConversationMember.user_id
                    != sender_id
            )
        )

        recipient_ids = result.scalars().all()

        db.add_all([
            MessageStatus(
                message_id=message.id,
                user_id=recipient_id,
                delivered_at=None,
                read_at=None
            )
            for recipient_id in recipient_ids
        ])

        # Revalidate membership after acquiring the write lock.
        await require_conversation(
            db,
            conversation_id,
            sender_id
        )

        await record_sync_changes(
            db=db,
            event_type="message.created",
            conversation_id=conversation_id,
            message_id=message.id,
            recipient_ids=set(recipient_ids) | {sender_id},
            subject_user_id=sender_id
        )

        await db.commit()

    except IntegrityError:

        await db.rollback()

        await require_conversation(
            db,
            conversation_id,
            sender_id
        )

        existing = await find_client_message(
            db,
            sender_id,
            client_message_id
        )

        if existing is not None:

            validate_duplicate(
                existing,
                conversation_id,
                data
            )

            return serialize_message(existing), False

        raise HTTPException(
            status_code=409,
            detail="Message creation conflict"
        )

    await db.refresh(message)

    return serialize_message(message), True


async def require_message(
    db: AsyncSession,
    message_id: str,
    user_id: str
) -> Message:

    message = await db.get(
        Message,
        message_id
    )

    if message is None:

        raise HTTPException(
            status_code=404,
            detail="Message not found"
        )

    await require_conversation(
        db,
        message.conversation_id,
        user_id
    )

    return message


async def get_message(
    db: AsyncSession,
    message_id: str,
    user_id: str
) -> MessageResponse:

    message = await require_message(
        db,
        message_id,
        user_id
    )

    return serialize_message(message)


def encode_message_cursor(
    message: Message
) -> str:

    import base64

    return base64.urlsafe_b64encode(
        message.id.encode("ascii")
    ).decode("ascii").rstrip("=")


def decode_message_cursor(
    cursor: str
) -> str:

    import base64
    import binascii

    from uuid import UUID

    try:

        padding = "=" * (-len(cursor) % 4)

        decoded = base64.b64decode(
            cursor + padding,
            altchars=b"-_",
            validate=True
        ).decode("ascii")

        return str(UUID(decoded))

    except (
        ValueError,
        UnicodeError,
        binascii.Error
    ):

        raise HTTPException(
            status_code=400,
            detail="Invalid message cursor"
        )


async def list_messages(
    db: AsyncSession,
    conversation_id: str,
    user_id: str,
    limit: int = 50,
    cursor: str | None = None
):

    from sqlalchemy import and_, or_

    from Server.schemas.message import (
        MessagePageResponse
    )

    await require_conversation(
        db,
        conversation_id,
        user_id
    )

    statement = select(Message).where(
        Message.conversation_id == conversation_id
    )

    if cursor is not None:

        cursor_id = decode_message_cursor(
            cursor
        )

        result = await db.execute(
            select(Message).where(
                Message.id == cursor_id,
                Message.conversation_id
                    == conversation_id
            )
        )

        cursor_message = result.scalar_one_or_none()

        if cursor_message is None:

            raise HTTPException(
                status_code=400,
                detail="Invalid message cursor"
            )

        statement = statement.where(
            or_(
                Message.created_at
                    < cursor_message.created_at,

                and_(
                    Message.created_at
                        == cursor_message.created_at,

                    Message.id
                        < cursor_message.id
                )
            )
        )

    statement = (
        statement
        .order_by(
            Message.created_at.desc(),
            Message.id.desc()
        )
        .limit(limit + 1)
    )

    result = await db.execute(statement)

    messages = list(
        result.scalars().all()
    )

    has_more = len(messages) > limit

    messages = messages[:limit]

    next_cursor = None

    if has_more and messages:

        next_cursor = encode_message_cursor(
            messages[-1]
        )

    return MessagePageResponse(
        items=[
            serialize_message(message)
            for message in messages
        ],
        next_cursor=next_cursor,
        has_more=has_more
    )


from datetime import datetime, timezone

from sqlalchemy import update, func

from Server.schemas.message import (
    MessageStatusResponse
)


async def require_message_recipient(
    db: AsyncSession,
    message_id: str,
    user_id: str
) -> MessageStatus:

    message = await require_message(
        db,
        message_id,
        user_id
    )

    if message.sender_id == user_id:

        raise HTTPException(
            status_code=403,
            detail="Sender cannot acknowledge own message"
        )

    if message.deleted_at is not None:

        raise HTTPException(
            status_code=409,
            detail="Message has been deleted"
        )

    result = await db.execute(
        select(MessageStatus).where(
            MessageStatus.message_id == message_id,
            MessageStatus.user_id == user_id
        )
    )

    status = result.scalar_one_or_none()

    if status is None:

        raise HTTPException(
            status_code=403,
            detail="User is not a message recipient"
        )

    return status


async def acknowledge_message(
    db: AsyncSession,
    message_id: str,
    user_id: str,
    mark_as_read: bool = False
) -> tuple[MessageStatusResponse, bool]:

    status = await require_message_recipient(
        db,
        message_id,
        user_id
    )

    status_id = status.id

    now = datetime.now(timezone.utc)

    valid_membership = (
        select(ConversationMember.id)
        .join(
            Message,
            Message.conversation_id
                == ConversationMember.conversation_id
        )
        .where(
            Message.id == message_id,
            Message.deleted_at.is_(None),
            ConversationMember.user_id == user_id
        )
        .exists()
    )

    conditions = (
        MessageStatus.id == status_id,
        valid_membership
    )

    # Atomic delivery transition.

    delivery_statement = (
        update(MessageStatus)
        .where(
            *conditions,
            MessageStatus.delivered_at.is_(None)
        )
        .values(
            delivered_at=now
        )
        .returning(MessageStatus)
        .execution_options(populate_existing=True)
    )

    delivery_result = await db.execute(
        delivery_statement
    )

    delivered = delivery_result.scalar_one_or_none()

    delivery_changed = delivered is not None

    read_changed = False

    # Atomic read transition.

    if mark_as_read:

        read_statement = (
            update(MessageStatus)
            .where(
                *conditions,
                MessageStatus.read_at.is_(None),
                MessageStatus.delivered_at.is_not(None)
            )
            .values(
                read_at=now
            )
            .returning(MessageStatus)
            .execution_options(populate_existing=True)
        )

        read_result = await db.execute(
            read_statement
        )

        read_changed = (
            read_result.scalar_one_or_none()
            is not None
        )

    result = await db.execute(
        select(MessageStatus)
        .where(*conditions)
        .execution_options(populate_existing=True)
    )

    updated = result.scalar_one_or_none()

    if updated is None:

        await db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Message acknowledgement conflict"
        )

    if delivery_changed or read_changed:

        message = await db.get(
            Message,
            message_id
        )

        membership_result = await db.execute(
            select(ConversationMember.user_id)
            .where(
                ConversationMember.conversation_id
                    == message.conversation_id,

                ConversationMember.user_id.in_(
                    [message.sender_id, user_id]
                )
            )
        )

        recipient_ids = set(
            membership_result.scalars().all()
        )

        if delivery_changed:

            await record_sync_changes(
                db=db,
                event_type="message.delivered",
                conversation_id=message.conversation_id,
                message_id=message_id,
                recipient_ids=recipient_ids,
                subject_user_id=user_id
            )

        if read_changed:

            await record_sync_changes(
                db=db,
                event_type="message.read",
                conversation_id=message.conversation_id,
                message_id=message_id,
                recipient_ids=recipient_ids,
                subject_user_id=user_id
            )

    response = MessageStatusResponse.model_validate(
        updated
    )

    changed = (
        read_changed
        if mark_as_read
        else delivery_changed
    )

    await db.commit()

    return response, changed


async def mark_message_delivered(
    db: AsyncSession,
    message_id: str,
    user_id: str
) -> tuple[MessageStatusResponse, bool]:

    return await acknowledge_message(
        db,
        message_id,
        user_id,
        mark_as_read=False
    )


async def mark_message_read(
    db: AsyncSession,
    message_id: str,
    user_id: str
) -> tuple[MessageStatusResponse, bool]:

    return await acknowledge_message(
        db,
        message_id,
        user_id,
        mark_as_read=True
    )


async def get_message_statuses(
    db: AsyncSession,
    message_id: str,
    user_id: str
) -> list[MessageStatusResponse]:

    message = await require_message(
        db,
        message_id,
        user_id
    )

    statement = select(MessageStatus).where(
        MessageStatus.message_id == message_id
    )

    if message.sender_id != user_id:

        statement = statement.where(
            MessageStatus.user_id == user_id
        )

    statement = statement.order_by(
        MessageStatus.user_id
    )

    result = await db.execute(statement)

    return [
        MessageStatusResponse.model_validate(status)
        for status in result.scalars().all()
    ]


async def delete_message(
    db: AsyncSession,
    message_id: str,
    user_id: str
) -> tuple[MessageResponse, bool]:

    message = await require_message(
        db,
        message_id,
        user_id
    )

    if message.sender_id != user_id:

        raise HTTPException(
            status_code=403,
            detail="Only the sender can delete a message"
        )

    now = datetime.now(timezone.utc)

    valid_membership = (
        select(ConversationMember.id)
        .where(
            ConversationMember.conversation_id
                == Message.conversation_id,

            ConversationMember.user_id == user_id
        )
        .correlate(Message)
        .exists()
    )

    conditions = (
        Message.id == message_id,
        Message.sender_id == user_id,
        valid_membership
    )

    statement = (
        update(Message)
        .where(
            *conditions,
            Message.deleted_at.is_(None)
        )
        .values(deleted_at=now)
        .returning(Message)
        .execution_options(populate_existing=True)
    )

    result = await db.execute(statement)

    deleted_message = result.scalar_one_or_none()

    changed = deleted_message is not None

    if not changed:

        result = await db.execute(
            select(Message)
            .where(*conditions)
            .execution_options(populate_existing=True)
        )

        deleted_message = result.scalar_one_or_none()

        if deleted_message is None:

            await db.rollback()

            raise HTTPException(
                status_code=409,
                detail="Message deletion conflict"
            )

    response = serialize_message(
        deleted_message
    )

    if changed:

        await record_conversation_sync_change(
            db=db,
            event_type="message.deleted",
            conversation_id=deleted_message.conversation_id,
            message_id=deleted_message.id,
            subject_user_id=user_id
        )

    await db.commit()

    return response, changed
