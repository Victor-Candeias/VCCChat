"""Real-server account and conversation isolation tests."""

import asyncio

from dataclasses import replace
from time import monotonic
from types import SimpleNamespace

import pytest

from Client.state import ClientState
from Client.storage import LocalStorage

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    create_chat,
    send_message,
    delete_resource,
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

from tests.client.test_client_engine_initial_sync_integration import (
    existing_users,
    assert_message_contents
)

from tests.client.test_client_engine_realtime_integration import (
    realtime_config,
    cache_snapshot,
    message_item,
    wait_for_automatic_change,
    assert_same_connection
)


async def activate_account(
    engine,
    identity,
    *,
    expected_checkpoint=None
):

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

    if expected_checkpoint is None:

        assert before.cursor is None
        assert before.revision == 0

        assert await cache_snapshot(
            storage,
            account_id
        ) == {}

    else:

        assert before == expected_checkpoint

    connected_at = monotonic()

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
    assert engine.user.id == identity["id"]

    checkpoint = await storage.get_checkpoint(
        account_id
    )

    assert checkpoint.account_id == account_id
    assert checkpoint.cursor is not None
    assert checkpoint.revision > before.revision

    supervisor = engine._supervisor

    assert supervisor is not None
    assert supervisor.status.recovered
    assert supervisor.connection_generation == 1

    device = SimpleNamespace(
        engine=engine,
        storage=storage,
        account_id=account_id,
        supervisor=supervisor,
        generation=supervisor.connection_generation,
        connected_at=connected_at,
        checkpoint=checkpoint
    )

    assert_same_connection(device)

    return device


async def observe_message(
    device,
    *,
    previous,
    requested_at,
    conversation_id,
    message_id
):

    return await wait_for_automatic_change(
        device,
        previous=previous,
        requested_at=requested_at,
        predicate=lambda cache: (
            message_item(
                cache,
                conversation_id,
                message_id
            ) is not None
        )
    )


async def assert_private_cache(
    device,
    conversation,
    expected,
    forbidden_conversation
):

    cache = await cache_snapshot(
        device.storage,
        device.account_id
    )

    assert set(cache) == {
        conversation["id"]
    }

    assert_message_contents(
        cache,
        conversation["id"],
        expected
    )

    assert await device.storage.list_messages(
        device.account_id,
        forbidden_conversation["id"]
    ) == []

    return cache


