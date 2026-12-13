"""Cancellation and recovery tests for incremental synchronization."""

import asyncio

import httpx
import pytest

from Client.storage import LocalStorage

from Client.sync import SyncEngine

from tests.client.test_sync_affected import (
    entity_id,
    event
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
    feed_payload,
    read_cache,
    seed,
    snapshot
)

from tests.client.test_sync_incremental_concurrency import (
    TIMEOUT,
    wait_event,
    cleanup_tasks,
    assert_integrity
)

from tests.client.test_sync_incremental_session import (
    session_environment
)


@pytest.mark.parametrize(
    "phase",
    [
        "feed",
        "conversation",
        "messages",
        "before-commit",
        "after-commit",
        "second-page"
    ]
)
def test_incremental_recovery_cancellation(
    tmp_path,
    monkeypatch,
    phase
):

    async def run():

        interrupted = asyncio.Event()

        retrying = False

        requests = []

        feed_cursors = []

        async def pause():

            interrupted.set()

            await asyncio.Event().wait()

        async def handler(request):

            assert request.method == "GET"

            path = request.url.path

            requests.append(path)

            if path == CHANGES_PATH:

                params = dict(
                    request.url.params
                )

                assert params["limit"] == "2"

                cursor = params["cursor"]

                feed_cursors.append(cursor)

                if cursor == CURSOR:

                    if (
                        phase == "feed"
                        and not retrying
                    ):

                        await pause()

                    items = [event(1)]

                    has_more = (
                        phase == "second-page"
                        and not retrying
                    )

                    if has_more:

                        items.append(
                            event(1, "message.read")
                        )

                    return httpx.Response(
                        200,
                        json=feed_payload(
                            items,
                            next_cursor=NEXT_CURSOR,
                            has_more=has_more
                        )
                    )

                if cursor == NEXT_CURSOR:

                    if not retrying:

                        assert phase == "second-page"

                        await pause()

                    return httpx.Response(
                        200,
                        json=feed_payload(
                            [],
                            next_cursor=OTHER_CURSOR
                        )
                    )

                pytest.fail("Unexpected feed cursor")

            if path == conversation_path(1):

                if (
                    phase == "conversation"
                    and not retrying
                ):

                    await pause()

                return httpx.Response(
                    200,
                    json=conversation_payload(
                        entity_id(1)
                    )
                )

            if path == messages_path(1):

                if (
                    phase == "messages"
                    and not retrying
                ):

                    await pause()

                return httpx.Response(
                    200,
                    json=message_page([
                        snapshot_message(1, 10)
                    ])
                )

            pytest.fail("Unexpected REST path")

        async with session_environment(
            tmp_path,
            handler
        ) as (
            engine,
            auth,
            session,
            storage,
            rest
        ):

            account_id = session.account_id

            old, previous = await seed(
                storage,
                account_id
            )

            expected_updated_cache = [
                snapshot(1, 10),
                old[1],
                old[2]
            ]

            original_cas = (
                LocalStorage._compare_and_set_cursor_on_connection
            )

            original_apply = (
                LocalStorage.apply_incremental_page
            )

            async def pause_before_commit(
                self,
                *args,
                **kwargs
            ):

                result = await original_cas(
                    self,
                    *args,
                    **kwargs
                )

                await pause()

                return result

            async def pause_after_commit(
                self,
                *args,
                **kwargs
            ):

                result = await original_apply(
                    self,
                    *args,
                    **kwargs
                )

                await pause()

                return result

            task = None

            with monkeypatch.context() as patch:

                if phase == "before-commit":

                    patch.setattr(
                        LocalStorage,
                        "_compare_and_set_cursor_on_connection",
                        pause_before_commit
                    )

                if phase == "after-commit":

                    patch.setattr(
                        LocalStorage,
                        "apply_incremental_page",
                        pause_after_commit
                    )

                try:

                    task = asyncio.create_task(
                        engine.incremental_sync()
                    )

                    await wait_event(
                        interrupted
                    )

                    assert not task.done()

                    task.cancel()

                    with pytest.raises(
                        asyncio.CancelledError
                    ):

                        await asyncio.wait_for(
                            task,
                            timeout=TIMEOUT
                        )

                finally:

                    await cleanup_tasks(task)

            committed = phase in {
                "after-commit",
                "second-page"
            }

            # Reopen the local storage after cancellation.

            reopened_storage = LocalStorage(
                rest.config
            )

            await reopened_storage.initialize()

            current = (
                await reopened_storage.get_checkpoint(
                    account_id
                )
            )

            if committed:

                assert current.cursor == NEXT_CURSOR

                assert current.revision == (
                    previous.revision + 1
                )

                assert await read_cache(
                    reopened_storage,
                    account_id
                ) == expected_updated_cache

            else:

                assert current == previous

                assert await read_cache(
                    reopened_storage,
                    account_id
                ) == old

            await assert_integrity(
                reopened_storage
            )

            assert auth.session is session

            expected_requests = {
                "feed": [
                    CHANGES_PATH
                ],
                "conversation": [
                    CHANGES_PATH,
                    conversation_path(1)
                ],
                "messages": [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1)
                ],
                "before-commit": [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1)
                ],
                "after-commit": [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1)
                ],
                "second-page": [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1),
                    CHANGES_PATH
                ]
            }[phase]

            assert requests == expected_requests

            # Recover using a new synchronization engine.

            retrying = True

            recovered_engine = SyncEngine(
                rest,
                auth
            )

            recovered = await asyncio.wait_for(
                recovered_engine.incremental_sync(),
                timeout=TIMEOUT
            )

            assert recovered.cursor == (
                OTHER_CURSOR
                if committed
                else NEXT_CURSOR
            )

            assert recovered.revision == (
                previous.revision
                + (2 if committed else 1)
            )

            assert await reopened_storage.get_checkpoint(
                account_id
            ) == recovered

            assert await read_cache(
                reopened_storage,
                account_id
            ) == expected_updated_cache

            assert feed_cursors[-1] == (
                NEXT_CURSOR
                if committed
                else CURSOR
            )

            assert len(feed_cursors) == (
                3 if phase == "second-page" else 2
            )

            expected_retry_requests = (
                [CHANGES_PATH]
                if committed
                else [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1)
                ]
            )

            assert requests == (
                expected_requests
                + expected_retry_requests
            )

            await assert_integrity(
                reopened_storage
            )

    asyncio.run(run())


