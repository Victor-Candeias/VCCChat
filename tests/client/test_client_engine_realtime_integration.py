"""Real-server WebSocket-triggered synchronization tests.

WebSocket events are notification hints. The ClientEngine
must recover changes through REST and persist them in SQLite.

The test observes local storage without invoking synchronization.
Periodic synchronization is deliberately delayed.
"""

import asyncio

from contextlib import asynccontextmanager
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace

import pytest

from Client.state import ClientState
from Client.storage import LocalStorage
from Client.sync_models import parse_checkpoint

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    create_chat,
    send_message,
    delete_resource,
    assert_database_integrity
)

from tests.client.test_client_engine_integration import (
    running_engine,
    login_identity,
    get_local_account,
    wait_engine_state
)

from tests.client.test_client_engine_initial_sync_integration import (
    existing_users
)

from tests.client.test_client_engine_auth_integration import (
    assert_logged_out
)


PERIODIC_INTERVAL = 120.0

CHANGE_TIMEOUT = 30.0

OBSERVATION_INTERVAL = 0.1


def realtime_config(config):

    return replace(
        config,
        page_size=2,
        sync_interval=PERIODIC_INTERVAL
    )


async def cache_snapshot(storage, account_id):

    conversations = await storage.list_conversations(
        account_id
    )

    result = {}

    for conversation in conversations:

        conversation_id = conversation["id"]

        messages = await storage.list_messages(
            account_id,
            conversation_id
        )

        result[conversation_id] = {
            "conversation": conversation,
            "messages": {
                item["message"]["id"]: item
                for item in messages
            }
        }

    return result


def message_item(cache, conversation_id, message_id):

    conversation = cache.get(
        conversation_id,
        {}
    )

    return conversation.get(
        "messages",
        {}
    ).get(message_id)


def message_status(item, user_id):

    if item is None:

        return None

    for status in item["statuses"]:

        if status["user_id"] == user_id:

            return status

    return None


def assert_same_connection(device):

    engine = device.engine

    assert engine.is_authenticated

    assert engine.is_connected

    assert engine.is_online

    assert engine._supervisor is device.supervisor

    assert (
        device.supervisor.connection_generation
        == device.generation
    )

    assert not engine.status.cleanup_failed


@asynccontextmanager
async def online_device(config, identity):

    assert config.sync_interval == PERIODIC_INTERVAL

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

        before = await storage.get_checkpoint(
            account_id
        )

        assert before.cursor is None
        assert before.revision == 0

        connected_at = monotonic()

        await engine.connect(
            synchronize=True
        )

        await wait_engine_state(
            engine,
            ClientState.ONLINE
        )

        checkpoint = await storage.get_checkpoint(
            account_id
        )

        assert checkpoint.cursor is not None

        assert checkpoint.revision >= 2

        supervisor = engine._supervisor

        assert supervisor is not None

        generation = supervisor.connection_generation

        assert generation == 1

        device = SimpleNamespace(
            engine=engine,
            storage=storage,
            account_id=account_id,
            supervisor=supervisor,
            generation=generation,
            connected_at=connected_at,
            checkpoint=checkpoint
        )

        assert_same_connection(device)

        yield device

        assert_same_connection(device)

        assert await engine.logout() is True

        await assert_logged_out(engine)

        final_checkpoint = await storage.get_checkpoint(
            account_id
        )

        final_cache = await cache_snapshot(
            storage,
            account_id
        )

        assert final_checkpoint.cursor is not None

        assert final_checkpoint.revision > (
            checkpoint.revision
        )

    reopened = LocalStorage(config)

    assert await reopened.get_account_id(
        identity["id"]
    ) == account_id

    assert await reopened.get_checkpoint(
        account_id
    ) == final_checkpoint

    assert await cache_snapshot(
        reopened,
        account_id
    ) == final_cache

    assert_database_integrity(config)


async def wait_for_automatic_change(
    device,
    *,
    previous,
    requested_at,
    predicate
):

    # Only observe SQLite. Do not invoke SyncEngine,
    # send synthetic events or request synchronization.

    deadline = min(
        requested_at + CHANGE_TIMEOUT,
        device.connected_at + PERIODIC_INTERVAL
    )

    async with asyncio.timeout_at(deadline):

        while True:

            assert_same_connection(device)

            before = await device.storage.get_checkpoint(
                device.account_id
            )

            cache = await cache_snapshot(
                device.storage,
                device.account_id
            )

            after = await device.storage.get_checkpoint(
                device.account_id
            )

            # Ignore a sample collected during a commit.

            stable = before == after

            advanced = (
                after.revision > previous.revision
                and after.cursor is not None
                and after.cursor != previous.cursor
            )

            if stable and advanced and predicate(cache):

                assert monotonic() < deadline

                assert_same_connection(device)

                assert parse_checkpoint({
                    "cursor": after.cursor
                }) == after.cursor

                return cache, after

            await asyncio.sleep(
                OBSERVATION_INTERVAL
            )


def test_engine_real_realtime_new_message(config):

    config = realtime_config(config)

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

            original = await send_message(
                rest,
                alice,
                chat,
                "Message before connection"
            )

            async with online_device(
                config,
                bob["identity"]
            ) as device:

                initial_cache = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                assert set(
                    initial_cache[chat["id"]]["messages"]
                ) == {original["id"]}

                previous = await device.storage.get_checkpoint(
                    device.account_id
                )

                requested_at = monotonic()

                new = await send_message(
                    rest,
                    alice,
                    chat,
                    "Message received while ONLINE"
                )

                assert message_item(
                    initial_cache,
                    chat["id"],
                    new["id"]
                ) is None

                cache, checkpoint = (
                    await wait_for_automatic_change(
                        device,
                        previous=previous,
                        requested_at=requested_at,
                        predicate=lambda cache: (
                            message_item(
                                cache,
                                chat["id"],
                                new["id"]
                            ) is not None
                        )
                    )
                )

                messages = cache[
                    chat["id"]
                ]["messages"]

                assert set(messages) == {
                    original["id"],
                    new["id"]
                }

                assert messages[
                    original["id"]
                ]["message"]["content"] == (
                    "Message before connection"
                )

                assert messages[
                    new["id"]
                ]["message"]["content"] == (
                    "Message received while ONLINE"
                )

                assert checkpoint.revision > previous.revision

    asyncio.run(scenario())


