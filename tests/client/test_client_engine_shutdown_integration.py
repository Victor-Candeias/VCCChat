"""Real-server logout and resource cleanup integration tests.

The application uses real REST and WebSocket connections.
A test-only backoff gate is used for interrupted connections.
Production services and networking are never modified.
"""

import asyncio

from contextlib import asynccontextmanager

import pytest

from Client.engine import ClientEngineStateError
from Client.state import ClientState
from Client.storage import LocalStorage
from Client.websocket_supervisor import SupervisorState

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    create_chat,
    send_message,
    assert_database_integrity
)

from tests.client.test_client_engine_integration import (
    running_engine,
    wait_engine_state,
    assert_test_environment
)

from tests.client.test_client_engine_initial_sync_integration import (
    existing_users,
    assert_message_contents
)

from tests.client.test_client_engine_auth_integration import (
    assert_logged_out,
    assert_revoked,
    session_tokens_for_test
)

from tests.client.test_client_engine_cleanup import (
    assert_released
)

from tests.client.test_client_engine_realtime_integration import (
    cache_snapshot,
    assert_same_connection
)

from tests.client.test_client_engine_reconnection_integration import (
    real_connection,
    recovery_config
)

from tests.client.test_client_engine_isolation_integration import (
    activate_account
)


def owned_tasks(engine):

    tasks = (
        engine._expiry_task,
        engine._supervisor_task,
        engine._supervisor_observer,
        engine._coordinator_task
    )

    assert all(
        isinstance(task, asyncio.Task)
        for task in tasks
    )

    assert all(
        not task.done()
        for task in tasks
    )

    assert len(set(tasks)) == len(tasks)

    return tasks


async def verify_closed_transport(connection):

    await asyncio.wait_for(
        connection.wait_closed(),
        timeout=15.0
    )

    assert connection.transport.is_closing()


async def close_engine(
    engine,
    action,
    *,
    tasks,
    supervisor,
    connection
):

    generation = supervisor.connection_generation

    if action == "logout":

        assert await asyncio.wait_for(
            engine.logout(),
            timeout=30.0
        ) is True

        await assert_logged_out(engine)

        assert engine.started

        assert not engine.status.cleanup_failed

        assert engine._auth.session is None

        assert await engine.logout() is False

    elif action == "stop":

        await asyncio.wait_for(
            engine.stop(),
            timeout=30.0
        )

        assert_released(engine)

        assert not engine.status.cleanup_failed

        # STOPPED remains terminal.

        with pytest.raises(ClientEngineStateError):

            await engine.start()

        await engine.stop()

    else:

        raise AssertionError(
            "Unexpected shutdown action"
        )

    await verify_closed_transport(connection)

    assert all(
        task.done()
        for task in tasks
    )

    assert not supervisor.running

    assert not supervisor.is_connected

    assert not supervisor.cleanup_required

    assert supervisor.connection_generation == generation

    assert supervisor._client._transport._connection is None

    assert not engine.is_authenticated
    assert not engine.is_connected
    assert not engine.is_online
    assert engine.user is None

    with pytest.raises(ClientEngineStateError):

        await engine.connect(
            synchronize=True
        )


@asynccontextmanager
async def blocked_reconnection(device, connection):

    assert_test_environment(device.engine.config)

    assert real_connection(device) is connection

    supervisor = device.supervisor

    original_sleep = supervisor._sleep

    entered = asyncio.Event()
    release = asyncio.Event()

    delayed = []

    async def controlled_backoff(delay):

        delayed.append(delay)

        entered.set()

        await release.wait()

        await original_sleep(delay)

    supervisor._sleep = controlled_backoff

    try:

        # Only abort the previously verified loopback
        # test connection.

        connection.transport.abort()

        await asyncio.wait_for(
            entered.wait(),
            timeout=30.0
        )

        await wait_engine_state(
            device.engine,
            ClientState.RECONNECTING
        )

        assert supervisor.state == SupervisorState.BACKOFF

        assert supervisor.retry_attempts == 1

        assert len(delayed) == 1

        assert 0 < delayed[0] <= 1.0

        assert not device.engine.is_online

        assert not device.engine.is_connected

        assert device.engine.is_authenticated

        assert supervisor.connection_generation == (
            device.generation
        )

        yield

    finally:

        supervisor._sleep = original_sleep

        release.set()


