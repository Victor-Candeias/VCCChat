"""Observable WebSocket supervisor lifecycle status."""

import asyncio

from dataclasses import (
    FrozenInstanceError,
    fields
)

from contextlib import asynccontextmanager

import pytest

from Client.websocket_supervisor import (
    SupervisorStatus,
    SupervisorState
)

from tests.client.test_client_websocket_supervisor import (
    config_factory,
    notification_factory,
    notification_stop,
    remote_close
)


async def wait(awaitable):

    return await asyncio.wait_for(
        awaitable,
        timeout=2.0
    )


@asynccontextmanager
async def running_supervisor(supervisor):

    task = asyncio.create_task(
        supervisor.run()
    )

    try:

        yield task

    finally:

        await notification_stop(
            supervisor,
            task
        )


def test_lifecycle_status_initial_snapshot(
    notification_factory
):

    supervisor, client, sleep = (
        notification_factory()
    )

    status = supervisor.status

    assert isinstance(status, SupervisorStatus)

    assert status.revision == 0

    assert status.state == SupervisorState.IDLE

    assert status.generation == 0

    assert not status.connected

    assert not status.recovered

    assert not status.running

    assert not status.stopping

    assert {
        item.name
        for item in fields(status)
    } == {
        "revision",
        "state",
        "generation",
        "connected",
        "recovered",
        "running",
        "stopping"
    }

    with pytest.raises(FrozenInstanceError):

        status.revision = 100


@pytest.mark.parametrize(
    "revision",
    [-1, True, 1.5, None, 1]
)
def test_lifecycle_status_invalid_revision(
    notification_factory,
    revision
):

    async def scenario():

        supervisor, client, sleep = (
            notification_factory()
        )

        with pytest.raises(ValueError):

            await supervisor.wait_for_status(
                after_revision=revision
            )

    asyncio.run(scenario())