def test_engine_real_realtime_new_conversation(config):

    config = realtime_config(config)

    async def scenario():

        async with existing_users(
            config,
            2
        ) as h:

            rest, users = h

            alice, bob = users

            async with online_device(
                config,
                bob["identity"]
            ) as device:

                assert await cache_snapshot(
                    device.storage,
                    device.account_id
                ) == {}

                previous = await device.storage.get_checkpoint(
                    device.account_id
                )

                requested_at = monotonic()

                chat = await create_chat(
                    rest,
                    alice,
                    [bob]
                )

                message = await send_message(
                    rest,
                    alice,
                    chat,
                    "First message in a new conversation"
                )

                cache, checkpoint = (
                    await wait_for_automatic_change(
                        device,
                        previous=previous,
                        requested_at=requested_at,
                        predicate=lambda cache: (
                            message_item(
                                cache,
                                chat["id"],
                                message["id"]
                            ) is not None
                        )
                    )
                )

                assert set(cache) == {
                    chat["id"]
                }

                assert set(
                    cache[chat["id"]]["messages"]
                ) == {
                    message["id"]
                }

                item = message_item(
                    cache,
                    chat["id"],
                    message["id"]
                )

                assert item["message"]["content"] == (
                    "First message in a new conversation"
                )

                assert checkpoint.revision > previous.revision

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_engine_real_realtime_message_status(
    config,
    action
):

    config = realtime_config(config)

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

            message = await send_message(
                rest,
                alice,
                chat,
                "Message waiting for confirmation"
            )

            # Sender remains connected through a separate
            # ClientEngine while the receiver changes status.

            async with online_device(
                config,
                alice["identity"]
            ) as device:

                initial_cache = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                initial_item = message_item(
                    initial_cache,
                    chat["id"],
                    message["id"]
                )

                assert initial_item is not None

                initial_status = message_status(
                    initial_item,
                    bob["id"]
                )

                if initial_status is not None:

                    assert initial_status["status"] != action

                previous = await device.storage.get_checkpoint(
                    device.account_id
                )

                def expected_status(cache):

                    item = message_item(
                        cache,
                        chat["id"],
                        message["id"]
                    )

                    status = message_status(
                        item,
                        bob["id"]
                    )

                    return (
                        status is not None
                        and status["status"] == action
                    )

                requested_at = monotonic()

                await rest.post(
                    f"/messages/{message['id']}/{action}",
                    payload={},
                    access_token=bob["token"]
                )

                cache, checkpoint = (
                    await wait_for_automatic_change(
                        device,
                        previous=previous,
                        requested_at=requested_at,
                        predicate=expected_status
                    )
                )

                item = message_item(
                    cache,
                    chat["id"],
                    message["id"]
                )

                status = message_status(
                    item,
                    bob["id"]
                )

                assert status["status"] == action

                assert status["delivered_at"] is not None

                if action == "read":

                    assert status["read_at"] is not None

                else:

                    assert status["read_at"] is None

                assert item["message"]["content"] == (
                    "Message waiting for confirmation"
                )

                assert checkpoint.revision > previous.revision

    asyncio.run(scenario())


def test_engine_real_realtime_message_deletion(config):

    config = realtime_config(config)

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
                "Message to delete while ONLINE"
            )

            retained = await send_message(
                rest,
                alice,
                chat,
                "Message to retain"
            )

            async with online_device(
                config,
                bob["identity"]
            ) as device:

                initial_cache = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                initial_item = message_item(
                    initial_cache,
                    chat["id"],
                    deleted["id"]
                )

                assert initial_item is not None

                assert initial_item["message"]["content"] == (
                    "Message to delete while ONLINE"
                )

                assert initial_item["message"]["deleted_at"] is None

                previous = await device.storage.get_checkpoint(
                    device.account_id
                )

                def expected_deletion(cache):

                    item = message_item(
                        cache,
                        chat["id"],
                        deleted["id"]
                    )

                    return (
                        item is not None
                        and item["message"]["content"] is None
                        and item["message"]["deleted_at"] is not None
                    )

                requested_at = monotonic()

                await delete_resource(
                    rest.config,
                    f"/messages/{deleted['id']}",
                    alice["token"]
                )

                cache, checkpoint = (
                    await wait_for_automatic_change(
                        device,
                        previous=previous,
                        requested_at=requested_at,
                        predicate=expected_deletion
                    )
                )

                assert set(
                    cache[chat["id"]]["messages"]
                ) == {
                    deleted["id"],
                    retained["id"]
                }

                removed_item = message_item(
                    cache,
                    chat["id"],
                    deleted["id"]
                )

                assert removed_item["message"]["content"] is None

                assert removed_item["message"]["deleted_at"] is not None

                retained_item = message_item(
                    cache,
                    chat["id"],
                    retained["id"]
                )

                assert retained_item["message"]["content"] == (
                    "Message to retain"
                )

                assert retained_item["message"]["deleted_at"] is None

                assert checkpoint.revision > previous.revision

    asyncio.run(scenario())
