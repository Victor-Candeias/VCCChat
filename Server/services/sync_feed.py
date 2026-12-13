from fastapi import HTTPException

from sqlalchemy import (
    select,
    and_,
    or_
)

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from Server.models.conversation_member import (
    ConversationMember
)

from Server.models.sync_change import SyncChange
from Server.models.sync_state import SyncState

from Server.schemas.sync import (
    SyncChangeResponse,
    SyncChangesResponse
)

from Server.security.sync_cursor import (
    encode_sync_cursor,
    decode_sync_cursor
)


async def get_incremental_changes(
    db: AsyncSession,
    user_id: str,
    cursor: str,
    limit: int
) -> SyncChangesResponse:

    generation_result = await db.execute(
        select(SyncState.generation_id)
        .where(SyncState.id == 1)
    )

    generation_id = generation_result.scalar_one_or_none()

    if generation_id is None:

        raise HTTPException(
            status_code=500,
            detail="Synchronization state unavailable"
        )

    sequence_id = decode_sync_cursor(
        cursor,
        user_id,
        generation_id=generation_id
    )

    later_boundary = aliased(SyncChange)

    current_membership = (
        select(1)
        .select_from(ConversationMember)
        .where(
            ConversationMember.conversation_id
            == SyncChange.conversation_id,

            ConversationMember.user_id
            == user_id
        )
        .correlate(SyncChange)
        .exists()
    )

    newer_membership_boundary = (
        select(1)
        .select_from(later_boundary)
        .where(
            later_boundary.user_id == user_id,

            later_boundary.conversation_id
            == SyncChange.conversation_id,

            later_boundary.subject_user_id
            == user_id,

            later_boundary.event_type.in_(
                (
                    "conversation.member_added",
                    "conversation.member_removed"
                )
            ),

            later_boundary.sequence_id
            > SyncChange.sequence_id,

            later_boundary.sequence_id
            <= SyncState.last_sequence_id
        )
        .correlate(SyncChange, SyncState)
        .exists()
    )

    own_removal = and_(
        SyncChange.event_type
        == "conversation.member_removed",

        SyncChange.subject_user_id
        == user_id
    )

    authorized_event = or_(

        own_removal,

        and_(
            current_membership,
            ~newer_membership_boundary
        )
    )

    statement = (
        select(
            SyncState.last_sequence_id,
            SyncState.min_valid_sequence_id,
            SyncChange,
            SyncState.generation_id
        )
        .select_from(SyncState)
        .outerjoin(
            SyncChange,
            and_(
                SyncChange.user_id == user_id,

                SyncChange.sequence_id
                > sequence_id,

                SyncChange.sequence_id
                <= SyncState.last_sequence_id,

                authorized_event
            )
        )
        .where(SyncState.id == 1)
        .order_by(
            SyncChange.sequence_id.asc()
        )
        .limit(limit + 1)
    )

    result = await db.execute(statement)

    rows = result.all()

    if not rows:

        raise HTTPException(
            status_code=500,
            detail="Synchronization state unavailable"
        )

    if rows[0][3] != generation_id:

        raise HTTPException(
            status_code=400,
            detail="Invalid synchronization cursor"
        )

    last_sequence_id = rows[0][0]

    min_valid_sequence_id = rows[0][1]

    if sequence_id > last_sequence_id:

        raise HTTPException(
            status_code=400,
            detail="Invalid synchronization cursor"
        )

    if sequence_id < min_valid_sequence_id:

        raise HTTPException(
            status_code=410,
            detail="Synchronization cursor expired"
        )

    changes = [
        row[2]
        for row in rows
        if row[2] is not None
    ]

    has_more = len(changes) > limit

    page = changes[:limit]

    if has_more:

        next_sequence_id = page[-1].sequence_id

    else:

        next_sequence_id = last_sequence_id

    next_cursor = encode_sync_cursor(
        user_id,
        next_sequence_id,
        generation_id=generation_id
    )

    return SyncChangesResponse(
        items=[
            SyncChangeResponse.model_validate(change)
            for change in page
        ],

        next_cursor=next_cursor,

        has_more=has_more
    )