@pytest.mark.parametrize(
    "shared_database",
    [False, True],
    ids=["independent-db", "shared-db"]
)
def test_engine_real_concurrent_account_isolation(
    config,
    shared_database
):

    config = realtime_config(config)

    second_config = (
        config
        if shared_database
        else replace(
            config,
            database_path=(
                config.database_path.parent
                / "second-account.db"
            )
        )
    )

    async def scenario():

        assert_test_environment(config)
        assert_test_environment(second_config)

        assert (
            config.database_path.resolve()
            == second_config.database_path.resolve()
        ) is shared_database

        async with existing_users(
            config,
            3
        ) as h:

            rest, users = h

            alice, bob, charlie = users

            bob_chat = await create_chat(
                rest,
                alice,
                [bob]
            )

            charlie_chat = await create_chat(
                rest,
                alice,
                [charlie]
            )

            bob_initial = await send_message(
                rest,
                alice,
                bob_chat,
                "Private content for Bob"
            )

            charlie_initial = await send_message(
                rest,
                alice,
                charlie_chat,
                "Private content for Charlie"
            )

            bob_expected = {
                bob_initial["id"]: "Private content for Bob"
            }

            charlie_expected = {
                charlie_initial["id"]:
                    "Private content for Charlie"
            }

            async with running_engine(config) as first:

                async with running_engine(
                    second_config
                ) as second:

                    # Login and initialize sequentially.
                    # Both engines then remain active concurrently.

                    bob_device = await activate_account(
                        first,
                        bob["identity"]
                    )

                    charlie_device = await activate_account(
                        second,
                        charlie["identity"]
                    )

                    assert first.user.id != second.user.id

                    assert first._session_key != (
                        second._session_key
                    )

                    assert first._supervisor is not (
                        second._supervisor
                    )

                    assert first._coordinator_task is not (
                        second._coordinator_task
                    )

                    if shared_database:

                        assert bob_device.account_id != (
                            charlie_device.account_id
                        )

                    else:

                        assert await bob_device.storage.get_account_id(
                            charlie["id"]
                        ) is None

                        assert await charlie_device.storage.get_account_id(
                            bob["id"]
                        ) is None

                    await assert_private_cache(
                        bob_device,
                        bob_chat,
                        bob_expected,
                        charlie_chat
                    )

                    await assert_private_cache(
                        charlie_device,
                        charlie_chat,
                        charlie_expected,
                        bob_chat
                    )

                    bob_previous = (
                        await bob_device.storage.get_checkpoint(
                            bob_device.account_id
                        )
                    )

                    charlie_previous = (
                        await charlie_device.storage.get_checkpoint(
                            charlie_device.account_id
                        )
                    )

                    requested_at = monotonic()

                    bob_new = await send_message(
                        rest,
                        alice,
                        bob_chat,
                        "Live message exclusively for Bob"
                    )

                    charlie_new = await send_message(
                        rest,
                        alice,
                        charlie_chat,
                        "Live message exclusively for Charlie"
                    )

                    bob_expected[bob_new["id"]] = (
                        "Live message exclusively for Bob"
                    )

                    charlie_expected[charlie_new["id"]] = (
                        "Live message exclusively for Charlie"
                    )

                    await asyncio.gather(
                        observe_message(
                            bob_device,
                            previous=bob_previous,
                            requested_at=requested_at,
                            conversation_id=bob_chat["id"],
                            message_id=bob_new["id"]
                        ),
                        observe_message(
                            charlie_device,
                            previous=charlie_previous,
                            requested_at=requested_at,
                            conversation_id=charlie_chat["id"],
                            message_id=charlie_new["id"]
                        )
                    )

                    await assert_private_cache(
                        bob_device,
                        bob_chat,
                        bob_expected,
                        charlie_chat
                    )

                    await assert_private_cache(
                        charlie_device,
                        charlie_chat,
                        charlie_expected,
                        bob_chat
                    )

                    assert_same_connection(bob_device)
                    assert_same_connection(charlie_device)

                    assert await first.logout() is True

                    await assert_logged_out(first)

                    bob_checkpoint = (
                        await bob_device.storage.get_checkpoint(
                            bob_device.account_id
                        )
                    )

                    assert_same_connection(charlie_device)

                    previous = (
                        await charlie_device.storage.get_checkpoint(
                            charlie_device.account_id
                        )
                    )

                    requested_at = monotonic()

                    final = await send_message(
                        rest,
                        alice,
                        charlie_chat,
                        "Charlie remains online after Bob logout"
                    )

                    charlie_expected[final["id"]] = (
                        "Charlie remains online after Bob logout"
                    )

                    await observe_message(
                        charlie_device,
                        previous=previous,
                        requested_at=requested_at,
                        conversation_id=charlie_chat["id"],
                        message_id=final["id"]
                    )

                    assert await bob_device.storage.get_checkpoint(
                        bob_device.account_id
                    ) == bob_checkpoint

                    bob_cache = await assert_private_cache(
                        bob_device,
                        bob_chat,
                        bob_expected,
                        charlie_chat
                    )

                    charlie_cache = await assert_private_cache(
                        charlie_device,
                        charlie_chat,
                        charlie_expected,
                        bob_chat
                    )

                    assert await second.logout() is True

                    await assert_logged_out(second)

                    charlie_checkpoint = (
                        await charlie_device.storage.get_checkpoint(
                            charlie_device.account_id
                        )
                    )

            reopened_bob = LocalStorage(config)

            reopened_charlie = LocalStorage(second_config)

            assert await reopened_bob.get_account_id(
                bob["id"]
            ) == bob_device.account_id

            assert await reopened_charlie.get_account_id(
                charlie["id"]
            ) == charlie_device.account_id

            assert await cache_snapshot(
                reopened_bob,
                bob_device.account_id
            ) == bob_cache

            assert await cache_snapshot(
                reopened_charlie,
                charlie_device.account_id
            ) == charlie_cache

            assert await reopened_bob.get_checkpoint(
                bob_device.account_id
            ) == bob_checkpoint

            assert await reopened_charlie.get_checkpoint(
                charlie_device.account_id
            ) == charlie_checkpoint

        assert_database_integrity(config)

        if not shared_database:

            assert_database_integrity(second_config)

    asyncio.run(scenario())


