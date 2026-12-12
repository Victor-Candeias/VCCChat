"""Real-server initial synchronization tests.

Existing conversations are prepared using independent
authenticated sessions and a separate local database.

The ClientEngine starts with a new local database and
must recover the existing server data before ONLINE.
"""

import asyncio

from contextlib import asynccontextmanager
from dataclasses import replace

import pytest

from Client.rest import RestClient
from Client.state import ClientState
from Client.storage import LocalStorage
from Client.sync_models import parse_checkpoint

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    participants,
    create_chat,
    send_message,
    delete_resource,
    read_cache,
    assert_database_integrity
)

from tests.client.test_client_engine_integration import (
    assert_test_environment,
    running_engine,
    login_identity,
    get_local_account,
    wait_engine_state
)

from tests.client.test_client_engine_auth_integration import (
    assert_logged_out
)


@asynccontextmanager
async def existing_users(config, count):

    assert_test_environment(config)

    seed_config = replace(
        config,
        database_path=(
            config.database_path.parent
            / "seed-device.db"
        )
    )

    assert_test_environment(seed_config)

    assert seed_config.database_path.resolve() != (
        config.database_path.resolve()
    )

    assert not config.database_path.exists()
    assert not seed_config.database_path.exists()

    async with RestClient(seed_config) as rest:

        async with participants(rest, count) as users:

            assert seed_config.database_path.is_file()

            assert not config.database_path.exists()

            yield rest, users

    assert_database_integrity(seed_config)


@asynccontextmanager
async def synchronized_device(config, identity):

    assert not config.database_path.exists()

    async with running_engine(config) as engine:

        await login_identity(
            engine,
            identity
        )

        storage, account_id = await get_local_account(
            engine,
            identity
        )

        previous = await storage.get_checkpoint(
            account_id
        )

        assert previous.cursor is None
        assert previous.revision == 0

        assert await storage.list_conversations(
            account_id
        ) == []

        await engine.connect(
            synchronize=True
        )

        await wait_engine_state(
            engine,
            ClientState.ONLINE
        )

        assert engine.is_authenticated
        assert engine.is_connected
        assert engine.is_online
        assert not engine.status.cleanup_failed

        checkpoint = await storage.get_checkpoint(
            account_id
        )

        assert checkpoint.account_id == account_id
        assert checkpoint.cursor is not None

        # Full snapshot followed by incremental recovery.

        assert checkpoint.revision >= (
            previous.revision + 2
        )

        assert parse_checkpoint({
            "cursor": checkpoint.cursor
        }) == checkpoint.cursor

        cache = await read_cache(
            config,
            {"account_id": account_id}
        )

        yield cache, account_id, checkpoint

        assert engine.is_online

        assert await engine.logout() is True

        await assert_logged_out(engine)

    reopened = LocalStorage(config)

    assert await reopened.get_account_id(
        identity["id"]
    ) == account_id

    assert await reopened.get_checkpoint(
        account_id
    ) == checkpoint

    assert await read_cache(
        config,
        {"account_id": account_id}
    ) == cache

    assert_database_integrity(config)


def assert_message_contents(
    cache,
    conversation_id,
    expected
):

    messages = cache[
        conversation_id
    ]["messages"]

    assert set(messages) == set(expected)

    assert {
        message_id: item["message"]["content"]
        for message_id, item in messages.items()
    } == expected


