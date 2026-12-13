import asyncio
import sqlite3

from contextlib import closing
from types import SimpleNamespace

import pytest

from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker
)

from Server.api import conversations as conversation_api

from tests.test_sync_atomicity import (
    connect_database,
    assert_integrity
)

from tests.test_sync_concurrency import (
    group_context
)

from tests.test_sync_mixed_concurrency import (
    promote_test_admin,
    membership_ids
)

from tests.test_sync_restart import (
    restartable_server
)


@pytest.mark.parametrize(
    "action",
    [
        "add_member",
        "remove_member"
    ]
)
def test_group_authorization_has_write_lock(
    restartable_server,
    monkeypatch,
    action
):

    start, database, _ = restartable_server

    # Prepare the database through the real REST API.

    with start() as instance:

        _, _, accounts, conversation = (
            group_context(
                instance,
                include_charlie=(
                    action == "remove_member"
                )
            )
        )

        admin = accounts["bob"]

        target = accounts["charlie"]

        promote_test_admin(
            database,
            conversation,
            admin
        )

    # The isolated server is now stopped.
    # No retention worker can interfere with the test.

    original_members = membership_ids(
        database,
        conversation
    )

    original_authorization = (
        conversation_api.require_group_admin
    )

    authorization_calls = []

    async def verify_authorization_lock(
        db,
        conversation_id,
        user_id
    ):

        # A second SQLite connection must not be
        # able to acquire another write transaction.

        with closing(
            connect_database(database)
        ) as connection:

            connection.execute(
                "PRAGMA busy_timeout=0"
            )

            try:

                with pytest.raises(
                    sqlite3.OperationalError,
                    match="database is locked"
                ):

                    connection.execute(
                        "BEGIN IMMEDIATE"
                    )

            finally:

                connection.rollback()

        authorization_calls.append(
            user_id
        )

        return await original_authorization(
            db,
            conversation_id,
            user_id
        )

    monkeypatch.setattr(
        conversation_api,
        "require_group_admin",
        verify_authorization_lock
    )

    async def run():

        engine = create_async_engine(
            f"sqlite+aiosqlite:///{database}"
        )

        sessions = async_sessionmaker(
            engine,
            expire_on_commit=False
        )

        try:

            async with sessions() as db:

                current_user = SimpleNamespace(
                    id=admin["user_id"]
                )

                if action == "add_member":

                    data = (
                        conversation_api
                        .ConversationMemberCreate(
                            user_id=target["user_id"]
                        )
                    )

                    result = await (
                        conversation_api.add_member(
                            conversation_id=conversation["id"],
                            data=data,
                            current_user=current_user,
                            db=db
                        )
                    )

                    assert result.user_id == (
                        target["user_id"]
                    )

                else:

                    result = await (
                        conversation_api.remove_member(
                            conversation_id=conversation["id"],
                            user_id=target["user_id"],
                            current_user=current_user,
                            db=db
                        )
                    )

                    assert result["status"] == (
                        "removed"
                    )

        finally:

            await engine.dispose()

    asyncio.run(run())

    assert authorization_calls == [
        admin["user_id"]
    ]

    target_id = target["user_id"]

    if action == "add_member":

        expected = (
            original_members | {target_id}
        )

    else:

        expected = (
            original_members - {target_id}
        )

    assert membership_ids(
        database,
        conversation
    ) == expected

    # Verify that the write lock has been released.

    with closing(
        connect_database(database)
    ) as connection:

        connection.execute(
            "PRAGMA busy_timeout=0"
        )

        connection.execute(
            "BEGIN IMMEDIATE"
        )

        connection.rollback()

    assert_integrity(database)
