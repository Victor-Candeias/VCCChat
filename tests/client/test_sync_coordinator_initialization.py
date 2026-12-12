"""Automatic initial synchronization with real REST and SQLite."""

import asyncio

from contextlib import asynccontextmanager

import httpx
import pytest

import tests.client.test_sync_coordinator_integration as integration

from Client.rest import RestHTTPError
from Client.sync import SyncEngine

from Client.sync_coordinator import (
    SynchronizationCoordinator
)

from tests.client.test_sync_coordinator_integration import (
    ControlledFeed,
    integration_case,
    verify_checkpoint,
    read_cache,
    snapshot,
    message_page,
    assert_integrity,
    wait,
    CURSOR,
    NEXT_CURSOR,
    OTHER_CURSOR
)

from tests.client.test_sync_coordinator_recovery import (
    initial_sync,
    disconnect,
    reconnect
)


CHECKPOINT_PATH = "/api/v1/sync/checkpoint"

CONVERSATIONS_PATH = "/api/v1/sync/conversations"


@asynccontextmanager
async def initialization_case(
    tmp_path,
    monkeypatch,
    *,
    seed_cache=False,
    full_status=200
):
    """Reuse real client integration helpers with full-sync routes."""

    full_started = asyncio.Event()

    full_gate = asyncio.Event()

    full_paths = []

    original_handler = ControlledFeed.handler

    async def handler(feed, request):

        path = request.url.path

        if path not in {
            CHECKPOINT_PATH,
            CONVERSATIONS_PATH
        }:

            return await original_handler(
                feed,
                request
            )

        assert request.method == "GET"

        assert request.headers.get(
            "Authorization"
        ) == f"Bearer {feed.access_token}"

        full_paths.append(path)

        if path == CHECKPOINT_PATH:

            return httpx.Response(
                200,
                json={"cursor": CURSOR}
            )

        assert dict(request.url.params) == {
            "limit": "2"
        }

        full_started.set()

        await full_gate.wait()

        if full_status != 200:

            return httpx.Response(
                full_status,
                json={
                    "detail": "Simulated full sync failure"
                }
            )

        return httpx.Response(
            200,
            json=message_page([])
        )

    def create_coordinator(
        *args,
        **kwargs
    ):

        return SynchronizationCoordinator(
            *args,
            **kwargs,
            initialize_if_missing=True
        )

    monkeypatch.setattr(
        ControlledFeed,
        "handler",
        handler
    )

    monkeypatch.setattr(
        integration,
        "SynchronizationCoordinator",
        create_coordinator
    )

    async with integration_case(
        tmp_path,
        monkeypatch,
        seed_cache=seed_cache
    ) as h:

        h.full_started = full_started

        h.full_gate = full_gate

        h.full_paths = full_paths

        try:

            yield h

        finally:

            full_gate.set()


