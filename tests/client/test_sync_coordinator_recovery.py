"""Recovery of persisted changes after WebSocket connection loss."""

import asyncio

import pytest

from Client.rest import RestHTTPError

from Client.websocket import (
    WebSocketHandshakeError
)

from Client.websocket_supervisor import (
    SupervisorState
)

from tests.client.test_sync_coordinator_integration import (
    integration_case,
    verify_checkpoint,
    verify_cache,
    wait,
    CURSOR,
    NEXT_CURSOR,
    OTHER_CURSOR,
    FINAL_CURSOR,
    assert_integrity,
    remote_close
)


async def initial_sync(h):
    """Complete an initial incremental synchronization."""

    await h.feed.expect(CURSOR)

    h.feed.release(
        0,
        NEXT_CURSOR
    )

    assert await wait(
        h.confirmed.get()
    ) == 1

    assert h.supervisor.retry_attempts == 0

    return await verify_checkpoint(
        h,
        NEXT_CURSOR,
        revision_increment=1
    )


async def disconnect(
    h,
    *,
    expected_delay=1.0
):

    h.client.receiver_results.put_nowait(
        remote_close(1006)
    )

    assert await wait(
        h.sleep.delays.get()
    ) == expected_delay

    assert (
        h.supervisor.state
        == SupervisorState.BACKOFF
    )

    assert not h.supervisor.is_connected


async def reconnect(
    h,
    *,
    generation
):

    h.sleep.release()

    await wait(
        h.client.receivers_started.get()
    )

    assert h.supervisor.is_connected

    assert (
        h.supervisor.connection_generation
        == generation
    )