def test_engine_real_account_switch_isolation(config):

    config = realtime_config(config)

    async def scenario():

        async with existing_users(
            config,
            3
        ) as h:

            rest, users = h

            alice, bob, charlie = users

            bob_chat = await create_chat(
                rest,
                alice,
                [bob]
            )

            charlie_chat = await create_chat(
                rest,
                alice,
                [charlie]
            )

            bob_message = await send_message(
                rest,
                alice,
                bob_chat,
                "Bob account content"
            )

            charlie_message = await send_message(
                rest,
                alice,
                charlie_chat,
                "Charlie account content"
            )

            bob_expected = {
                bob_message["id"]: "Bob account content"
            }

            charlie_expected = {
                charlie_message["id"]: "Charlie account content"
            }

            async with running_engine(config) as engine:

                bob_device = await activate_account(
                    engine,
                    bob["identity"]
                )

                bob_cache = await assert_private_cache(
                    bob_device,
                    bob_chat,
                    bob_expected,
                    charlie_chat
                )

                bob_session_key = engine._session_key

                bob_tasks = (
                    engine._expiry_task,
                    engine._supervisor_task,
                    engine._supervisor_observer,
                    engine._coordinator_task
                )

                assert await engine.logout() is True

                await assert_logged_out(engine)

                assert all(
                    task.done()
                    for task in bob_tasks
                )

                bob_checkpoint = (
                    await bob_device.storage.get_checkpoint(
                        bob_device.account_id
                    )
                )

                charlie_device = await activate_account(
                    engine,
                    charlie["identity"]
                )

                assert charlie_device.account_id != (
                    bob_device.account_id
                )

                assert engine._session_key != bob_session_key

                assert engine._supervisor is not (
                    bob_device.supervisor
                )

                charlie_cache = await assert_private_cache(
                    charlie_device,
                    charlie_chat,
                    charlie_expected,
                    bob_chat
                )

                assert await cache_snapshot(
                    bob_device.storage,
                    bob_device.account_id
                ) == bob_cache

                assert await bob_device.storage.get_checkpoint(
                    bob_device.account_id
                ) == bob_checkpoint

                # Bob receives a message while Charlie owns
                # the active application session.

                pending = await send_message(
                    rest,
                    alice,
                    bob_chat,
                    "Bob message during Charlie session"
                )

                bob_expected[pending["id"]] = (
                    "Bob message during Charlie session"
                )

                assert await cache_snapshot(
                    bob_device.storage,
                    bob_device.account_id
                ) == bob_cache

                assert await engine.logout() is True

                await assert_logged_out(engine)

                charlie_checkpoint = (
                    await charlie_device.storage.get_checkpoint(
                        charlie_device.account_id
                    )
                )

                # Restore Bob using the original account
                # and the original persisted checkpoint.

                restored = await activate_account(
                    engine,
                    bob["identity"],
                    expected_checkpoint=bob_checkpoint
                )

                assert restored.account_id == (
                    bob_device.account_id
                )

                await assert_private_cache(
                    restored,
                    bob_chat,
                    bob_expected,
                    charlie_chat
                )

                assert await cache_snapshot(
                    charlie_device.storage,
                    charlie_device.account_id
                ) == charlie_cache

                assert await charlie_device.storage.get_checkpoint(
                    charlie_device.account_id
                ) == charlie_checkpoint

                assert restored.checkpoint.revision > (
                    bob_checkpoint.revision
                )

                assert await engine.logout() is True

                await assert_logged_out(engine)

                final_bob_cache = await cache_snapshot(
                    restored.storage,
                    restored.account_id
                )

            reopened = LocalStorage(config)

            assert await cache_snapshot(
                reopened,
                bob_device.account_id
            ) == final_bob_cache

            assert await cache_snapshot(
                reopened,
                charlie_device.account_id
            ) == charlie_cache

        assert_database_integrity(config)

    asyncio.run(scenario())


