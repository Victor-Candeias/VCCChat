import asyncio

import pytest

from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker
)

from Server.models.sync_change import SyncChange
from Server.models.sync_state import SyncState

from Server.services.sync_changes import (
    record_sync_changes
)

from tests.test_sync_migration import (
    migrated_database
)


def run_database_test(database_path, operation):

    async def execute():

        engine = create_async_engine(
            f"sqlite+aiosqlite:///{database_path}"
        )

        session_factory = async_sessionmaker(
            engine,
            expire_on_commit=False
        )

        try:

            await operation(session_factory)

        finally:

            await engine.dispose()

    asyncio.run(execute())


def test_record_sync_change(migrated_database):

    async def operation(factory):

        async with factory() as db:

            changes = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=["user-1"]
            )

            assert len(changes) == 1

            assert changes[0].sequence_id > 0

            assert changes[0].user_id == "user-1"

            assert changes[0].event_type == (
                "conversation.created"
            )

            await db.commit()

        async with factory() as db:

            result = await db.execute(
                select(SyncChange)
            )

            change = result.scalar_one()

            assert change.user_id == "user-1"

    run_database_test(
        migrated_database,
        operation
    )


def test_record_multiple_recipients(migrated_database):

    async def operation(factory):

        async with factory() as db:

            changes = await record_sync_changes(
                db=db,
                event_type="message.created",
                conversation_id="conversation-1",
                message_id="message-1",
                recipient_ids=[
                    "user-1",
                    "user-2",
                    "user-3"
                ]
            )

            assert len(changes) == 3

            assert {
                change.user_id
                for change in changes
            } == {
                "user-1",
                "user-2",
                "user-3"
            }

            await db.commit()

    run_database_test(
        migrated_database,
        operation
    )


def test_duplicate_recipients_removed(migrated_database):

    async def operation(factory):

        async with factory() as db:

            changes = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=[
                    "user-1",
                    "user-1",
                    "user-2",
                    "user-2"
                ]
            )

            assert len(changes) == 2

            await db.commit()

    run_database_test(
        migrated_database,
        operation
    )


def test_empty_recipients(migrated_database):

    async def operation(factory):

        async with factory() as db:

            changes = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=[]
            )

            assert changes == []

            state = await db.get(SyncState, 1)

            assert state.last_sequence_id == 0

    run_database_test(
        migrated_database,
        operation
    )


def test_sync_state_updated(migrated_database):

    async def operation(factory):

        async with factory() as db:

            changes = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=[
                    "user-1",
                    "user-2"
                ]
            )

            expected = max(
                change.sequence_id
                for change in changes
            )

            await db.commit()

        async with factory() as db:

            state = await db.get(SyncState, 1)

            assert state.last_sequence_id == expected

    run_database_test(
        migrated_database,
        operation
    )


def test_sync_changes_rollback(migrated_database):

    async def operation(factory):

        async with factory() as db:

            await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=[
                    "user-1",
                    "user-2"
                ]
            )

            await db.rollback()

        async with factory() as db:

            count = await db.scalar(
                select(func.count())
                .select_from(SyncChange)
            )

            state = await db.get(SyncState, 1)

            assert count == 0

            assert state.last_sequence_id == 0

    run_database_test(
        migrated_database,
        operation
    )


def test_sync_changes_without_commit(migrated_database):

    async def operation(factory):

        async with factory() as db:

            await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=["user-1"]
            )

            async with factory() as other_db:

                count = await other_db.scalar(
                    select(func.count())
                    .select_from(SyncChange)
                )

                assert count == 0

            await db.rollback()

        async with factory() as db:

            state = await db.get(SyncState, 1)

            assert state.last_sequence_id == 0

    run_database_test(
        migrated_database,
        operation
    )


@pytest.mark.parametrize(
    "event_type",
    [
        "invalid.event",
        "",
        "message.updated"
    ]
)
def test_invalid_event_type(
    migrated_database,
    event_type
):

    async def operation(factory):

        async with factory() as db:

            with pytest.raises(ValueError):

                await record_sync_changes(
                    db=db,
                    event_type=event_type,
                    conversation_id="conversation-1",
                    recipient_ids=["user-1"]
                )

    run_database_test(
        migrated_database,
        operation
    )


