"""Synchronization coordinator tests with controlled async operations."""

import asyncio

from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

import Client.sync_coordinator as coordinator_module

from Client.auth import AuthStateError
from Client.rest import RestHTTPError, RestTransportError
from Client.sync import SyncStateError, SyncPageLimitError

from Client.sync_coordinator import (
    SynchronizationCoordinator
)

from Client.websocket import (
    WebSocketTransportStateError
)

from tests.client.test_client_websocket_supervisor import (
    config_factory,
    notification_factory,
    notification_stop,
    notification_receiver_started,
    notification_backoff_started,
    make_credentials,
    remote_close
)


TIMEOUT = 2.0


async def wait(awaitable):

    return await asyncio.wait_for(
        awaitable,
        timeout=TIMEOUT
    )


class ControlledSyncEngine:

    def __init__(self):

        self.calls = asyncio.Queue()

        self.results = asyncio.Queue()

        self.total_calls = 0

        self.active = 0

        self.maximum_active = 0

    async def incremental_sync(self):

        self.total_calls += 1

        self.active += 1

        self.maximum_active = max(
            self.maximum_active,
            self.active
        )

        self.calls.put_nowait(self.total_calls)

        try:

            result = await self.results.get()

            if isinstance(result, BaseException):

                raise result

            return result

        finally:

            self.active -= 1

    def finish(self, result=None):

        self.results.put_nowait(result)


@pytest.fixture
def coordinator_factory(
    config_factory,
    notification_factory,
    monkeypatch
):

    def create(
        *,
        sync_interval=30.0,
        session_key=None,
        user_id=None,
        access_token=None
    ):

        supervisor, client, sleep = (
            notification_factory()
        )

        credentials = make_credentials()

        config = config_factory(
            sync_interval=sync_interval
        )

        rest = SimpleNamespace(
            config=config
        )

        tokens = SimpleNamespace(
            access_token=(
                credentials.access_token
                if access_token is None
                else access_token
            ),
            expired=False
        )

        tokens.is_expired = lambda: tokens.expired

        session = SimpleNamespace(
            server_url=config.base_url,
            account_id=1,
            user=SimpleNamespace(
                id=(
                    credentials.user_id
                    if user_id is None
                    else user_id
                )
            ),
            tokens=tokens
        )

        auth = SimpleNamespace(
            session=session
        )

        engine = ControlledSyncEngine()

        monkeypatch.setattr(
            coordinator_module,
            "SyncEngine",
            lambda rest, auth: engine
        )

        confirmed = asyncio.Queue()

        original_confirm = (
            supervisor.confirm_recovery
        )

        def confirm(generation):

            result = original_confirm(generation)

            if result:

                confirmed.put_nowait(generation)

            return result

        monkeypatch.setattr(
            supervisor,
            "confirm_recovery",
            confirm
        )

        coordinator = SynchronizationCoordinator(
            rest,
            auth,
            supervisor,
            session_key=(
                credentials.session_key
                if session_key is None
                else session_key
            )
        )

        return SimpleNamespace(
            supervisor=supervisor,
            client=client,
            sleep=sleep,
            auth=auth,
            session=session,
            rest=rest,
            credentials=credentials,
            engine=engine,
            confirmed=confirmed,
            coordinator=coordinator
        )

    return create


@asynccontextmanager
async def running_case(
    h,
    *,
    connection_blocked=False
):

    supervisor_task = None

    coordinator_task = None

    if connection_blocked:

        h.client.connect_gate = asyncio.Event()

    try:

        supervisor_task = asyncio.create_task(
            h.supervisor.run()
        )

        if connection_blocked:

            await wait(
                h.client.connect_started.wait()
            )

        else:

            await notification_receiver_started(
                h.client
            )

        coordinator_task = asyncio.create_task(
            h.coordinator.run()
        )

        yield coordinator_task

    finally:

        if coordinator_task is not None:

            if not coordinator_task.done():

                coordinator_task.cancel()

            await asyncio.gather(
                coordinator_task,
                return_exceptions=True
            )

        if supervisor_task is not None:

            await notification_stop(
                h.supervisor,
                supervisor_task
            )


def test_coordinator_initial_state(
    coordinator_factory
):

    h = coordinator_factory()

    assert not h.coordinator.running

    assert not h.coordinator.synchronizing

    assert h.engine.total_calls == 0