@pytest.mark.parametrize(
    "action",
    ["logout", "stop"]
)
@pytest.mark.parametrize(
    "phase",
    ["online", "backoff"]
)
def test_engine_real_shutdown(
    config,
    phase,
    action
):

    config = recovery_config(config)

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
                "Message preserved during shutdown"
            )

            async with running_engine(config) as engine:

                device = await activate_account(
                    engine,
                    bob["identity"]
                )

                assert_same_connection(device)

                tokens = session_tokens_for_test(
                    engine
                )

                tasks = owned_tasks(engine)

                supervisor = device.supervisor

                connection = real_connection(device)

                checkpoint = (
                    await device.storage.get_checkpoint(
                        device.account_id
                    )
                )

                cached = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                assert set(cached) == {
                    chat["id"]
                }

                assert_message_contents(
                    cached,
                    chat["id"],
                    {
                        original["id"]:
                            "Message preserved during shutdown"
                    }
                )

                # Verify that this session really is valid
                # before testing its remote revocation.

                profile = await rest.get(
                    "/users/me",
                    access_token=tokens.access_token
                )

                assert profile["id"] == bob["id"]

                if phase == "backoff":

                    async with blocked_reconnection(
                        device,
                        connection
                    ):

                        await send_message(
                            rest,
                            alice,
                            chat,
                            "Message during disconnected backoff"
                        )

                        assert await device.storage.get_checkpoint(
                            device.account_id
                        ) == checkpoint

                        assert await cache_snapshot(
                            device.storage,
                            device.account_id
                        ) == cached

                        await close_engine(
                            engine,
                            action,
                            tasks=tasks,
                            supervisor=supervisor,
                            connection=connection
                        )

                else:

                    assert engine.is_online

                    await close_engine(
                        engine,
                        action,
                        tasks=tasks,
                        supervisor=supervisor,
                        connection=connection
                    )

                # Verify real server-side revocation,
                # not just local credential removal.

                await assert_revoked(
                    rest,
                    tokens
                )

                assert supervisor.connection_generation == 1

                # Changes after shutdown must not be
                # written by the closed session.

                await send_message(
                    rest,
                    alice,
                    chat,
                    "Message after completed shutdown"
                )

                assert await device.storage.get_checkpoint(
                    device.account_id
                ) == checkpoint

                assert await cache_snapshot(
                    device.storage,
                    device.account_id
                ) == cached

                assert all(
                    task.done()
                    for task in tasks
                )

                assert not supervisor.running

                assert supervisor.connection_generation == 1

            reopened = LocalStorage(config)

            assert await reopened.get_account_id(
                bob["id"]
            ) == device.account_id

            assert await reopened.get_checkpoint(
                device.account_id
            ) == checkpoint

            assert await cache_snapshot(
                reopened,
                device.account_id
            ) == cached

        assert_database_integrity(config)

    asyncio.run(scenario())


def test_engine_real_new_instance_recovers_after_shutdown(
    config
):

    config = recovery_config(
        config,
        page_size=1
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

            original = await send_message(
                rest,
                alice,
                chat,
                "Message before application shutdown"
            )

            expected = {
                original["id"]:
                    "Message before application shutdown"
            }

            async with running_engine(config) as first:

                device = await activate_account(
                    first,
                    bob["identity"]
                )

                original_account_id = device.account_id

                first_tokens = session_tokens_for_test(
                    first
                )

                first_key = first._session_key

                first_tasks = owned_tasks(first)

                checkpoint = (
                    await device.storage.get_checkpoint(
                        original_account_id
                    )
                )

                previous_cache = await cache_snapshot(
                    device.storage,
                    original_account_id
                )

                assert_message_contents(
                    previous_cache,
                    chat["id"],
                    expected
                )

                await close_engine(
                    first,
                    "stop",
                    tasks=first_tasks,
                    supervisor=device.supervisor,
                    connection=real_connection(device)
                )

                await assert_revoked(
                    rest,
                    first_tokens
                )

            # The first application instance has closed.
            # The server continues to accept messages.

            for index in range(3):

                content = (
                    f"Message while application closed {index}"
                )

                message = await send_message(
                    rest,
                    alice,
                    chat,
                    content
                )

                expected[message["id"]] = content

            reopened = LocalStorage(config)

            assert await reopened.get_checkpoint(
                original_account_id
            ) == checkpoint

            assert await cache_snapshot(
                reopened,
                original_account_id
            ) == previous_cache

            async with running_engine(config) as second:

                assert second is not first

                restored = await activate_account(
                    second,
                    bob["identity"],
                    expected_checkpoint=checkpoint
                )

                assert restored.account_id == (
                    original_account_id
                )

                assert second._session_key != first_key

                assert second._supervisor is not (
                    device.supervisor
                )

                assert second.is_online

                assert restored.checkpoint.revision > (
                    checkpoint.revision
                )

                assert restored.checkpoint.cursor != (
                    checkpoint.cursor
                )

                recovered_cache = await cache_snapshot(
                    restored.storage,
                    restored.account_id
                )

                assert set(recovered_cache) == {
                    chat["id"]
                }

                assert_message_contents(
                    recovered_cache,
                    chat["id"],
                    expected
                )

                assert len(
                    recovered_cache[chat["id"]]["messages"]
                ) == 4

                second_tokens = session_tokens_for_test(
                    second
                )

                if (
                    second_tokens.access_token
                    == first_tokens.access_token
                ):

                    pytest.fail(
                        "Access token reused",
                        pytrace=False
                    )

                second_tasks = owned_tasks(second)

                await close_engine(
                    second,
                    "stop",
                    tasks=second_tasks,
                    supervisor=restored.supervisor,
                    connection=real_connection(restored)
                )

                await assert_revoked(
                    rest,
                    second_tokens
                )

                assert all(
                    task.done()
                    for task in first_tasks
                )

                assert first.state == ClientState.STOPPED

                assert not first.started

            final_storage = LocalStorage(config)

            assert await final_storage.get_checkpoint(
                original_account_id
            ) == restored.checkpoint

            assert await cache_snapshot(
                final_storage,
                original_account_id
            ) == recovered_cache

        assert_database_integrity(config)

    asyncio.run(scenario())
