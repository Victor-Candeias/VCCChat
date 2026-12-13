"""ClientEngine synchronization and ONLINE lifecycle integration."""

import asyncio

from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from Client.config import ClientConfig

from Client.engine import (
    ClientEngine,
    ClientEngineStateError
)

import tests.client.test_client_engine_websocket as websocket_tests

from tests.client.test_client_engine_auth import (
    SessionTransport
)
from Client.state import ClientState
from Client.storage import LocalStorage

from tests.client.test_client_engine_auth import login, LOGOUT

from tests.client.test_client_engine_websocket import (
    websocket_case,
    wait,
    wait_state
)

from tests.client.test_client_websocket_supervisor import (
    remote_close
)

from tests.client.test_sync import engine_transport

from tests.client.test_sync_coordinator_integration import (
    ControlledFeed,
    read_cache,
    snapshot,
    message_page,
    assert_integrity,
    CURSOR,
    NEXT_CURSOR,
    OTHER_CURSOR
)


CHECKPOINT = "/api/v1/sync/checkpoint"

CONVERSATIONS = "/api/v1/sync/conversations"


@asynccontextmanager
async def sync_case(
    tmp_path,
    monkeypatch,
    *,
    connect_now=True
):

    # ControlledFeed uses two-item pages. Keep the
    # fixture configuration consistent with its contract.
    #
    # Only this test environment is modified. The
    # production ClientConfig defaults remain unchanged.

    def make_sync_engine(directory):

        config = ClientConfig(
            base_url="http://127.0.0.1:8001",
            database_path=directory / "engine-auth.db",
            page_size=2,
            test_mode=True
        )

        transport = SessionTransport()

        engine = ClientEngine(
            config,
            transport=transport
        )

        return engine, transport

    monkeypatch.setattr(
        websocket_tests,
        "make_engine",
        make_sync_engine
    )

    async with websocket_case(
        tmp_path,
        monkeypatch
    ) as case:

        engine, transport, client, sleep, supervisors = case

        assert engine.config.page_size == 2

        feed = ControlledFeed()

        full_started = asyncio.Event()
        full_gate = asyncio.Event()
        full_paths = []

        async def handler(request):

            path = request.url.path

            if path == CHECKPOINT:

                full_paths.append(path)

                return httpx.Response(
                    200,
                    json={"cursor": CURSOR}
                )

            if path == CONVERSATIONS:

                full_paths.append(path)

                full_started.set()

                await full_gate.wait()

                return httpx.Response(
                    200,
                    json=message_page([])
                )

            return await feed.handler(request)

        delegate = engine_transport(handler)

        async def checked_delegate(request):

            if request.url.path == LOGOUT:

                assert feed.active == 0
                assert client.active_receivers == 0

            return await delegate(request)

        transport.delegate = checked_delegate

        await login(engine)

        session = engine._auth.session

        feed.access_token = session.tokens.access_token

        storage = LocalStorage(engine.config)

        account_id = session.account_id

        previous = await storage.get_checkpoint(
            account_id
        )

        assert previous.cursor is None

        h = SimpleNamespace(
            engine=engine,
            transport=transport,
            client=client,
            sleep=sleep,
            supervisors=supervisors,
            feed=feed,
            storage=storage,
            account_id=account_id,
            previous=previous,
            full_started=full_started,
            full_gate=full_gate,
            full_paths=full_paths
        )

        try:

            if connect_now:

                await start_sync(h)

            yield h

        finally:

            full_gate.set()


async def start_sync(h):

    await h.engine.connect(synchronize=True)

    h.feed.coordinator_task = (
        h.engine._coordinator_task
    )

    await wait(
        h.client.receivers_started.get()
    )

    await wait_state(
        h.engine,
        ClientState.SYNCHRONIZING
    )


async def complete_initial_sync(h):

    await wait(h.full_started.wait())

    assert not h.engine.is_online

    h.full_gate.set()

    await h.feed.expect(CURSOR)

    h.feed.release(0, NEXT_CURSOR)

    await wait_state(
        h.engine,
        ClientState.ONLINE
    )

    assert h.engine.is_online

    return await h.storage.get_checkpoint(
        h.account_id
    )