@pytest.mark.parametrize(
    "page_size",
    [1, 2]
)
def test_engine_real_initial_sync_multiple_pages(
    config,
    page_size
):

    config = replace(
        config,
        page_size=page_size,
        sync_interval=120.0
    )

    async def scenario():

        async with existing_users(
            config,
            3
        ) as h:

            rest, users = h

            alice, bob, charlie = users

            private = await create_chat(
                rest,
                alice,
                [bob]
            )

            group = await create_chat(
                rest,
                alice,
                [bob, charlie],
                group=True
            )

            second_private = await create_chat(
                rest,
                bob,
                [charlie]
            )

            expected_private = {}
            expected_group = {}

            for index in range(5):

                content = f"Private message {index}"

                sender = (
                    alice
                    if index % 2 == 0
                    else bob
                )

                message = await send_message(
                    rest,
                    sender,
                    private,
                    content
                )

                expected_private[
                    message["id"]
                ] = content

            for index in range(3):

                content = f"Group message {index}"

                message = await send_message(
                    rest,
                    users[index],
                    group,
                    content
                )

                expected_group[
                    message["id"]
                ] = content

            # Bob installs the application on a new device.

            async with synchronized_device(
                config,
                bob["identity"]
            ) as result:

                cache, account_id, checkpoint = result

                assert set(cache) == {
                    private["id"],
                    group["id"],
                    second_private["id"]
                }

                assert_message_contents(
                    cache,
                    private["id"],
                    expected_private
                )

                assert_message_contents(
                    cache,
                    group["id"],
                    expected_group
                )

                assert_message_contents(
                    cache,
                    second_private["id"],
                    {}
                )

                assert sum(
                    len(item["messages"])
                    for item in cache.values()
                ) == 8

                assert checkpoint.cursor is not None

                assert checkpoint.account_id == account_id

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_engine_real_initial_sync_message_status(
    config,
    action
):

    config = replace(
        config,
        page_size=2,
        sync_interval=120.0
    )

    async def scenario():

        async with existing_users(
            config,
            3
        ) as h:

            rest, users = h

            alice, bob, charlie = users

            group = await create_chat(
                rest,
                alice,
                [bob, charlie],
                group=True
            )

            message = await send_message(
                rest,
                alice,
                group,
                "Existing message with status"
            )

            await rest.post(
                f"/messages/{message['id']}/{action}",
                payload={},
                access_token=bob["token"]
            )

            async with synchronized_device(
                config,
                bob["identity"]
            ) as result:

                cache, account_id, checkpoint = result

                assert set(cache) == {
                    group["id"]
                }

                item = cache[
                    group["id"]
                ]["messages"][message["id"]]

                assert item["message"]["content"] == (
                    "Existing message with status"
                )

                statuses = {
                    status["user_id"]: status
                    for status in item["statuses"]
                }

                # A receiver must only see their own
                # message status in the synchronized data.

                assert set(statuses) == {
                    bob["id"]
                }

                status = statuses[bob["id"]]

                assert status["status"] == action

                assert status["delivered_at"] is not None

                if action == "read":

                    assert status["read_at"] is not None

                else:

                    assert status["read_at"] is None

                assert checkpoint.account_id == account_id

    asyncio.run(scenario())


def test_engine_real_initial_sync_deleted_message(
    config
):

    config = replace(
        config,
        page_size=1,
        sync_interval=120.0
    )

    async def scenario():

        async with existing_users(
            config,
            2
        ) as h:

            rest, users = h

            alice, bob = users

            chat = await create_chat(
                rest,
                alice,
                [bob]
            )

            deleted = await send_message(
                rest,
                alice,
                chat,
                "Deleted before device initialization"
            )

            retained = await send_message(
                rest,
                alice,
                chat,
                "Message that must remain visible"
            )

            await delete_resource(
                rest.config,
                f"/messages/{deleted['id']}",
                alice["token"]
            )

            async with synchronized_device(
                config,
                bob["identity"]
            ) as result:

                cache, account_id, checkpoint = result

                assert set(cache) == {
                    chat["id"]
                }

                messages = cache[
                    chat["id"]
                ]["messages"]

                assert set(messages) == {
                    deleted["id"],
                    retained["id"]
                }

                removed_message = messages[
                    deleted["id"]
                ]["message"]

                retained_message = messages[
                    retained["id"]
                ]["message"]

                assert removed_message["content"] is None

                assert removed_message["deleted_at"] is not None

                assert retained_message["content"] == (
                    "Message that must remain visible"
                )

                assert retained_message["deleted_at"] is None

                assert checkpoint.account_id == account_id

    asyncio.run(scenario())