@pytest.mark.parametrize(
    "invalid",
    [
        "missing",
        "expired",
        "no-account",
        "wrong-server"
    ]
)
def test_coordinator_requires_valid_session(
    coordinator_factory,
    invalid
):

    h = coordinator_factory()

    if invalid == "missing":

        h.auth.session = None

    elif invalid == "expired":

        h.session.tokens.expired = True

    elif invalid == "no-account":

        h.session.account_id = None

    else:

        h.session.server_url = "https://invalid.example"

    with pytest.raises(AuthStateError):

        SynchronizationCoordinator(
            h.rest,
            h.auth,
            h.supervisor,
            session_key=h.credentials.session_key
        )


def test_coordinator_requires_started_supervisor(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await h.coordinator.run()

        assert h.engine.total_calls == 0

        assert not h.coordinator.running

    asyncio.run(scenario())


def test_coordinator_waits_for_authentication(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(
            h,
            connection_blocked=True
        ):

            await asyncio.sleep(0)

            assert h.coordinator.running

            assert h.engine.total_calls == 0

            h.client.connect_gate.set()

            assert await wait(
                h.engine.calls.get()
            ) == 1

            h.engine.finish()

            assert await wait(
                h.confirmed.get()
            ) == 1

    asyncio.run(scenario())


def test_coordinator_initial_incremental_sync(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h):

            assert await wait(
                h.engine.calls.get()
            ) == 1

            assert h.coordinator.running

            assert h.coordinator.synchronizing

            assert h.confirmed.empty()

            h.engine.finish()

            assert await wait(
                h.confirmed.get()
            ) == 1

            assert not h.coordinator.synchronizing

            assert h.engine.maximum_active == 1

        assert not h.coordinator.running

    asyncio.run(scenario())


def test_coordinator_notification_triggers_sync(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h):

            assert await wait(
                h.engine.calls.get()
            ) == 1

            h.engine.finish()

            await wait(h.confirmed.get())

            await wait(
                h.client.notification_waiting.wait()
            )

            h.client.notify()

            assert await wait(
                h.engine.calls.get()
            ) == 2

            assert not h.supervisor.pending_sync(1)

            h.engine.finish()

            await wait(h.confirmed.get())

            assert h.engine.maximum_active == 1

    asyncio.run(scenario())


def test_coordinator_coalesces_notifications_during_sync(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h):

            assert await wait(
                h.engine.calls.get()
            ) == 1

            for _ in range(100):

                h.client.notify()

            assert h.supervisor.pending_sync(1)

            assert h.engine.total_calls == 1

            h.engine.finish()

            assert await wait(
                h.engine.calls.get()
            ) == 2

            assert h.confirmed.empty()

            assert not h.supervisor.pending_sync(1)

            h.engine.finish()

            assert await wait(
                h.confirmed.get()
            ) == 1

            await wait(
                h.client.notification_waiting.wait()
            )

            assert h.engine.total_calls == 2

            assert h.engine.maximum_active == 1

    asyncio.run(scenario())


def test_coordinator_notification_during_followup(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h):

            for number in (1, 2):

                assert await wait(
                    h.engine.calls.get()
                ) == number

                h.client.notify()

                h.engine.finish()

            assert await wait(
                h.engine.calls.get()
            ) == 3

            assert h.confirmed.empty()

            h.engine.finish()

            assert await wait(
                h.confirmed.get()
            ) == 1

            assert h.engine.maximum_active == 1

    asyncio.run(scenario())


def test_coordinator_periodic_sync(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory(
            sync_interval=0.05
        )

        async with running_case(h):

            assert await wait(
                h.engine.calls.get()
            ) == 1

            h.engine.finish()

            await wait(h.confirmed.get())

            # No WebSocket notification is emitted.
            assert await wait(
                h.engine.calls.get()
            ) == 2

            h.engine.finish()

            await wait(h.confirmed.get())

            assert h.engine.maximum_active == 1

    asyncio.run(scenario())


def test_coordinator_waits_during_disconnect(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h):

            await wait(h.engine.calls.get())

            h.engine.finish()

            await wait(h.confirmed.get())

            h.client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await notification_backoff_started(
                h.sleep
            )

            await asyncio.sleep(0)

            assert h.engine.total_calls == 1

            assert not h.supervisor.is_connected

            assert not h.supervisor.matches_credentials(
                1,
                h.credentials
            )

            h.sleep.release()

            await notification_receiver_started(
                h.client
            )

            assert await wait(
                h.engine.calls.get()
            ) == 2

            assert h.supervisor.connection_generation == 2

            assert h.supervisor.retry_attempts == 1

            h.engine.finish()

            assert await wait(
                h.confirmed.get()
            ) == 2

            assert h.supervisor.retry_attempts == 0

    asyncio.run(scenario())


def test_coordinator_disconnect_during_active_sync(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h):

            await wait(h.engine.calls.get())

            h.client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await notification_backoff_started(
                h.sleep
            )

            h.sleep.release()

            await notification_receiver_started(
                h.client
            )

            assert h.supervisor.connection_generation == 2

            h.client.notify()

            assert h.engine.total_calls == 1

            assert h.engine.active == 1

            h.engine.finish()

            assert await wait(
                h.engine.calls.get()
            ) == 2

            assert h.confirmed.empty()

            assert not h.supervisor.pending_sync(2)

            h.engine.finish()

            assert await wait(
                h.confirmed.get()
            ) == 2

            assert h.engine.maximum_active == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "mismatch",
    ["session_key", "user_id", "access_token"]
)
def test_coordinator_rejects_mismatched_credentials(
    coordinator_factory,
    mismatch
):

    async def scenario():

        values = {
            "session_key": "different-session",
            "user_id": str(uuid4()),
            "access_token": "different-token"
        }

        h = coordinator_factory(
            **{mismatch: values[mismatch]}
        )

        async with running_case(h) as task:

            with pytest.raises(AuthStateError):

                await wait(task)

            assert h.engine.total_calls == 0

            assert h.confirmed.empty()

            assert h.supervisor.is_connected

            assert not h.coordinator.running

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "change",
    ["logout", "replacement", "expiration"]
)
def test_coordinator_rejects_session_change(
    coordinator_factory,
    change
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h) as task:

            await wait(h.engine.calls.get())

            if change == "logout":

                h.auth.session = None

            elif change == "replacement":

                h.auth.session = SimpleNamespace(
                    **vars(h.session)
                )

            else:

                h.session.tokens.expired = True

            h.engine.finish()

            with pytest.raises(AuthStateError):

                await wait(task)

            assert h.confirmed.empty()

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "error",
    [
        RestHTTPError(401),
        RestHTTPError(403),
        RestHTTPError(429),
        RestHTTPError(503),
        RestTransportError("network error"),
        SyncStateError("Initial synchronization required"),
        SyncPageLimitError("Page budget exhausted")
    ]
)
def test_coordinator_propagates_sync_failure(
    coordinator_factory,
    error
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h) as task:

            await wait(h.engine.calls.get())

            h.engine.finish(error)

            with pytest.raises(type(error)) as captured:

                await wait(task)

            assert captured.value is error

            assert h.confirmed.empty()

            assert h.engine.total_calls == 1

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

    asyncio.run(scenario())