def test_engine_sync_initialization_and_online(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with sync_case(tmp_path, monkeypatch) as h:

            await wait(h.full_started.wait())

            assert h.engine.is_connected
            assert h.engine.is_authenticated
            assert not h.engine.is_online
            assert not h.supervisors[0].status.recovered

            for _ in range(100):

                h.client.notify()

            h.full_gate.set()

            await h.feed.expect(CURSOR)

            checkpoint = await h.storage.get_checkpoint(
                h.account_id
            )

            assert checkpoint.cursor == CURSOR

            assert checkpoint.revision == (
                h.previous.revision + 1
            )

            assert not h.engine.is_online

            h.feed.release(1, NEXT_CURSOR)

            await h.feed.expect(NEXT_CURSOR)

            assert not h.engine.is_online

            assert h.engine.state == (
                ClientState.SYNCHRONIZING
            )

            h.feed.release(0, OTHER_CURSOR)

            await wait_state(
                h.engine,
                ClientState.ONLINE
            )

            assert h.engine.is_online
            assert h.supervisors[0].status.recovered

            checkpoint = await h.storage.get_checkpoint(
                h.account_id
            )

            assert checkpoint.cursor == OTHER_CURSOR

            assert checkpoint.revision == (
                h.previous.revision + 3
            )

            assert await read_cache(
                h.storage,
                h.account_id
            ) == [snapshot(1, 10)]

            assert h.full_paths == [
                CHECKPOINT,
                CONVERSATIONS
            ]

            assert h.feed.requests == [
                CURSOR,
                NEXT_CURSOR
            ]

            assert h.feed.maximum_active == 1

            await assert_integrity(h.storage)

    asyncio.run(scenario())


def test_engine_sync_reconnect_and_recover_online(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with sync_case(tmp_path, monkeypatch) as h:

            previous = await complete_initial_sync(h)

            supervisor = h.supervisors[0]

            h.client.receiver_results.put_nowait(
                remote_close(1006)
            )

            assert await wait(
                h.sleep.delays.get()
            ) == 1.0

            await wait_state(
                h.engine,
                ClientState.RECONNECTING
            )

            assert not h.engine.is_online
            assert not h.engine.is_connected
            assert h.engine.is_authenticated

            h.sleep.release()

            await wait(
                h.client.receivers_started.get()
            )

            await h.feed.expect(NEXT_CURSOR)

            await wait_state(
                h.engine,
                ClientState.SYNCHRONIZING
            )

            assert supervisor.connection_generation == 2
            assert supervisor.retry_attempts == 1
            assert h.engine.is_connected
            assert not h.engine.is_online
            assert not supervisor.status.recovered

            h.feed.release(1, OTHER_CURSOR)

            await wait_state(
                h.engine,
                ClientState.ONLINE
            )

            assert h.engine.is_online
            assert supervisor.retry_attempts == 0
            assert supervisor.status.recovered

            checkpoint = await h.storage.get_checkpoint(
                h.account_id
            )

            assert checkpoint.cursor == OTHER_CURSOR

            assert checkpoint.revision == (
                previous.revision + 1
            )

            assert h.full_paths == [
                CHECKPOINT,
                CONVERSATIONS
            ]

            assert h.feed.maximum_active == 1
            assert h.client.maximum_receivers == 1

            await assert_integrity(h.storage)

    asyncio.run(scenario())


def test_engine_sync_relogin_reuses_checkpoint(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with sync_case(tmp_path, monkeypatch) as h:

            previous = await complete_initial_sync(h)

            key = h.engine._session_key

            await h.engine.logout()

            assert h.engine._coordinator is None
            assert h.engine._coordinator_task is None
            assert h.engine._supervisor is None
            assert not h.engine.is_online

            await login(h.engine)

            session = h.engine._auth.session

            assert session.account_id == h.account_id
            assert h.engine._session_key != key

            h.feed.access_token = session.tokens.access_token

            await start_sync(h)

            await h.feed.expect(NEXT_CURSOR)

            assert not h.engine.is_online

            assert h.full_paths == [
                CHECKPOINT,
                CONVERSATIONS
            ]

            h.feed.release(0, OTHER_CURSOR)

            await wait_state(
                h.engine,
                ClientState.ONLINE
            )

            assert h.engine.is_online

            checkpoint = await h.storage.get_checkpoint(
                h.account_id
            )

            assert checkpoint.cursor == OTHER_CURSOR

            assert checkpoint.revision == (
                previous.revision + 1
            )

            assert len(h.supervisors) == 2
            assert h.client.maximum_receivers == 1
            assert h.feed.maximum_active == 1

            await assert_integrity(h.storage)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("status_code", "expected_state"),
    [
        (401, ClientState.AUTH_REQUIRED),
        (403, ClientState.AUTH_REQUIRED),
        (503, ClientState.DISCONNECTED)
    ]
)
def test_engine_sync_rest_failure_preserves_checkpoint(
    tmp_path,
    monkeypatch,
    status_code,
    expected_state
):

    async def scenario():

        async with sync_case(tmp_path, monkeypatch) as h:

            h.full_gate.set()

            await h.feed.expect(CURSOR)

            h.feed.release(
                2,
                NEXT_CURSOR,
                has_more=True
            )

            await h.feed.expect(NEXT_CURSOR)

            committed = await h.storage.get_checkpoint(
                h.account_id
            )

            cached = await read_cache(
                h.storage,
                h.account_id
            )

            assert committed.cursor == NEXT_CURSOR
            assert cached == [snapshot(1, 10)]
            assert not h.engine.is_online

            task = h.engine._coordinator_task

            h.feed.fail(status_code)

            await wait(task)

            await wait_state(
                h.engine,
                expected_state
            )

            assert not h.engine.is_online
            assert not h.engine.is_connected
            assert not h.supervisors[0].running
            assert not h.supervisors[0].status.recovered
            assert h.client.active_receivers == 0
            assert h.feed.active == 0

            if status_code in {401, 403}:

                assert not h.engine.is_authenticated
                assert h.engine.user is None

            else:

                assert h.engine.is_authenticated

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == committed

            assert await read_cache(
                h.storage,
                h.account_id
            ) == cached

            await assert_integrity(h.storage)

    asyncio.run(scenario())


def test_engine_sync_logout_during_incremental_sync(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with sync_case(tmp_path, monkeypatch) as h:

            h.full_gate.set()

            await h.feed.expect(CURSOR)

            committed = await h.storage.get_checkpoint(
                h.account_id
            )

            task = h.engine._coordinator_task

            assert h.feed.active == 1

            assert await h.engine.logout() is True

            assert task.done()
            assert h.feed.active == 0
            assert h.client.active_receivers == 0
            assert h.engine._coordinator is None
            assert h.engine._coordinator_task is None
            assert h.engine._supervisor is None
            assert h.engine.state == ClientState.DISCONNECTED
            assert not h.engine.is_online
            assert not h.engine.is_authenticated
            assert h.transport.paths.count(LOGOUT) == 1

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == committed

            await assert_integrity(h.storage)

    asyncio.run(scenario())


def test_engine_sync_stop_during_initialization(
    tmp_path,
    monkeypatch
):

    async def scenario():

        original_tasks = set(asyncio.all_tasks())

        async with sync_case(tmp_path, monkeypatch) as h:

            await wait(h.full_started.wait())

            assert h.feed.requests == []

            task = h.engine._coordinator_task

            await h.engine.stop()

            assert task.done()
            assert h.engine.state == ClientState.STOPPED
            assert not h.engine.status.cleanup_failed
            assert not h.engine.is_online
            assert not h.engine.is_authenticated
            assert h.engine._coordinator is None
            assert h.engine._coordinator_task is None
            assert h.engine._supervisor is None
            assert h.client.active_receivers == 0
            assert h.transport.close_calls == 1

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == h.previous

            assert await read_cache(
                h.storage,
                h.account_id
            ) == []

            await assert_integrity(h.storage)

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_engine_sync_concurrent_connection(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with sync_case(
            tmp_path,
            monkeypatch,
            connect_now=False
        ) as h:

            await asyncio.gather(
                *(
                    h.engine.connect(synchronize=True)
                    for _ in range(20)
                )
            )

            h.feed.coordinator_task = (
                h.engine._coordinator_task
            )

            await wait(
                h.client.receivers_started.get()
            )

            await wait(h.full_started.wait())

            task = h.engine._coordinator_task
            coordinator = h.engine._coordinator

            assert len(h.supervisors) == 1
            assert len(h.client.connect_calls) == 1

            await h.engine.connect(synchronize=True)

            assert h.engine._coordinator_task is task
            assert h.engine._coordinator is coordinator

            with pytest.raises(ClientEngineStateError):

                await h.engine.connect(
                    synchronize=False
                )

            h.full_gate.set()

            await h.feed.expect(CURSOR)

            h.feed.release(0, NEXT_CURSOR)

            await wait_state(
                h.engine,
                ClientState.ONLINE
            )

            assert h.engine.is_online
            assert h.feed.maximum_active == 1
            assert h.client.maximum_receivers == 1

    asyncio.run(scenario())


def test_engine_sync_websocket_auth_failure_cancels_sync(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with sync_case(tmp_path, monkeypatch) as h:

            h.full_gate.set()

            await h.feed.expect(CURSOR)

            committed = await h.storage.get_checkpoint(
                h.account_id
            )

            task = h.engine._coordinator_task

            h.client.receiver_results.put_nowait(
                remote_close(4401)
            )

            await wait_state(
                h.engine,
                ClientState.AUTH_REQUIRED
            )

            await wait(
                asyncio.gather(
                    task,
                    return_exceptions=True
                )
            )

            assert not h.engine.is_online
            assert not h.engine.is_authenticated
            assert not h.engine.is_connected
            assert h.engine.user is None
            assert h.feed.active == 0

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == committed

            await assert_integrity(h.storage)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "option",
    [None, 0, 1, "true"]
)
def test_engine_sync_invalid_option(
    tmp_path,
    monkeypatch,
    option
):

    async def scenario():

        async with sync_case(
            tmp_path,
            monkeypatch,
            connect_now=False
        ) as h:

            with pytest.raises(
                ValueError,
                match="Invalid synchronization option"
            ):

                await h.engine.connect(
                    synchronize=option
                )

            assert h.supervisors == []
            assert h.engine._coordinator is None
            assert h.engine._coordinator_task is None
            assert not h.engine.is_online

    asyncio.run(scenario())