def test_engine_real_removed_membership_isolation(config):

    config = realtime_config(config)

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

            private = await create_chat(
                rest,
                alice,
                [bob]
            )

            group_message = await send_message(
                rest,
                alice,
                group,
                "Group content before membership removal"
            )

            private_message = await send_message(
                rest,
                alice,
                private,
                "Private content to retain"
            )

            expected_private = {
                private_message["id"]:
                    "Private content to retain"
            }

            async with running_engine(config) as engine:

                device = await activate_account(
                    engine,
                    bob["identity"]
                )

                before = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                assert set(before) == {
                    private["id"],
                    group["id"]
                }

                assert_message_contents(
                    before,
                    group["id"],
                    {
                        group_message["id"]:
                            "Group content before membership removal"
                    }
                )

                previous = await device.storage.get_checkpoint(
                    device.account_id
                )

                requested_at = monotonic()

                await delete_resource(
                    rest.config,
                    f"/conversations/{group['id']}"
                    f"/members/{bob['id']}",
                    alice["token"]
                )

                # A subsequent authorized private message
                # guarantees a synchronization notification.
                #
                # This test does not require the removal
                # endpoint itself to publish a WS event.

                marker = await send_message(
                    rest,
                    alice,
                    private,
                    "Membership removal synchronization marker"
                )

                expected_private[marker["id"]] = (
                    "Membership removal synchronization marker"
                )

                cache, checkpoint = (
                    await wait_for_automatic_change(
                        device,
                        previous=previous,
                        requested_at=requested_at,
                        predicate=lambda cache: (
                            group["id"] not in cache
                            and message_item(
                                cache,
                                private["id"],
                                marker["id"]
                            ) is not None
                        )
                    )
                )

                assert set(cache) == {
                    private["id"]
                }

                assert await device.storage.list_messages(
                    device.account_id,
                    group["id"]
                ) == []

                assert_message_contents(
                    cache,
                    private["id"],
                    expected_private
                )

                # New messages in the removed group must
                # not reintroduce unauthorized content.

                await send_message(
                    rest,
                    alice,
                    group,
                    "Group content after membership removal"
                )

                previous = checkpoint

                requested_at = monotonic()

                final = await send_message(
                    rest,
                    alice,
                    private,
                    "Private synchronization after group update"
                )

                expected_private[final["id"]] = (
                    "Private synchronization after group update"
                )

                await observe_message(
                    device,
                    previous=previous,
                    requested_at=requested_at,
                    conversation_id=private["id"],
                    message_id=final["id"]
                )

                final_cache = await assert_private_cache(
                    device,
                    private,
                    expected_private,
                    group
                )

                assert_same_connection(device)

                assert await engine.logout() is True

                await assert_logged_out(engine)

                final_checkpoint = (
                    await device.storage.get_checkpoint(
                        device.account_id
                    )
                )

            reopened = LocalStorage(config)

            assert await cache_snapshot(
                reopened,
                device.account_id
            ) == final_cache

            assert await reopened.list_messages(
                device.account_id,
                group["id"]
            ) == []

            assert await reopened.get_checkpoint(
                device.account_id
            ) == final_checkpoint

        assert_database_integrity(config)

    asyncio.run(scenario())