def test_lifecycle_status_connection_and_recovery(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = (
            notification_factory()
        )

        original = supervisor.status

        client.connect_gate = asyncio.Event()

        async with running_supervisor(supervisor):

            observer = None

            try:

                await wait(
                    client.connect_started.wait()
                )

                connecting = await wait(
                    supervisor.wait_for_status(
                        after_revision=original.revision
                    )
                )

                assert (
                    connecting.state
                    == SupervisorState.CONNECTING
                )

                assert connecting.running

                assert not connecting.connected

                assert not connecting.recovered

                client.connect_gate.set()

                await wait(
                    client.receivers_started.get()
                )

                connected = await wait(
                    supervisor.wait_for_status(
                        after_revision=connecting.revision
                    )
                )

                assert (
                    connected.state
                    == SupervisorState.CONNECTED
                )

                assert connected.generation == 1

                assert connected.connected

                assert not connected.recovered

                observer = asyncio.create_task(
                    supervisor.wait_for_status(
                        after_revision=connected.revision
                    )
                )

                await asyncio.sleep(0)

                assert not observer.done()

                assert supervisor.confirm_recovery(1)

                recovered = await wait(observer)

                assert recovered.recovered

                assert recovered.connected

                assert (
                    recovered.revision
                    > connected.revision
                )

                assert recovered.state == connected.state

                assert not connected.recovered

                # Repeated confirmation is idempotent.

                assert supervisor.confirm_recovery(1)

                assert supervisor.status == recovered

                # Obsolete generations cannot confirm recovery.

                assert not supervisor.confirm_recovery(0)

                assert supervisor.status == recovered

            finally:

                client.connect_gate.set()

                if observer is not None:

                    if not observer.done():

                        observer.cancel()

                    await asyncio.gather(
                        observer,
                        return_exceptions=True
                    )

    asyncio.run(scenario())


def test_lifecycle_status_stop_during_cleanup(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = (
            notification_factory()
        )

        client.close_gate = asyncio.Event()

        async with running_supervisor(supervisor):

            stop_task = None

            try:

                await wait(
                    client.receivers_started.get()
                )

                assert supervisor.confirm_recovery(1)

                recovered = supervisor.status

                stop_task = asyncio.create_task(
                    supervisor.stop()
                )

                await wait(
                    client.close_started.wait()
                )

                closing = await wait(
                    supervisor.wait_for_status(
                        after_revision=recovered.revision
                    )
                )

                assert (
                    closing.state
                    == SupervisorState.CLOSING
                )

                assert closing.running

                assert closing.stopping

                assert not closing.recovered

                assert not closing.connected

                assert not stop_task.done()

                client.close_gate.set()

                await wait(stop_task)

                stopped = await wait(
                    supervisor.wait_for_status(
                        after_revision=closing.revision
                    )
                )

                assert (
                    stopped.state
                    == SupervisorState.STOPPED
                )

                assert not stopped.running

                assert not stopped.stopping

                assert not stopped.connected

                assert not stopped.recovered

                assert not supervisor.cleanup_required

                assert client.active_receivers == 0

            finally:

                client.close_gate.set()

                if stop_task is not None:

                    await asyncio.gather(
                        stop_task,
                        return_exceptions=True
                    )

    asyncio.run(scenario())


def test_lifecycle_status_reconnect_generation(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = (
            notification_factory()
        )

        async with running_supervisor(supervisor):

            await wait(
                client.receivers_started.get()
            )

            assert supervisor.confirm_recovery(1)

            first = supervisor.status

            assert first.recovered

            client.receiver_results.put_nowait(
                remote_close(1006)
            )

            assert await wait(
                sleep.delays.get()
            ) == 1.0

            backoff = await wait(
                supervisor.wait_for_status(
                    after_revision=first.revision
                )
            )

            assert (
                backoff.state
                == SupervisorState.BACKOFF
            )

            assert not backoff.connected

            assert not backoff.recovered

            assert backoff.generation == 1

            sleep.release()

            await wait(
                client.receivers_started.get()
            )

            second = await wait(
                supervisor.wait_for_status(
                    after_revision=backoff.revision
                )
            )

            assert second.connected

            assert second.generation == 2

            assert not second.recovered

            assert not supervisor.confirm_recovery(1)

            assert supervisor.status == second

            assert supervisor.confirm_recovery(2)

            recovered = await wait(
                supervisor.wait_for_status(
                    after_revision=second.revision
                )
            )

            assert recovered.recovered

            assert recovered.generation == 2

            assert supervisor.retry_attempts == 0

    asyncio.run(scenario())


def test_lifecycle_status_revisions_survive_restart(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = (
            notification_factory()
        )

        async with running_supervisor(supervisor):

            await wait(
                client.receivers_started.get()
            )

            assert supervisor.confirm_recovery(1)

        stopped = supervisor.status

        assert (
            stopped.state
            == SupervisorState.STOPPED
        )

        observer = asyncio.create_task(
            supervisor.wait_for_status(
                after_revision=stopped.revision
            )
        )

        try:

            await asyncio.sleep(0)

            assert not observer.done()

            async with running_supervisor(supervisor):

                await wait(
                    client.receivers_started.get()
                )

                observed = await wait(observer)

                current = supervisor.status

                assert (
                    observed.revision
                    > stopped.revision
                )

                assert (
                    current.revision
                    >= observed.revision
                )

                assert current.generation == 2

                assert current.connected

                assert not current.recovered

        finally:

            if not observer.done():

                observer.cancel()

            await asyncio.gather(
                observer,
                return_exceptions=True
            )

    asyncio.run(scenario())


def test_lifecycle_status_independent_observers(
    notification_factory
):

    async def scenario():

        original_tasks = set(
            asyncio.all_tasks()
        )

        supervisor, client, sleep = (
            notification_factory()
        )

        revision = supervisor.status.revision

        cancelled = asyncio.create_task(
            supervisor.wait_for_status(
                after_revision=revision
            )
        )

        remaining = asyncio.create_task(
            supervisor.wait_for_status(
                after_revision=revision
            )
        )

        try:

            await asyncio.sleep(0)

            cancelled.cancel()

            with pytest.raises(asyncio.CancelledError):

                await cancelled

            assert not remaining.done()

            async with running_supervisor(supervisor):

                observed = await wait(remaining)

                assert observed.revision > revision

                await wait(
                    client.receivers_started.get()
                )

                assert supervisor.running

                assert supervisor.is_connected

                assert client.active_receivers == 1

        finally:

            for observer in (
                cancelled,
                remaining
            ):

                if not observer.done():

                    observer.cancel()

            await asyncio.gather(
                cancelled,
                remaining,
                return_exceptions=True
            )

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_lifecycle_status_fatal_failure(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = (
            notification_factory()
        )

        async with running_supervisor(supervisor) as task:

            await wait(
                client.receivers_started.get()
            )

            assert supervisor.confirm_recovery(1)

            previous = supervisor.status

            client.receiver_results.put_nowait(
                RuntimeError(
                    "Simulated fatal failure"
                )
            )

            with pytest.raises(RuntimeError):

                await wait(task)

            failed = await wait(
                supervisor.wait_for_status(
                    after_revision=previous.revision
                )
            )

            assert (
                failed.state
                == SupervisorState.FAILED
            )

            assert not failed.running

            assert not failed.connected

            assert not failed.recovered

            assert not failed.stopping

            assert not supervisor.cleanup_required

            assert client.active_receivers == 0

    asyncio.run(scenario())
