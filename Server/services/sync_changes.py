from collections.abc import Iterable
from datetime import datetime, timezone

from sqlalchemy import select, update, func
from sqlalchemy.ext.asyncio import AsyncSession

from Server.models.sync_change import SyncChange
from Server.models.sync_state import SyncState
from Server.models.conversation_member import ConversationMember


SYNC_EVENT_TYPES = frozenset({
    "conversation.created",
    "conversation.member_added",
    "conversation.member_removed",
    "message.created",
    "message.delivered",
    "message.read",
    "message.deleted"
})


MESSAGE_EVENT_TYPES = frozenset({
    "message.created",
    "message.delivered",
    "message.read",
    "message.deleted"
})


async def get_conversation_recipient_ids(
    db: AsyncSession,
    conversation_id: str
) -> list[str]:

    result = await db.execute(
        select(ConversationMember.user_id)
        .where(
            ConversationMember.conversation_id
            == conversation_id
        )
        .order_by(ConversationMember.user_id)
    )

    return list(result.scalars().all())


async def record_sync_changes(
    db: AsyncSession,
    event_type: str,
    conversation_id: str,
    recipient_ids: Iterable[str],
    message_id: str | None = None,
    subject_user_id: str | None = None
) -> list[SyncChange]:

    if event_type not in SYNC_EVENT_TYPES:

        raise ValueError(
            f"Unsupported sync event: {event_type}"
        )

    if event_type in MESSAGE_EVENT_TYPES:

        if not message_id:

            raise ValueError(
                "Message event requires message_id"
            )

    elif message_id is not None:

        raise ValueError(
            "Conversation event cannot contain message_id"
        )

    if event_type in {
        "conversation.member_added",
        "conversation.member_removed",
        "message.delivered",
        "message.read"
    } and not subject_user_id:

        raise ValueError(
            "Event requires subject_user_id"
        )

    recipients = sorted(set(recipient_ids))

    if not recipients:

        return []

    now = datetime.now(timezone.utc)

    changes = [
        SyncChange(
            event_type=event_type,
            conversation_id=conversation_id,
            message_id=message_id,
            user_id=recipient_id,
            subject_user_id=subject_user_id,
            created_at=now
        )
        for recipient_id in recipients
    ]

    db.add_all(changes)

    await db.flush()

    last_sequence_id = max(
        change.sequence_id
        for change in changes
    )

    result = await db.execute(
        update(SyncState)
        .where(SyncState.id == 1)
        .values(
            last_sequence_id=func.max(
                SyncState.last_sequence_id,
                last_sequence_id
            )
        )
        .returning(SyncState.id)
    )

    if result.scalar_one_or_none() is None:

        raise RuntimeError(
            "Persistent synchronization state not initialized"
        )

    return changes


async def record_conversation_sync_change(
    db: AsyncSession,
    event_type: str,
    conversation_id: str,
    additional_recipient_ids: Iterable[str] = (),
    message_id: str | None = None,
    subject_user_id: str | None = None
) -> list[SyncChange]:

    recipient_ids = set(
        await get_conversation_recipient_ids(
            db,
            conversation_id
        )
    )

    recipient_ids.update(
        additional_recipient_ids
    )

    return await record_sync_changes(
        db=db,
        event_type=event_type,
        conversation_id=conversation_id,
        recipient_ids=recipient_ids,
        message_id=message_id,
        subject_user_id=subject_user_id
    )


async def acquire_sync_write_lock(
    db: AsyncSession
) -> None:

    # Acquire the SQLite write lock before reading
    # authorization data that must remain valid
    # until the transaction commits.

    statement = (
        update(SyncState)
        .where(SyncState.id == 1)
        .values(
            last_sequence_id=SyncState.last_sequence_id
        )
        .returning(SyncState.id)
        .execution_options(
            synchronize_session=False
        )
    )

    result = await db.execute(statement)

    if result.scalar_one_or_none() is None:

        raise RuntimeError(
            "Persistent synchronization state not initialized"
        )
