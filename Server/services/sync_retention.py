from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import (
    select,
    update,
    delete
)

from sqlalchemy.ext.asyncio import AsyncSession

from Server.models.sync_change import SyncChange
from Server.models.sync_state import SyncState


DEFAULT_RETENTION_DAYS = 30

DEFAULT_CLEANUP_INTERVAL_SECONDS = 3600

MAX_CLEANUP_BATCH_SIZE = 1000


@dataclass(frozen=True)
class SyncRetentionResult:

    deleted_count: int

    previous_min_valid_sequence_id: int

    min_valid_sequence_id: int

    last_sequence_id: int


def normalize_datetime(value: datetime) -> datetime:

    if value.tzinfo is None:

        return value.replace(
            tzinfo=timezone.utc
        )

    return value.astimezone(
        timezone.utc
    )


async def cleanup_sync_changes(
    db: AsyncSession,
    cutoff: datetime,
    batch_size: int = MAX_CLEANUP_BATCH_SIZE
) -> SyncRetentionResult:

    if not 1 <= batch_size <= MAX_CLEANUP_BATCH_SIZE:

        raise ValueError("Invalid cleanup batch size")

    if cutoff.utcoffset() is None:

        raise ValueError("Cutoff must be timezone aware")

    cutoff = normalize_datetime(cutoff)

    # Acquire the SQLite write lock before reading
    # the synchronization state and event history.

    statement = (
        update(SyncState)
        .where(SyncState.id == 1)
        .values(
            min_valid_sequence_id=(
                SyncState.min_valid_sequence_id
            )
        )
        .returning(
            SyncState.last_sequence_id,
            SyncState.min_valid_sequence_id
        )
        .execution_options(
            synchronize_session=False
        )
    )

    result = await db.execute(statement)

    state = result.one_or_none()

    if state is None:

        raise RuntimeError(
            "Synchronization state unavailable"
        )

    last_sequence_id = state[0]

    previous_min = state[1]

    statement = (
        select(
            SyncChange.sequence_id,
            SyncChange.created_at
        )
        .where(
            SyncChange.sequence_id > previous_min,

            SyncChange.sequence_id <= last_sequence_id
        )
        .order_by(
            SyncChange.sequence_id.asc()
        )
        .limit(batch_size)
    )

    result = await db.execute(statement)

    expired_sequences = []

    for sequence_id, created_at in result.all():

        if normalize_datetime(created_at) >= cutoff:

            break

        expired_sequences.append(
            sequence_id
        )

    new_min = previous_min

    if expired_sequences:

        new_min = expired_sequences[-1]

        await db.execute(
            delete(SyncChange)
            .where(
                SyncChange.sequence_id > previous_min,

                SyncChange.sequence_id <= new_min
            )
            .execution_options(
                synchronize_session=False
            )
        )

        await db.execute(
            update(SyncState)
            .where(SyncState.id == 1)
            .values(
                min_valid_sequence_id=new_min
            )
            .execution_options(
                synchronize_session=False
            )
        )

    return SyncRetentionResult(
        deleted_count=len(expired_sequences),

        previous_min_valid_sequence_id=previous_min,

        min_valid_sequence_id=new_min,

        last_sequence_id=last_sequence_id
    )