def test_message_event_requires_message_id(
    migrated_database
):

    async def operation(factory):

        async with factory() as db:

            with pytest.raises(ValueError):

                await record_sync_changes(
                    db=db,
                    event_type="message.created",
                    conversation_id="conversation-1",
                    recipient_ids=["user-1"]
                )

    run_database_test(
        migrated_database,
        operation
    )


def test_conversation_event_rejects_message_id(
    migrated_database
):

    async def operation(factory):

        async with factory() as db:

            with pytest.raises(ValueError):

                await record_sync_changes(
                    db=db,
                    event_type="conversation.created",
                    conversation_id="conversation-1",
                    message_id="message-1",
                    recipient_ids=["user-1"]
                )

    run_database_test(
        migrated_database,
        operation
    )


def test_subject_user_id_preserved(
    migrated_database
):

    async def operation(factory):

        async with factory() as db:

            changes = await record_sync_changes(
                db=db,
                event_type="message.read",
                conversation_id="conversation-1",
                message_id="message-1",
                subject_user_id="reader-1",
                recipient_ids=["sender-1"]
            )

            assert changes[0].user_id == "sender-1"

            assert changes[0].subject_user_id == "reader-1"

            await db.commit()

    run_database_test(
        migrated_database,
        operation
    )


@pytest.mark.parametrize(
    "event_type,message_id",
    [
        ("conversation.member_added", None),
        ("conversation.member_removed", None),
        ("message.delivered", "message-1"),
        ("message.read", "message-1")
    ]
)
def test_subject_user_id_required(
    migrated_database,
    event_type,
    message_id
):

    async def operation(factory):

        async with factory() as db:

            with pytest.raises(ValueError):

                await record_sync_changes(
                    db=db,
                    event_type=event_type,
                    conversation_id="conversation-1",
                    message_id=message_id,
                    recipient_ids=["user-1"]
                )

    run_database_test(
        migrated_database,
        operation
    )


def test_sequence_remains_monotonic(
    migrated_database
):

    async def operation(factory):

        async with factory() as db:

            first = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=["user-1"]
            )

            first_id = first[0].sequence_id

            await db.commit()

        async with factory() as db:

            second = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-2",
                recipient_ids=["user-1"]
            )

            second_id = second[0].sequence_id

            await db.commit()

        async with factory() as db:

            state = await db.get(SyncState, 1)

            assert second_id > first_id

            assert state.last_sequence_id == second_id

    run_database_test(
        migrated_database,
        operation
    )


def test_missing_sync_state(migrated_database):

    async def operation(factory):

        async with factory() as db:

            await db.execute(
                delete(SyncState)
            )

            await db.commit()

        async with factory() as db:

            with pytest.raises(
                RuntimeError,
                match="not initialized"
            ):

                await record_sync_changes(
                    db=db,
                    event_type="conversation.created",
                    conversation_id="conversation-1",
                    recipient_ids=["user-1"]
                )

            await db.rollback()

        async with factory() as db:

            count = await db.scalar(
                select(func.count())
                .select_from(SyncChange)
            )

            assert count == 0

    run_database_test(
        migrated_database,
        operation
    )


def test_sync_state_survives_change_deletion(
    migrated_database
):

    async def operation(factory):

        async with factory() as db:

            changes = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-1",
                recipient_ids=["user-1"]
            )

            last_id = changes[0].sequence_id

            await db.commit()

        async with factory() as db:

            await db.execute(
                delete(SyncChange)
            )

            await db.commit()

        async with factory() as db:

            state = await db.get(SyncState, 1)

            assert state.last_sequence_id == last_id

            changes = await record_sync_changes(
                db=db,
                event_type="conversation.created",
                conversation_id="conversation-2",
                recipient_ids=["user-1"]
            )

            assert changes[0].sequence_id > last_id

            await db.commit()

    run_database_test(
        migrated_database,
        operation
    )