def test_coordinator_duplicate_run_rejected(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h):

            await wait(h.engine.calls.get())

            with pytest.raises(SyncStateError):

                await h.coordinator.run()

            assert h.coordinator.running

            assert h.coordinator.synchronizing

            assert h.engine.total_calls == 1

    asyncio.run(scenario())


def test_coordinator_cancellation_during_sync(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h) as task:

            await wait(h.engine.calls.get())

            task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await wait(task)

            assert h.engine.active == 0

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            assert h.confirmed.empty()

            assert h.supervisor.is_connected

    asyncio.run(scenario())


def test_coordinator_cancellation_during_wait(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h) as task:

            await wait(h.engine.calls.get())

            h.engine.finish()

            await wait(h.confirmed.get())

            await wait(
                h.client.notification_waiting.wait()
            )

            task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await wait(task)

            assert not h.coordinator.running

            assert h.supervisor.is_connected

            assert h.client.active_receivers == 1

    asyncio.run(scenario())


def test_coordinator_supervisor_stop(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h) as task:

            await wait(h.engine.calls.get())

            h.engine.finish()

            await wait(h.confirmed.get())

            await wait(h.supervisor.stop())

            await wait(task)

            assert not h.coordinator.running

            assert h.engine.total_calls == 1

    asyncio.run(scenario())


