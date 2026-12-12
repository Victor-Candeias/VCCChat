"""Integration of coordinator, real REST client and SQLite storage.

Only the HTTP transport and WebSocket connection are simulated.
Authentication, synchronization, coordination and storage use
their actual client implementations.
"""

import asyncio

from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

import Client.websocket_supervisor as supervisor_module

from Client.auth import AuthStateError
from Client.config import ClientConfig
from Client.rest import RestClient, RestHTTPError
from Client.storage import LocalStorage
from Client.sync import SyncStateError

from Client.sync_coordinator import (
    SynchronizationCoordinator
)

from Client.websocket_supervisor import (
    SupervisorCredentials,
    SupervisorState,
    WebSocketSupervisor
)

from tests.client.test_sync import (
    engine_login,
    engine_transport
)

from tests.client.test_sync_affected import (
    entity_id
)

from tests.client.test_sync_reconciliation import (
    conversation_payload
)

from tests.client.test_sync_reconciled_page import (
    conversation_path,
    messages_path,
    snapshot_message
)

from tests.client.test_sync_conversation_snapshot import (
    message_page
)

from tests.client.test_sync_incremental_atomic import (
    CURSOR,
    NEXT_CURSOR,
    OTHER_CURSOR,
    CHANGES_PATH,
    read_cache,
    seed,
    snapshot
)

from tests.client.test_sync_incremental_engine import (
    response,
    FINAL_CURSOR
)

from tests.client.test_sync_incremental_concurrency import (
    assert_integrity
)

from tests.client.test_client_websocket_supervisor import (
    NotificationSupervisorClient,
    ControlledSleep,
    notification_stop,
    remote_close
)


TIMEOUT = 10.0


async def wait(awaitable):

    return await asyncio.wait_for(
        awaitable,
        timeout=TIMEOUT
    )


class ControlledFeed:
    """Controlled incremental feed with real REST parsing."""

    def __init__(self):

        self.requests = []

        self.paths = []

        self.started = asyncio.Queue()

        self.responses = asyncio.Queue()

        self.active = 0

        self.maximum_active = 0

        self.access_token = None

        self.coordinator_task = None

    async def handler(self, request):

        assert request.method == "GET"

        assert (
            request.headers.get("Authorization")
            == f"Bearer {self.access_token}"
        )

        path = request.url.path

        self.paths.append(path)

        if path == CHANGES_PATH:

            params = dict(request.url.params)

            assert set(params) == {
                "cursor",
                "limit"
            }

            assert params["limit"] == "2"

            cursor = params["cursor"]

            self.requests.append(cursor)

            self.active += 1

            self.maximum_active = max(
                self.maximum_active,
                self.active
            )

            self.started.put_nowait(cursor)

            try:

                return await self.responses.get()

            finally:

                self.active -= 1

        if path == conversation_path(1):

            return httpx.Response(
                200,
                json=conversation_payload(
                    entity_id(1)
                )
            )

        if path == messages_path(1):

            return httpx.Response(
                200,
                json=message_page([
                    snapshot_message(
                        1,
                        len(self.requests) * 10
                    )
                ])
            )

        raise AssertionError(
            f"Unexpected synchronization path: {path}"
        )

    async def expect(self, cursor):
        """Wait for a feed request or expose coordinator failure."""

        coordinator_task = self.coordinator_task

        assert coordinator_task is not None

        request_task = asyncio.create_task(
            self.started.get()
        )

        try:

            done, _ = await asyncio.wait(
                {
                    request_task,
                    coordinator_task
                },
                timeout=TIMEOUT,
                return_when=asyncio.FIRST_COMPLETED
            )

            if coordinator_task in done:

                # Propagate the original exception.
                coordinator_task.result()

                raise AssertionError(
                    "Coordinator ended before expected feed request"
                )

            if request_task not in done:

                raise TimeoutError(
                    "Expected incremental feed request "
                    "was not received"
                )

            actual = request_task.result()

            assert actual == cursor

        finally:

            if not request_task.done():

                request_task.cancel()

            await asyncio.gather(
                request_task,
                return_exceptions=True
            )

    def release(
        self,
        count,
        next_cursor,
        *,
        has_more=False
    ):

        self.responses.put_nowait(
            response(
                count,
                next_cursor,
                has_more=has_more
            )
        )

    def fail(self, status_code):

        self.responses.put_nowait(
            httpx.Response(
                status_code,
                json={
                    "detail": "Simulated REST failure"
                }
            )
        )