def test_incremental_recovery_cancel_waiting_operation(
    tmp_path
):

    async def run():

        active_started = asyncio.Event()

        active_release = asyncio.Event()

        waiting_started = asyncio.Event()

        feed_cursors = []

        async def handler(request):

            assert request.method == "GET"

            assert request.url.path == CHANGES_PATH

            params = dict(
                request.url.params
            )

            assert params["limit"] == "2"

            cursor = params["cursor"]

            feed_cursors.append(cursor)

            if len(feed_cursors) == 1:

                assert cursor == CURSOR

                active_started.set()

                await active_release.wait()

                return httpx.Response(
                    200,
                    json=feed_payload(
                        [],
                        next_cursor=NEXT_CURSOR
                    )
                )

            assert len(feed_cursors) == 2

            assert cursor == NEXT_CURSOR

            return httpx.Response(
                200,
                json=feed_payload(
                    [],
                    next_cursor=OTHER_CURSOR
                )
            )

        async with session_environment(
            tmp_path,
            handler
        ) as (
            engine,
            auth,
            session,
            storage,
            rest
        ):

            account_id = session.account_id

            old, previous = await seed(
                storage,
                account_id
            )

            waiting_engine = SyncEngine(
                rest,
                auth
            )

            active_task = None

            waiting_task = None

            async def waiting_operation():

                waiting_started.set()

                return await waiting_engine.incremental_sync()

            try:

                active_task = asyncio.create_task(
                    engine.incremental_sync()
                )

                await wait_event(
                    active_started
                )

                waiting_task = asyncio.create_task(
                    waiting_operation()
                )

                await wait_event(
                    waiting_started
                )

                assert not active_task.done()

                assert not waiting_task.done()

                waiting_task.cancel()

                with pytest.raises(
                    asyncio.CancelledError
                ):

                    await asyncio.wait_for(
                        waiting_task,
                        timeout=TIMEOUT
                    )

                assert not active_task.done()

                assert feed_cursors == [
                    CURSOR
                ]

                assert await storage.get_checkpoint(
                    account_id
                ) == previous

                active_release.set()

                first_result = await asyncio.wait_for(
                    active_task,
                    timeout=TIMEOUT
                )

                assert first_result.cursor == (
                    NEXT_CURSOR
                )

                assert first_result.revision == (
                    previous.revision + 1
                )

                # The cancelled waiter must not prevent
                # subsequent operations from acquiring
                # the authenticated session lock.

                second_result = await asyncio.wait_for(
                    waiting_engine.incremental_sync(),
                    timeout=TIMEOUT
                )

                assert second_result.cursor == (
                    OTHER_CURSOR
                )

                assert second_result.revision == (
                    previous.revision + 2
                )

                assert await storage.get_checkpoint(
                    account_id
                ) == second_result

                assert await read_cache(
                    storage,
                    account_id
                ) == old

                assert feed_cursors == [
                    CURSOR,
                    NEXT_CURSOR
                ]

                await assert_integrity(
                    storage
                )

            finally:

                active_release.set()

                await cleanup_tasks(
                    active_task,
                    waiting_task
                )

    asyncio.run(run())
