"""Real TCP interruption and automatic recovery tests.

Only the connection belonging to the isolated test server
is interrupted. The server and REST transport stay active.

A test-only backoff gate makes the offline interval
deterministic without replacing the real network transport.
"""

import asyncio

from contextlib import asynccontextmanager
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace

import pytest

from websockets.asyncio.client import ClientConnection

from Client.state import ClientState
from Client.storage import LocalStorage
from Client.sync_models import parse_checkpoint

from Client.websocket_supervisor import (
    SupervisorState
)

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

from tests.client.test_client_engine_initial_sync_integration import (
    existing_users,
    assert_message_contents
)

from tests.client.test_client_engine_auth_integration import (
    assert_logged_out
)

from tests.client.test_client_engine_realtime_integration import (
    cache_snapshot,
    message_item,
    message_status,
    wait_for_automatic_change,
    PERIODIC_INTERVAL
)


def recovery_config(config, page_size=2):

    return replace(
        config,
        page_size=page_size,
        sync_interval=PERIODIC_INTERVAL,
        reconnect_initial_delay=1.0,
        reconnect_max_delay=1.0
    )


def real_connection(device):

    engine = device.engine

    assert_test_environment(engine.config)

    assert engine._supervisor is device.supervisor

    client = device.supervisor._client

    assert client.is_connected

    connection = client._transport._connection

    assert isinstance(
        connection,
        ClientConnection
    )

    transport = connection.transport

    peer = transport.get_extra_info("peername")

    # Fail closed: never interrupt any other connection.

    assert peer == (
        "127.0.0.1",
        8001
    )

    assert not transport.is_closing()

    return connection


def assert_original_session(device):

    engine = device.engine

    assert engine.is_authenticated

    assert engine._session_key == device.session_key

    assert engine._auth.session is device.session

    assert engine.user.id == device.user_id

    assert engine._supervisor is device.supervisor

    assert engine._supervisor_task is (
        device.supervisor_task
    )

    assert engine._coordinator_task is (
        device.coordinator_task
    )

    assert not device.supervisor_task.done()

    assert not device.coordinator_task.done()

    assert not engine.status.cleanup_failed


