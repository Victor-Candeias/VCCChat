import asyncio

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from sqlalchemy import select

from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker
)

from Server.models.sync_change import SyncChange
from Server.models.sync_state import SyncState

from Server.services.sync_retention import (
    cleanup_sync_changes
)


NOW = datetime(
    2026,
    12,
    8,
    12,
    0,
    0,
    tzinfo=timezone.utc
)

CUTOFF = NOW - timedelta(days=30)

OLD = NOW - timedelta(days=40)

RECENT = NOW - timedelta(days=5)


def run_case(
    tmp_path,
    timestamps,
    case,
    create_state=True
):

    async def run():

        database = tmp_path / "retention.db"

        engine = create_async_engine(
            f"sqlite+aiosqlite:///{database}"
        )

        sessions = async_sessionmaker(
            engine,
            expire_on_commit=False
        )

        try:

            async with engine.begin() as connection:

                await connection.run_sync(
                    SyncState.__table__.create
                )

                await connection.run_sync(
                    SyncChange.__table__.create
                )

            async with sessions.begin() as db:

                if create_state:

                    db.add(
                        SyncState(
                            id=1,

                            last_sequence_id=len(
                                timestamps
                            ),

                            min_valid_sequence_id=0
                        )
                    )

                user_id = str(uuid4())

                conversation_id = str(uuid4())

                for sequence_id, created_at in enumerate(
                    timestamps,
                    start=1
                ):

                    db.add(
                        SyncChange(
                            sequence_id=sequence_id,

                            event_type="conversation.created",

                            conversation_id=conversation_id,

                            message_id=None,

                            user_id=user_id,

                            subject_user_id=None,

                            created_at=created_at
                        )
                    )

            await case(sessions)

        finally:

            await engine.dispose()

    asyncio.run(run())


async def snapshot(db):

    state = (
        await db.execute(
            select(
                SyncState.last_sequence_id,
                SyncState.min_valid_sequence_id
            )
            .where(SyncState.id == 1)
        )
    ).one()

    sequences = (
        await db.execute(
            select(SyncChange.sequence_id)
            .order_by(SyncChange.sequence_id)
        )
    ).scalars().all()

    return state[0], state[1], list(sequences)


def test_retention_removes_expired_prefix(tmp_path):

    async def case(sessions):

        async with sessions.begin() as db:

            result = await cleanup_sync_changes(
                db,
                CUTOFF
            )

            assert result.deleted_count == 2

            assert result.previous_min_valid_sequence_id == 0

            assert result.min_valid_sequence_id == 2

            assert result.last_sequence_id == 4

        async with sessions() as db:

            assert await snapshot(db) == (
                4,
                2,
                [3, 4]
            )

    run_case(
        tmp_path,
        [OLD, OLD, RECENT, RECENT],
        case
    )


def test_retention_batch_limit(tmp_path):

    async def case(sessions):

        async with sessions.begin() as db:

            first = await cleanup_sync_changes(
                db,
                CUTOFF,
                batch_size=2
            )

            assert first.deleted_count == 2

            assert first.min_valid_sequence_id == 2

        async with sessions.begin() as db:

            second = await cleanup_sync_changes(
                db,
                CUTOFF,
                batch_size=2
            )

            assert second.deleted_count == 1

            assert second.previous_min_valid_sequence_id == 2

            assert second.min_valid_sequence_id == 3

        async with sessions() as db:

            assert await snapshot(db) == (
                4,
                3,
                [4]
            )

    run_case(
        tmp_path,
        [OLD, OLD, OLD, RECENT],
        case
    )


def test_retention_preserves_exact_cutoff(tmp_path):

    async def case(sessions):

        async with sessions.begin() as db:

            result = await cleanup_sync_changes(
                db,
                CUTOFF
            )

            assert result.deleted_count == 1

        async with sessions() as db:

            assert await snapshot(db) == (
                3,
                1,
                [2, 3]
            )

    run_case(
        tmp_path,
        [
            CUTOFF - timedelta(microseconds=1),
            CUTOFF,
            RECENT
        ],
        case
    )


def test_retention_out_of_order_timestamps(tmp_path):

    async def case(sessions):

        async with sessions.begin() as db:

            result = await cleanup_sync_changes(
                db,
                CUTOFF
            )

            assert result.deleted_count == 1

            assert result.min_valid_sequence_id == 1

        async with sessions() as db:

            assert await snapshot(db) == (
                4,
                1,
                [2, 3, 4]
            )

    run_case(
        tmp_path,
        [OLD, RECENT, OLD, RECENT],
        case
    )


def test_retention_rollback_is_atomic(tmp_path):

    async def case(sessions):

        async with sessions() as db:

            before = await snapshot(db)

            await db.rollback()

            result = await cleanup_sync_changes(
                db,
                CUTOFF
            )

            assert result.deleted_count == 2

            assert await snapshot(db) == (
                3,
                2,
                [3]
            )

            await db.rollback()

        async with sessions() as db:

            assert await snapshot(db) == before

    run_case(
        tmp_path,
        [OLD, OLD, RECENT],
        case
    )


def test_retention_all_events_expired(tmp_path):

    async def case(sessions):

        async with sessions.begin() as db:

            result = await cleanup_sync_changes(
                db,
                CUTOFF
            )

            assert result.deleted_count == 3

            assert result.last_sequence_id == 3

            assert result.min_valid_sequence_id == 3

        async with sessions() as db:

            assert await snapshot(db) == (
                3,
                3,
                []
            )

        async with sessions.begin() as db:

            second = await cleanup_sync_changes(
                db,
                CUTOFF
            )

            assert second.deleted_count == 0

            assert second.min_valid_sequence_id == 3

            assert second.last_sequence_id == 3

    run_case(
        tmp_path,
        [OLD, OLD, OLD],
        case
    )


def test_retention_empty_database(tmp_path):

    async def case(sessions):

        async with sessions.begin() as db:

            result = await cleanup_sync_changes(
                db,
                CUTOFF
            )

            assert result.deleted_count == 0

            assert result.last_sequence_id == 0

            assert result.min_valid_sequence_id == 0

    run_case(
        tmp_path,
        [],
        case
    )


def test_retention_missing_state(tmp_path):

    async def case(sessions):

        async with sessions() as db:

            with pytest.raises(
                RuntimeError,
                match="Synchronization state unavailable"
            ):

                await cleanup_sync_changes(
                    db,
                    CUTOFF
                )

            await db.rollback()

    run_case(
        tmp_path,
        [],
        case,
        create_state=False
    )


@pytest.mark.parametrize(
    "batch_size",
    [0, 1001]
)
def test_retention_invalid_batch_size(
    tmp_path,
    batch_size
):

    async def case(sessions):

        async with sessions() as db:

            with pytest.raises(ValueError):

                await cleanup_sync_changes(
                    db,
                    CUTOFF,
                    batch_size=batch_size
                )

    run_case(
        tmp_path,
        [],
        case
    )


def test_retention_requires_timezone(tmp_path):

    async def case(sessions):

        async with sessions() as db:

            with pytest.raises(ValueError):

                await cleanup_sync_changes(
                    db,
                    CUTOFF.replace(
                        tzinfo=None
                    )
                )

    run_case(
        tmp_path,
        [],
        case
    )