def test_initialization_missing_cursor_and_notifications(
    tmp_path,
    monkeypatch
):
    """Initialize first, recover REST changes and drain notifications."""

    async def scenario():

        async with initialization_case(
            tmp_path,
            monkeypatch
        ) as h:

            await wait(
                h.full_started.wait()
            )

            assert h.supervisor.status.connected

            assert not h.supervisor.status.recovered

            assert h.coordinator.synchronizing

            assert h.previous.cursor is None

            assert h.feed.requests == []

            assert h.full_paths == [
                CHECKPOINT_PATH,
                CONVERSATIONS_PATH
            ]

            # Notifications received while collecting
            # the full snapshot must not be lost.

            for _ in range(100):

                h.client.notify()

            assert h.supervisor.pending_sync(1)

            h.full_gate.set()

            await h.feed.expect(CURSOR)

            await verify_checkpoint(
                h,
                CURSOR,
                revision_increment=1
            )

            assert h.confirmed.empty()

            assert not h.supervisor.status.recovered

            h.feed.release(
                1,
                NEXT_CURSOR
            )

            await h.feed.expect(NEXT_CURSOR)

            await verify_checkpoint(
                h,
                NEXT_CURSOR,
                revision_increment=2
            )

            assert h.confirmed.empty()

            assert not h.supervisor.status.recovered

            h.feed.release(
                0,
                OTHER_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 1

            await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=3
            )

            assert await read_cache(
                h.storage,
                h.account_id
            ) == [
                snapshot(1, 10)
            ]

            assert h.supervisor.status.recovered

            assert h.feed.requests == [
                CURSOR,
                NEXT_CURSOR
            ]

            assert h.full_paths == [
                CHECKPOINT_PATH,
                CONVERSATIONS_PATH
            ]

            assert h.feed.maximum_active == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_initialization_existing_cursor_and_reconnect(
    tmp_path,
    monkeypatch
):
    """Never replace an existing cursor on normal reconnection."""

    async def scenario():

        async with initialization_case(
            tmp_path,
            monkeypatch,
            seed_cache=True
        ) as h:

            previous = await initial_sync(h)

            assert h.full_paths == []

            assert not h.full_started.is_set()

            # An explicit conditional initialization
            # is also a no-op for an initialized account.

            engine = SyncEngine(
                h.rest,
                h.auth
            )

            assert await engine.initialize_if_missing() == previous

            assert h.full_paths == []

            await disconnect(h)

            await reconnect(
                h,
                generation=2
            )

            await h.feed.expect(NEXT_CURSOR)

            assert not h.supervisor.status.recovered

            assert h.full_paths == []

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == previous

            h.feed.release(
                0,
                OTHER_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 2

            await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            assert await read_cache(
                h.storage,
                h.account_id
            ) == h.old

            assert h.supervisor.status.recovered

            assert h.full_paths == []

            assert h.feed.maximum_active == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_initialization_disconnect_during_full_snapshot(
    tmp_path,
    monkeypatch
):
    """Complete an in-flight snapshot without confirming an old generation."""

    async def scenario():

        async with initialization_case(
            tmp_path,
            monkeypatch
        ) as h:

            await wait(
                h.full_started.wait()
            )

            assert h.coordinator.synchronizing

            await disconnect(h)

            await reconnect(
                h,
                generation=2
            )

            assert h.supervisor.retry_attempts == 1

            assert h.confirmed.empty()

            assert h.feed.requests == []

            h.full_gate.set()

            await h.feed.expect(CURSOR)

            assert (
                h.supervisor.connection_generation
                == 2
            )

            assert not h.supervisor.status.recovered

            await verify_checkpoint(
                h,
                CURSOR,
                revision_increment=1
            )

            assert h.confirmed.empty()

            h.feed.release(
                0,
                NEXT_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 2

            await verify_checkpoint(
                h,
                NEXT_CURSOR,
                revision_increment=2
            )

            assert h.supervisor.status.recovered

            assert h.supervisor.retry_attempts == 0

            assert h.full_paths == [
                CHECKPOINT_PATH,
                CONVERSATIONS_PATH
            ]

            assert h.feed.requests == [
                CURSOR
            ]

            assert h.client.maximum_receivers == 1

            assert h.feed.maximum_active == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_initialization_full_snapshot_failure(
    tmp_path,
    monkeypatch
):
    """A failed full snapshot cannot persist its initial cursor."""

    async def scenario():

        async with initialization_case(
            tmp_path,
            monkeypatch,
            full_status=503
        ) as h:

            await wait(
                h.full_started.wait()
            )

            assert h.previous.cursor is None

            h.full_gate.set()

            with pytest.raises(RestHTTPError) as captured:

                await wait(
                    h.coordinator_task
                )

            assert captured.value.status_code == 503

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == h.previous

            assert await read_cache(
                h.storage,
                h.account_id
            ) == []

            assert h.feed.requests == []

            assert h.confirmed.empty()

            assert not h.supervisor.status.recovered

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_initialization_cancel_during_full_snapshot(
    tmp_path,
    monkeypatch
):
    """Cancellation before completion leaves the checkpoint unchanged."""

    async def scenario():

        async with initialization_case(
            tmp_path,
            monkeypatch
        ) as h:

            await wait(
                h.full_started.wait()
            )

            assert h.coordinator.synchronizing

            h.coordinator_task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await wait(
                    h.coordinator_task
                )

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == h.previous

            assert h.previous.cursor is None

            assert await read_cache(
                h.storage,
                h.account_id
            ) == []

            assert h.feed.requests == []

            assert h.confirmed.empty()

            assert not h.supervisor.status.recovered

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "option",
    [None, 0, 1, "true"]
)
def test_initialization_invalid_option(option):

    with pytest.raises(
        ValueError,
        match="Invalid automatic initialization option"
    ):

        SynchronizationCoordinator(
            None,
            None,
            None,
            session_key="test-session",
            initialize_if_missing=option
        )
