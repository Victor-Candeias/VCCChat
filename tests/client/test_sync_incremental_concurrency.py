"""Concurrency tests for incremental synchronization."""

import asyncio

import httpx
import pytest

from Client.rest import RestClient

from Client.storage import (
    LocalStorage,
    CursorConflictError
)

from Client.sync import SyncEngine

from tests.client.test_sync import (
    engine_login,
    engine_transport
)

from tests.client.test_sync_affected import (
    entity_id,
    event
)

from tests.client.test_sync_reconciliation import (
    make_config,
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

from tests.client.test_sync_incremental_engine import (
    FINAL_CURSOR
)


TIMEOUT = 15

CHECKPOINT_PATH = "/api/v1/sync/checkpoint"

CONVERSATIONS_PATH = "/api/v1/sync/conversations"


async def wait_event(value):

    await asyncio.wait_for(
        value.wait(),
        timeout=TIMEOUT
    )


async def cleanup_tasks(*tasks):

    active = [
        task
        for task in tasks
        if task is not None
    ]

    for task in active:

        if not task.done():

            task.cancel()

    if active:

        await asyncio.gather(
            *active,
            return_exceptions=True
        )


async def assert_integrity(storage):

    async with storage.connection() as db:

        async with db.execute(
            "PRAGMA integrity_check"
        ) as cursor:

            rows = await cursor.fetchall()

            assert [
                row[0] for row in rows
            ] == ["ok"]

        async with db.execute(
            "PRAGMA foreign_key_check"
        ) as cursor:

            assert await cursor.fetchall() == []


@pytest.mark.parametrize(
    "mode",
    [
        "same-engine",
        "shared-auth",
        "single-page",
        "full-sync"
    ]
)
def test_incremental_shared_session_serialization(
    tmp_path,
    mode
):

    async def run():

        first_started = asyncio.Event()

        first_release = asyncio.Event()

        final_started = asyncio.Event()

        final_release = asyncio.Event()

        second_attempting = asyncio.Event()

        requests = []

        feed_cursors = []

        config = make_config(
            tmp_path,
            page_size=2
        )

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

                    assert len(feed_cursors) == 1

                    first_started.set()

                    await first_release.wait()

                    return httpx.Response(
                        200,
                        json=feed_payload(
                            [
                                event(1),
                                event(1, "message.read")
                            ],
                            next_cursor=NEXT_CURSOR,
                            has_more=True
                        )
                    )

                if cursor == NEXT_CURSOR:

                    assert len(feed_cursors) == 2

                    final_started.set()

                    await final_release.wait()

                    return httpx.Response(
                        200,
                        json=feed_payload(
                            [],
                            next_cursor=OTHER_CURSOR
                        )
                    )

                if cursor == OTHER_CURSOR:

                    assert mode != "full-sync"

                    assert len(feed_cursors) == 3

                    return httpx.Response(
                        200,
                        json=feed_payload(
                            [],
                            next_cursor=FINAL_CURSOR
                        )
                    )

                pytest.fail("Unexpected feed cursor")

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
                        snapshot_message(1, 10)
                    ])
                )

            if path == CHECKPOINT_PATH:

                assert mode == "full-sync"

                assert final_release.is_set()

                return httpx.Response(
                    200,
                    json={
                        "cursor": FINAL_CURSOR
                    }
                )

            if path == CONVERSATIONS_PATH:

                assert mode == "full-sync"

                return httpx.Response(
                    200,
                    json=message_page([])
                )

            pytest.fail("Unexpected REST path")

        transport = httpx.MockTransport(
            engine_transport(handler)
        )

        async with RestClient(
            config,
            transport=transport
        ) as rest:

            auth, session = await engine_login(rest)

            storage = LocalStorage(config)

            account_id = session.account_id

            first_engine = SyncEngine(
                rest,
                auth
            )

            second_engine = (
                first_engine
                if mode == "same-engine"
                else SyncEngine(rest, auth)
            )

            first_task = None

            second_task = None

            async def second_operation():

                second_attempting.set()

                if mode == "full-sync":

                    return await second_engine.full_sync()

                if mode == "single-page":

                    result = (
                        await second_engine.incremental_sync_page()
                    )

                    assert result.has_more is False

                    return result.checkpoint

                return await second_engine.incremental_sync()

            try:

                old, previous = await seed(
                    storage,
                    account_id
                )

                first_task = asyncio.create_task(
                    first_engine.incremental_sync()
                )

                await wait_event(first_started)

                second_task = asyncio.create_task(
                    second_operation()
                )

                await wait_event(second_attempting)

                assert not first_task.done()

                assert not second_task.done()

                assert requests == [CHANGES_PATH]

                assert await storage.get_checkpoint(
                    account_id
                ) == previous

                first_release.set()

                await wait_event(final_started)

                # The first page has committed, but the
                # authenticated session must remain locked.

                assert not first_task.done()

                assert not second_task.done()

                assert feed_cursors == [
                    CURSOR,
                    NEXT_CURSOR
                ]

                assert requests == [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1),
                    CHANGES_PATH
                ]

                intermediate = (
                    await storage.get_checkpoint(
                        account_id
                    )
                )

                assert intermediate.cursor == NEXT_CURSOR

                assert intermediate.revision == (
                    previous.revision + 1
                )

                assert await read_cache(
                    storage,
                    account_id
                ) == [
                    snapshot(1, 10),
                    old[1],
                    old[2]
                ]

                final_release.set()

                first_result = await asyncio.wait_for(
                    first_task,
                    timeout=TIMEOUT
                )

                second_result = await asyncio.wait_for(
                    second_task,
                    timeout=TIMEOUT
                )

                assert first_result.cursor == (
                    OTHER_CURSOR
                )

                assert first_result.revision == (
                    previous.revision + 2
                )

                assert second_result.cursor == (
                    FINAL_CURSOR
                )

                assert second_result.revision == (
                    previous.revision + 3
                )

                assert await storage.get_checkpoint(
                    account_id
                ) == second_result

                if mode == "full-sync":

                    assert await read_cache(
                        storage,
                        account_id
                    ) == []

                    assert feed_cursors == [
                        CURSOR,
                        NEXT_CURSOR
                    ]

                    assert requests[-2:] == [
                        CHECKPOINT_PATH,
                        CONVERSATIONS_PATH
                    ]

                else:

                    assert await read_cache(
                        storage,
                        account_id
                    ) == [
                        snapshot(1, 10),
                        old[1],
                        old[2]
                    ]

                    assert feed_cursors == [
                        CURSOR,
                        NEXT_CURSOR,
                        OTHER_CURSOR
                    ]

                await assert_integrity(storage)

            finally:

                await cleanup_tasks(
                    first_task,
                    second_task
                )

                await auth.logout()

    asyncio.run(run())