@asynccontextmanager
async def integration_case(
    tmp_path,
    monkeypatch,
    *,
    sync_interval=30.0,
    seed_cache=True,
    mismatched_session=False
):

    feed = ControlledFeed()

    config = ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "coordinator.db",
        page_size=2,
        sync_interval=sync_interval,
        test_mode=True
    )

    transport = httpx.MockTransport(
        engine_transport(feed.handler)
    )

    async with RestClient(
        config,
        transport=transport
    ) as rest:

        auth, session = await engine_login(rest)

        assert session.account_id is not None

        feed.access_token = (
            session.tokens.access_token
        )

        storage = LocalStorage(config)

        account_id = session.account_id

        supervisor = None

        supervisor_task = None

        coordinator_task = None

        try:

            if seed_cache:

                old, previous = await seed(
                    storage,
                    account_id
                )

            else:

                old = None

                previous = await storage.get_checkpoint(
                    account_id
                )

                assert previous.cursor is None

            client = NotificationSupervisorClient()

            sleep = ControlledSleep()

            credentials = SupervisorCredentials(
                session_key=str(uuid4()),
                user_id=session.user.id,
                access_token=session.tokens.access_token
            )

            monkeypatch.setattr(
                supervisor_module,
                "WebSocketClient",
                lambda config: client
            )

            supervisor = WebSocketSupervisor(
                config,
                credential_provider=lambda: credentials,
                random_source=lambda: 1.0,
                sleep=sleep
            )

            confirmed = asyncio.Queue()

            original_confirm = (
                supervisor.confirm_recovery
            )

            def confirm(generation):

                result = original_confirm(
                    generation
                )

                if result:

                    confirmed.put_nowait(
                        generation
                    )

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
                    str(uuid4())
                    if mismatched_session
                    else credentials.session_key
                )
            )

            supervisor_task = asyncio.create_task(
                supervisor.run()
            )

            assert await wait(
                client.receivers_started.get()
            ) == 1

            coordinator_task = asyncio.create_task(
                coordinator.run()
            )

            feed.coordinator_task = coordinator_task

            yield SimpleNamespace(
                feed=feed,
                rest=rest,
                auth=auth,
                session=session,
                storage=storage,
                account_id=account_id,
                old=old,
                previous=previous,
                client=client,
                sleep=sleep,
                supervisor=supervisor,
                supervisor_task=supervisor_task,
                coordinator=coordinator,
                coordinator_task=coordinator_task,
                confirmed=confirmed
            )

        finally:

            try:

                if coordinator_task is not None:

                    if not coordinator_task.done():

                        coordinator_task.cancel()

                    await asyncio.gather(
                        coordinator_task,
                        return_exceptions=True
                    )

                if supervisor_task is not None:

                    await notification_stop(
                        supervisor,
                        supervisor_task
                    )

            finally:

                await auth.logout()


async def verify_checkpoint(
    h,
    cursor,
    *,
    revision_increment
):

    checkpoint = await h.storage.get_checkpoint(
        h.account_id
    )

    assert checkpoint.cursor == cursor

    assert checkpoint.revision == (
        h.previous.revision + revision_increment
    )

    return checkpoint


async def verify_cache(h, value):

    assert await read_cache(
        h.storage,
        h.account_id
    ) == [
        snapshot(1, value),
        h.old[1],
        h.old[2]
    ]