def test_coordinator_supervisor_authentication_failure(
    coordinator_factory
):

    async def scenario():

        h = coordinator_factory()

        async with running_case(h) as task:

            await wait(h.engine.calls.get())

            h.engine.finish()

            await wait(h.confirmed.get())

            h.client.receiver_results.put_nowait(
                remote_close(4401)
            )

            with pytest.raises(AuthStateError):

                await wait(task)

            assert not h.coordinator.running

            assert h.engine.total_calls == 1

    asyncio.run(scenario())


def test_coordinator_no_orphan_tasks_or_storage(
    coordinator_factory,
    tmp_path
):

    async def scenario():

        original_tasks = set(
            asyncio.all_tasks()
        )

        h = coordinator_factory()

        async with running_case(h):

            for number in range(1, 6):

                assert await wait(
                    h.engine.calls.get()
                ) == number

                h.client.notify()

                h.engine.finish()

            assert await wait(
                h.engine.calls.get()
            ) == 6

            h.engine.finish()

            await wait(h.confirmed.get())

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

        assert h.engine.maximum_active == 1

        assert h.engine.active == 0

        assert not h.coordinator.running

        assert not list(tmp_path.iterdir())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "cleanup_fails",
    [False, True],
    ids=[
        "normal-shutdown",
        "cleanup-failure"
    ]
)
def test_coordinator_waits_for_shutdown_result(
    coordinator_factory,
    monkeypatch,
    cleanup_fails
):
    """Do not classify shutdown before cleanup terminates."""

    from Client.websocket_supervisor import (
        SupervisorCleanupError,
        SupervisorState
    )

    async def scenario():

        h = coordinator_factory()

        h.client.close_gate = asyncio.Event()

        connection_waiting = asyncio.Event()

        original_wait = (
            h.supervisor.wait_for_connection
        )

        async def observed_wait(
            *,
            after_generation=0
        ):

            if after_generation == 1:

                connection_waiting.set()

            return await original_wait(
                after_generation=after_generation
            )

        monkeypatch.setattr(
            h.supervisor,
            "wait_for_connection",
            observed_wait
        )

        async with running_case(h) as task:

            stop_task = None

            try:

                assert await wait(
                    h.engine.calls.get()
                ) == 1

                h.engine.finish()

                assert await wait(
                    h.confirmed.get()
                ) == 1

                await wait(
                    h.client.notification_waiting.wait()
                )

                if cleanup_fails:

                    h.client.close_error = RuntimeError(
                        "simulated cleanup failure"
                    )

                stop_task = asyncio.create_task(
                    h.supervisor.stop()
                )

                await wait(
                    h.client.close_started.wait()
                )

                await wait(
                    connection_waiting.wait()
                )

                await asyncio.sleep(0)

                assert (
                    h.supervisor.state
                    == SupervisorState.CLOSING
                )

                assert not stop_task.done()

                assert not task.done()

                assert h.coordinator.running

                assert not h.coordinator.synchronizing

                assert h.engine.total_calls == 1

                assert not h.supervisor.is_connected

                h.client.close_gate.set()

                if cleanup_fails:

                    with pytest.raises(
                        SupervisorCleanupError
                    ):

                        await wait(stop_task)

                    with pytest.raises(
                        WebSocketTransportStateError
                    ):

                        await wait(task)

                    assert (
                        h.supervisor.state
                        == SupervisorState.FAILED
                    )

                    assert h.supervisor.cleanup_required

                else:

                    await wait(stop_task)

                    await wait(task)

                    assert (
                        h.supervisor.state
                        == SupervisorState.STOPPED
                    )

                    assert not h.supervisor.cleanup_required

                assert not h.coordinator.running

                assert not h.coordinator.synchronizing

                assert h.engine.total_calls == 1

                assert h.client.maximum_receivers == 1

                assert h.client.active_receivers == 0

                assert h.sleep.delays.empty()

            finally:

                h.client.close_gate.set()

                if stop_task is not None:

                    await asyncio.gather(
                        stop_task,
                        return_exceptions=True
                    )

                # Permit the test harness to retry cleanup
                # after the simulated cleanup failure.
                h.client.close_error = None

    asyncio.run(scenario())