@pytest.mark.parametrize(
    "committed_cursor",
    [OTHER_CURSOR, CURSOR],
    ids=[
        "changed-cursor",
        "same-cursor-new-revision"
    ]
)
def test_incremental_independent_session_conflict(
    tmp_path,
    committed_cursor
):

    async def run():

        first_started = asyncio.Event()

        first_release = asyncio.Event()

        requests = []

        config = make_config(
            tmp_path,
            page_size=2
        )

        async def handler(request):

            path = request.url.path

            requests.append(path)

            if path == CHANGES_PATH:

                assert dict(request.url.params) == {
                    "cursor": CURSOR,
                    "limit": "2"
                }

                feed_count = requests.count(
                    CHANGES_PATH
                )

                if feed_count == 1:

                    first_started.set()

                    await first_release.wait()

                    return httpx.Response(
                        200,
                        json=feed_payload(
                            [event(1)],
                            next_cursor=NEXT_CURSOR
                        )
                    )

                if feed_count == 2:

                    return httpx.Response(
                        200,
                        json=feed_payload(
                            [],
                            next_cursor=committed_cursor
                        )
                    )

                pytest.fail("Unexpected feed request")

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
                        snapshot_message(1, 999)
                    ])
                )

            pytest.fail("Unexpected REST path")

        transport = httpx.MockTransport(
            engine_transport(handler)
        )

        async with RestClient(
            config,
            transport=transport
        ) as rest:

            auth_a, session_a = await engine_login(rest)

            auth_b = None

            first_task = None

            try:

                auth_b, session_b = (
                    await engine_login(rest)
                )

                assert auth_a is not auth_b

                assert session_a.account_id == (
                    session_b.account_id
                )

                account_id = session_a.account_id

                storage = LocalStorage(config)

                old, previous = await seed(
                    storage,
                    account_id
                )

                engine_a = SyncEngine(
                    rest,
                    auth_a
                )

                engine_b = SyncEngine(
                    rest,
                    auth_b
                )

                first_task = asyncio.create_task(
                    engine_a.incremental_sync()
                )

                await wait_event(first_started)

                winner = await asyncio.wait_for(
                    engine_b.incremental_sync(),
                    timeout=TIMEOUT
                )

                assert winner.cursor == (
                    committed_cursor
                )

                assert winner.revision == (
                    previous.revision + 1
                )

                assert not first_task.done()

                first_release.set()

                with pytest.raises(CursorConflictError):

                    await asyncio.wait_for(
                        first_task,
                        timeout=TIMEOUT
                    )

                assert await storage.get_checkpoint(
                    account_id
                ) == winner

                assert await read_cache(
                    storage,
                    account_id
                ) == old

                assert requests == [
                    CHANGES_PATH,
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1)
                ]

                await assert_integrity(storage)

            finally:

                await cleanup_tasks(first_task)

                try:

                    if auth_b is not None:

                        await auth_b.logout()

                finally:

                    await auth_a.logout()

    asyncio.run(run())