def test_coordinator_integration_notification_and_coalescing(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            await h.feed.expect(CURSOR)

            assert h.coordinator.synchronizing

            for _ in range(100):

                h.client.notify()

            assert h.supervisor.pending_sync(1)

            assert h.feed.requests == [
                CURSOR
            ]

            h.feed.release(
                1,
                NEXT_CURSOR
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            await verify_checkpoint(
                h,
                NEXT_CURSOR,
                revision_increment=1
            )

            await verify_cache(h, 10)

            assert h.confirmed.empty()

            assert not h.supervisor.pending_sync(1)

            h.feed.release(
                1,
                OTHER_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 1

            await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            await verify_cache(h, 20)

            # A later notification must trigger a new
            # incremental request using the saved cursor.
            h.client.notify()

            await h.feed.expect(
                OTHER_CURSOR
            )

            h.feed.release(
                1,
                FINAL_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 1

            await verify_checkpoint(
                h,
                FINAL_CURSOR,
                revision_increment=3
            )

            await verify_cache(h, 30)

            assert h.feed.requests == [
                CURSOR,
                NEXT_CURSOR,
                OTHER_CURSOR
            ]

            assert h.feed.maximum_active == 1

            assert h.client.maximum_receivers == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_coordinator_integration_periodic_sync(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch,
            sync_interval=0.1
        ) as h:

            await h.feed.expect(CURSOR)

            h.feed.release(
                0,
                NEXT_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 1

            # No WebSocket notification is emitted.
            await h.feed.expect(
                NEXT_CURSOR
            )

            await verify_checkpoint(
                h,
                NEXT_CURSOR,
                revision_increment=1
            )

            assert await read_cache(
                h.storage,
                h.account_id
            ) == h.old

            h.feed.release(
                1,
                OTHER_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 1

            await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            await verify_cache(h, 20)

            assert h.feed.maximum_active == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_coordinator_integration_reconnect_during_sync(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            await h.feed.expect(CURSOR)

            assert h.supervisor.connection_generation == 1

            h.client.receiver_results.put_nowait(
                remote_close(1006)
            )

            assert await wait(
                h.sleep.delays.get()
            ) == 1.0

            assert not h.supervisor.is_connected

            assert h.feed.active == 1

            assert h.feed.requests == [
                CURSOR
            ]

            h.sleep.release()

            assert await wait(
                h.client.receivers_started.get()
            ) == 2

            assert h.supervisor.connection_generation == 2

            assert h.supervisor.retry_attempts == 1

            h.client.notify()

            h.feed.release(
                1,
                NEXT_CURSOR
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            await verify_checkpoint(
                h,
                NEXT_CURSOR,
                revision_increment=1
            )

            assert h.confirmed.empty()

            assert h.supervisor.retry_attempts == 1

            h.feed.release(
                1,
                OTHER_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 2

            assert h.supervisor.retry_attempts == 0

            await verify_checkpoint(
                h,
                OTHER_CURSOR,
                revision_increment=2
            )

            await verify_cache(h, 20)

            assert h.feed.requests == [
                CURSOR,
                NEXT_CURSOR
            ]

            assert h.feed.maximum_active == 1

            assert h.client.maximum_receivers == 1

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status_code",
    [401, 403, 429, 503]
)
def test_coordinator_integration_rest_failure_preserves_cursor(
    tmp_path,
    monkeypatch,
    status_code
):

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            await h.feed.expect(CURSOR)

            h.feed.release(
                2,
                NEXT_CURSOR,
                has_more=True
            )

            await h.feed.expect(
                NEXT_CURSOR
            )

            committed = await verify_checkpoint(
                h,
                NEXT_CURSOR,
                revision_increment=1
            )

            await verify_cache(h, 10)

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

            await verify_cache(h, 10)

            assert h.confirmed.empty()

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            assert h.feed.active == 0

            assert h.supervisor.is_connected

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_coordinator_integration_cancel_preserves_cursor(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            await h.feed.expect(CURSOR)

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
            ) == h.previous

            assert await read_cache(
                h.storage,
                h.account_id
            ) == h.old

            assert h.confirmed.empty()

            assert h.feed.active == 0

            assert not h.coordinator.running

            assert not h.coordinator.synchronizing

            assert h.supervisor.is_connected

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_coordinator_integration_rejects_mismatched_session(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch,
            mismatched_session=True
        ) as h:

            with pytest.raises(AuthStateError):

                await wait(
                    h.coordinator_task
                )

            assert h.feed.requests == []

            assert h.confirmed.empty()

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == h.previous

            assert await read_cache(
                h.storage,
                h.account_id
            ) == h.old

            assert not h.coordinator.running

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_coordinator_integration_missing_cursor(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with integration_case(
            tmp_path,
            monkeypatch,
            seed_cache=False
        ) as h:

            with pytest.raises(
                SyncStateError,
                match="Initial synchronization required"
            ):

                await wait(
                    h.coordinator_task
                )

            assert h.feed.requests == []

            assert h.confirmed.empty()

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == h.previous

            assert h.previous.cursor is None

            assert not h.coordinator.running

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_coordinator_integration_clean_shutdown(
    tmp_path,
    monkeypatch
):

    async def scenario():

        original_tasks = set(
            asyncio.all_tasks()
        )

        async with integration_case(
            tmp_path,
            monkeypatch
        ) as h:

            await h.feed.expect(CURSOR)

            h.feed.release(
                1,
                NEXT_CURSOR
            )

            assert await wait(
                h.confirmed.get()
            ) == 1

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

            await verify_checkpoint(
                h,
                NEXT_CURSOR,
                revision_increment=1
            )

            await verify_cache(h, 10)

            await assert_integrity(
                h.storage
            )

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())