@asynccontextmanager
async def recovery_device(config, identity):

    assert_test_environment(config)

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

        initial = await storage.get_checkpoint(
            account_id
        )

        assert initial.cursor is None
        assert initial.revision == 0

        connected_at = monotonic()

        await engine.connect(
            synchronize=True
        )

        await wait_engine_state(
            engine,
            ClientState.ONLINE
        )

        supervisor = engine._supervisor

        assert supervisor is not None

        assert supervisor.connection_generation == 1

        assert supervisor.retry_attempts == 0

        assert supervisor.status.recovered

        assert engine.is_online

        device = SimpleNamespace(
            engine=engine,
            storage=storage,
            account_id=account_id,
            supervisor=supervisor,
            supervisor_task=engine._supervisor_task,
            coordinator_task=engine._coordinator_task,
            session=engine._auth.session,
            session_key=engine._session_key,
            user_id=identity["id"],
            generation=supervisor.connection_generation,
            connected_at=connected_at,
            connection_id=supervisor._client.connection_id
        )

        assert device.connection_id is not None

        assert_original_session(device)

        checkpoint = await storage.get_checkpoint(
            account_id
        )

        assert checkpoint.cursor is not None

        assert checkpoint.revision >= 2

        yield device

        assert_original_session(device)

        assert engine.is_online

        assert supervisor.status.recovered

        assert supervisor.retry_attempts == 0

        assert await engine.logout() is True

        await assert_logged_out(engine)

        final_checkpoint = await storage.get_checkpoint(
            account_id
        )

        final_cache = await cache_snapshot(
            storage,
            account_id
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


@asynccontextmanager
async def interrupted_connection(device):

    engine = device.engine

    supervisor = device.supervisor

    assert engine.is_online

    assert_original_session(device)

    assert supervisor.retry_attempts == 0

    previous = await device.storage.get_checkpoint(
        device.account_id
    )

    previous_cache = await cache_snapshot(
        device.storage,
        device.account_id
    )

    connection = real_connection(device)

    previous_generation = device.generation

    previous_connection_id = device.connection_id

    entered = asyncio.Event()

    release = asyncio.Event()

    requested_delays = []

    original_sleep = supervisor._sleep

    async def controlled_backoff(delay):

        requested_delays.append(delay)

        entered.set()

        await release.wait()

        # Preserve the actual backoff delay.

        await original_sleep(delay)

    supervisor._sleep = controlled_backoff

    try:

        # Abort the actual TCP transport.
        # No synthetic close error is injected.

        connection.transport.abort()

        await asyncio.wait_for(
            entered.wait(),
            timeout=30.0
        )

        await wait_engine_state(
            engine,
            ClientState.RECONNECTING
        )

        assert supervisor.state == (
            SupervisorState.BACKOFF
        )

        assert len(requested_delays) == 1

        assert 0 < requested_delays[0] <= 1.0

        assert supervisor.retry_attempts == 1

        assert not supervisor.status.recovered

        assert not engine.is_connected

        assert not engine.is_online

        assert_original_session(device)

        assert connection.transport.is_closing()

        assert supervisor.connection_generation == (
            previous_generation
        )

        assert supervisor._client._transport._connection is None

        assert await device.storage.get_checkpoint(
            device.account_id
        ) == previous

        assert await cache_snapshot(
            device.storage,
            device.account_id
        ) == previous_cache

        yield previous

        # No new connection is allowed while the offline
        # messages and other changes are being created.

        assert supervisor.state == (
            SupervisorState.BACKOFF
        )

        assert not engine.is_online

        assert not engine.is_connected

        assert_original_session(device)

        assert supervisor.connection_generation == (
            previous_generation
        )

        assert await device.storage.get_checkpoint(
            device.account_id
        ) == previous

        assert await cache_snapshot(
            device.storage,
            device.account_id
        ) == previous_cache

        device.connected_at = monotonic()

    finally:

        supervisor._sleep = original_sleep

        release.set()

    await wait_engine_state(
        engine,
        ClientState.ONLINE
    )

    assert engine.is_online

    assert_original_session(device)

    assert supervisor.status.recovered

    assert supervisor.connection_generation == (
        previous_generation + 1
    )

    assert supervisor.retry_attempts == 0

    assert supervisor._client.connection_id is not None

    assert supervisor._client.connection_id != (
        previous_connection_id
    )

    device.generation = (
        supervisor.connection_generation
    )

    device.connection_id = (
        supervisor._client.connection_id
    )

    assert real_connection(device) is not connection

    recovered = await device.storage.get_checkpoint(
        device.account_id
    )

    assert recovered.revision > previous.revision

    assert recovered.cursor is not None

    assert recovered.cursor != previous.cursor

    assert parse_checkpoint({
        "cursor": recovered.cursor
    }) == recovered.cursor


@pytest.mark.parametrize(
    "page_size",
    [1, 2]
)
def test_engine_real_reconnect_message_pagination(
    config,
    page_size
):

    config = recovery_config(
        config,
        page_size=page_size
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
                "Message before interruption"
            )

            expected = {
                original["id"]: (
                    "Message before interruption"
                )
            }

            async with recovery_device(
                config,
                bob["identity"]
            ) as device:

                before = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                assert_message_contents(
                    before,
                    chat["id"],
                    expected
                )

                async with interrupted_connection(
                    device
                ) as previous:

                    for index in range(5):

                        content = f"Offline message {index}"

                        message = await send_message(
                            rest,
                            alice,
                            chat,
                            content
                        )

                        expected[message["id"]] = content

                recovered = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                assert set(recovered) == {
                    chat["id"]
                }

                assert_message_contents(
                    recovered,
                    chat["id"],
                    expected
                )

                assert len(
                    recovered[chat["id"]]["messages"]
                ) == 6

                checkpoint = (
                    await device.storage.get_checkpoint(
                        device.account_id
                    )
                )

                assert checkpoint.revision > (
                    previous.revision
                )

                assert device.generation == 2

    asyncio.run(scenario())


def test_engine_real_reconnect_mixed_changes(config):

    config = recovery_config(config)

    async def scenario():

        async with existing_users(
            config,
            3
        ) as h:

            rest, users = h

            alice, bob, charlie = users

            chat = await create_chat(
                rest,
                alice,
                [bob]
            )

            deleted = await send_message(
                rest,
                alice,
                chat,
                "Delete while receiver is offline"
            )

            retained = await send_message(
                rest,
                alice,
                chat,
                "Retained offline content"
            )

            outgoing = await send_message(
                rest,
                bob,
                chat,
                "Read while sender is offline"
            )

            async with recovery_device(
                config,
                bob["identity"]
            ) as device:

                before = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                assert_message_contents(
                    before,
                    chat["id"],
                    {
                        deleted["id"]: (
                            "Delete while receiver is offline"
                        ),
                        retained["id"]: (
                            "Retained offline content"
                        ),
                        outgoing["id"]: (
                            "Read while sender is offline"
                        )
                    }
                )

                async with interrupted_connection(
                    device
                ):

                    await delete_resource(
                        rest.config,
                        f"/messages/{deleted['id']}",
                        alice["token"]
                    )

                    await rest.post(
                        f"/messages/{outgoing['id']}/read",
                        payload={},
                        access_token=alice["token"]
                    )

                    group = await create_chat(
                        rest,
                        charlie,
                        [alice, bob],
                        group=True
                    )

                    first = await send_message(
                        rest,
                        charlie,
                        group,
                        "New group while offline"
                    )

                recovered = await cache_snapshot(
                    device.storage,
                    device.account_id
                )

                assert set(recovered) == {
                    chat["id"],
                    group["id"]
                }

                assert_message_contents(
                    recovered,
                    chat["id"],
                    {
                        deleted["id"]: None,
                        retained["id"]: (
                            "Retained offline content"
                        ),
                        outgoing["id"]: (
                            "Read while sender is offline"
                        )
                    }
                )

                removed = message_item(
                    recovered,
                    chat["id"],
                    deleted["id"]
                )

                assert removed["message"]["deleted_at"] is not None

                item = message_item(
                    recovered,
                    chat["id"],
                    outgoing["id"]
                )

                status = message_status(
                    item,
                    alice["id"]
                )

                assert status is not None

                assert status["status"] == "read"

                assert status["delivered_at"] is not None

                assert status["read_at"] is not None

                assert_message_contents(
                    recovered,
                    group["id"],
                    {
                        first["id"]: (
                            "New group while offline"
                        )
                    }
                )

                assert device.generation == 2

    asyncio.run(scenario())


def test_engine_real_multiple_reconnections(config):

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

            expected = {}

            async with recovery_device(
                config,
                bob["identity"]
            ) as device:

                for cycle in range(3):

                    async with interrupted_connection(
                        device
                    ):

                        for index in range(2):

                            content = (
                                f"Recovery {cycle} "
                                f"message {index}"
                            )

                            message = await send_message(
                                rest,
                                alice,
                                chat,
                                content
                            )

                            expected[
                                message["id"]
                            ] = content

                    recovered = await cache_snapshot(
                        device.storage,
                        device.account_id
                    )

                    assert_message_contents(
                        recovered,
                        chat["id"],
                        expected
                    )

                    assert device.generation == (
                        cycle + 2
                    )

                    assert device.supervisor.retry_attempts == 0

                    assert_original_session(device)

                assert device.generation == 4

                assert len(expected) == 6

                # Verify ordinary real-time reception still
                # works after multiple TCP interruptions.

                previous = (
                    await device.storage.get_checkpoint(
                        device.account_id
                    )
                )

                requested_at = monotonic()

                final = await send_message(
                    rest,
                    alice,
                    chat,
                    "Live message after three recoveries"
                )

                expected[final["id"]] = (
                    "Live message after three recoveries"
                )

                recovered, checkpoint = (
                    await wait_for_automatic_change(
                        device,
                        previous=previous,
                        requested_at=requested_at,
                        predicate=lambda cache: (
                            message_item(
                                cache,
                                chat["id"],
                                final["id"]
                            ) is not None
                        )
                    )
                )

                assert_message_contents(
                    recovered,
                    chat["id"],
                    expected
                )

                assert len(
                    recovered[chat["id"]]["messages"]
                ) == 7

                assert checkpoint.revision > (
                    previous.revision
                )

                assert device.generation == 4

                assert_original_session(device)

    asyncio.run(scenario())