def test_recovery_missed_notifications_and_multiple_pages(
    tmp_path,
    monkeypatch
):
    """Recover persisted changes without receiving notifications."""

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            previous = await initial_sync(h)

            await disconnect(h)

            assert h.feed.requests == [
                CURSOR
            ]

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == previous

            # Changes exist on the server while the
            # WebSocket is disconnected.
            #
            # No notification is emitted to the client.

            await reconnect(
                h,
                generation=2
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            assert h.supervisor.retry_attempts == 1

            assert not h.supervisor.pending_sync(2)

            h.feed.release(
                2,
                OTHER_CURSOR,
                has_more=True
            )

            await h.feed.expect(
                OTHER_CURSOR
            )

            await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            await verify_cache(h, 20)

            # The first page is committed, but recovery
            # must not be confirmed before all pages finish.

            assert h.confirmed.empty()

            assert h.supervisor.retry_attempts == 1

            h.feed.release(
                1,
                FINAL_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 2

            await verify_checkpoint(
                h,
                FINAL_CURSOR,
                revision_increment=3
            )

            await verify_cache(h, 30)

            assert h.supervisor.retry_attempts == 0

            assert h.feed.requests == [
                CURSOR,
                NEXT_CURSOR,
                OTHER_CURSOR
            ]

            assert (
                "/api/v1/sync/checkpoint"
                not in h.feed.paths
            )

            assert h.feed.maximum_active == 1

            assert h.client.maximum_receivers == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_recovery_multiple_disconnects_during_active_sync(
    tmp_path,
    monkeypatch
):
    """Reject recovery confirmation from obsolete generations."""

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            previous = await initial_sync(h)

            await disconnect(h)

            await reconnect(
                h,
                generation=2
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            assert h.feed.active == 1

            # Generation 2 loses its connection while
            # the recovery REST request is still running.

            await disconnect(
                h,
                expected_delay=2.0
            )

            await reconnect(
                h,
                generation=3
            )

            assert h.feed.active == 1

            await disconnect(
                h,
                expected_delay=4.0
            )

            await reconnect(
                h,
                generation=4
            )

            assert h.supervisor.retry_attempts == 3

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == previous

            assert h.confirmed.empty()

            assert h.feed.requests == [
                CURSOR,
                NEXT_CURSOR
            ]

            # The original REST request may finish,
            # but it cannot confirm generations 3 or 4.

            h.client.notify()

            h.feed.release(
                1,
                OTHER_CURSOR
            )

            await h.feed.expect(
                OTHER_CURSOR
            )

            await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            assert h.confirmed.empty()

            assert h.supervisor.retry_attempts == 3

            assert not h.supervisor.confirm_recovery(2)

            assert not h.supervisor.confirm_recovery(3)

            h.feed.release(
                1,
                FINAL_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 4

            await verify_checkpoint(
                h,
                FINAL_CURSOR,
                revision_increment=3
            )

            await verify_cache(h, 30)

            assert h.supervisor.retry_attempts == 0

            assert h.feed.maximum_active == 1

            assert h.client.maximum_receivers == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status_code",
    [401, 503]
)
def test_recovery_rest_failure_after_committed_page(
    tmp_path,
    monkeypatch,
    status_code
):
    """Keep the last committed checkpoint after recovery failure."""

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            await initial_sync(h)

            await disconnect(h)

            await reconnect(
                h,
                generation=2
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            h.feed.release(
                2,
                OTHER_CURSOR,
                has_more=True
            )

            await h.feed.expect(
                OTHER_CURSOR
            )

            committed = await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            await verify_cache(h, 20)

            h.feed.fail(status_code)

            with pytest.raises(RestHTTPError) as captured:

                await wait(
                    h.coordinator_task
                )

            assert (
                captured.value.status_code
                == status_code
            )

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == committed

            await verify_cache(h, 20)

            assert h.confirmed.empty()

            assert h.supervisor.retry_attempts == 1

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            assert h.feed.active == 0

            assert h.supervisor.is_connected

            assert h.feed.requests == [
                CURSOR,
                NEXT_CURSOR,
                OTHER_CURSOR
            ]

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_recovery_cancellation_after_committed_page(
    tmp_path,
    monkeypatch
):
    """Cancellation preserves the last completed recovery page."""

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            await initial_sync(h)

            await disconnect(h)

            await reconnect(
                h,
                generation=2
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            h.feed.release(
                2,
                OTHER_CURSOR,
                has_more=True
            )

            await h.feed.expect(
                OTHER_CURSOR
            )

            committed = await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            assert h.feed.active == 1

            h.coordinator_task.cancel()

            with pytest.raises(
                asyncio.CancelledError
            ):

                await wait(
                    h.coordinator_task
                )

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == committed

            await verify_cache(h, 20)

            assert h.confirmed.empty()

            assert h.supervisor.retry_attempts == 1

            assert h.feed.active == 0

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_recovery_stop_during_backoff(
    tmp_path,
    monkeypatch
):
    """Voluntary shutdown must not initiate another recovery."""

    async def scenario():

        original_tasks = set(
            asyncio.all_tasks()
        )

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            previous = await initial_sync(h)

            await disconnect(h)

            assert h.supervisor.retry_attempts == 1

            await wait(
                h.supervisor.stop()
            )

            await wait(
                h.coordinator_task
            )

            assert (
                h.supervisor.state
                == SupervisorState.STOPPED
            )

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            assert not h.supervisor.cleanup_required

            assert h.client.active_receivers == 0

            assert h.feed.active == 0

            assert h.confirmed.empty()

            assert h.feed.requests == [
                CURSOR
            ]

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == previous

            await assert_integrity(
                h.storage
            )

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_recovery_handshake_failure_before_reconnection(
    tmp_path,
    monkeypatch
):
    """Failed handshakes must not advance the generation or cursor."""

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            previous = await initial_sync(h)

            await disconnect(h)

            h.client.connect_errors.append(
                WebSocketHandshakeError(503)
            )

            h.sleep.release()

            assert await wait(
                h.sleep.delays.get()
            ) == 2.0

            assert not h.supervisor.is_connected

            assert (
                h.supervisor.connection_generation
                == 1
            )

            assert h.supervisor.retry_attempts == 2

            assert h.feed.requests == [
                CURSOR
            ]

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == previous

            assert h.confirmed.empty()

            await reconnect(
                h,
                generation=2
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            assert h.supervisor.retry_attempts == 2

            h.feed.release(
                1,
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

            await verify_cache(h, 20)

            assert h.supervisor.retry_attempts == 0

            assert len(h.client.connect_calls) == 3

            assert h.feed.maximum_active == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())
