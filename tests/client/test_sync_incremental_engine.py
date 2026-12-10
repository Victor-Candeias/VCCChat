"""Multi-page incremental synchronization engine tests."""

import asyncio

import httpx
import pytest

from Client.auth import AuthClient, AuthStateError

from Client.rest import (
    RestClient,
    RestHTTPError,
    RestProtocolError
)

from Client.sync import (
    SyncEngine,
    SyncPageLimitError,
    SyncStateError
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
    environment,
    feed_payload,
    read_cache,
    seed,
    snapshot
)


FINAL_CURSOR = "D" * 71


def events(count):

    return [
        event(1)
        for _ in range(count)
    ]


def response(
    count,
    next_cursor,
    *,
    has_more=False
):

    return httpx.Response(
        200,
        json=feed_payload(
            events(count),
            next_cursor=next_cursor,
            has_more=has_more
        )
    )


def scripted_handler(
    steps,
    requests,
    paths
):

    async def handler(request):

        assert request.method == "GET"

        path = request.url.path

        paths.append(path)

        if path == CHANGES_PATH:

            index = len(requests)

            assert index < len(steps), (
                "Unexpected additional feed request"
            )

            expected_cursor, result = steps[index]

            assert dict(request.url.params) == {
                "cursor": expected_cursor,
                "limit": "2"
            }

            requests.append(expected_cursor)

            return result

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
                        len(requests) * 10
                    )
                ])
            )

        pytest.fail("Unexpected REST path")

    return handler


@pytest.mark.parametrize(
    "final_count",
    [0, 1, 2],
    ids=[
        "empty-final",
        "short-final",
        "full-final"
    ]
)
def test_incremental_engine_multiple_pages(
    tmp_path,
    final_count
):

    requests = []

    paths = []

    handler = scripted_handler(
        [
            (
                CURSOR,
                response(
                    2,
                    NEXT_CURSOR,
                    has_more=True
                )
            ),
            (
                NEXT_CURSOR,
                response(
                    2,
                    OTHER_CURSOR,
                    has_more=True
                )
            ),
            (
                OTHER_CURSOR,
                response(
                    final_count,
                    FINAL_CURSOR
                )
            )
        ],
        requests,
        paths
    )

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            result = await engine.incremental_sync(
                max_pages=3
            )

            assert result.cursor == FINAL_CURSOR

            assert result.revision == (
                previous.revision + 3
            )

            assert await storage.get_checkpoint(
                account_id
            ) == result

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(
                    1,
                    30 if final_count else 20
                ),
                old[1],
                old[2]
            ]

    asyncio.run(run())

    assert requests == [
        CURSOR,
        NEXT_CURSOR,
        OTHER_CURSOR
    ]

    assert paths.count(
        conversation_path(1)
    ) == (3 if final_count else 2)


@pytest.mark.parametrize(
    "next_cursor",
    [CURSOR, NEXT_CURSOR]
)
def test_incremental_engine_empty_page(
    tmp_path,
    next_cursor
):

    requests = []

    paths = []

    handler = scripted_handler(
        [
            (
                CURSOR,
                response(0, next_cursor)
            )
        ],
        requests,
        paths
    )

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            result = await engine.incremental_sync()

            assert result.cursor == next_cursor

            assert result.revision == (
                previous.revision + 1
            )

            assert await read_cache(
                storage, account_id
            ) == old

    asyncio.run(run())

    assert requests == [CURSOR]

    assert paths == [CHANGES_PATH]


def test_incremental_engine_failure_and_resume(
    tmp_path
):

    requests = []

    paths = []

    handler = scripted_handler(
        [
            (
                CURSOR,
                response(
                    2,
                    NEXT_CURSOR,
                    has_more=True
                )
            ),
            (
                NEXT_CURSOR,
                httpx.Response(503)
            ),
            (
                NEXT_CURSOR,
                response(1, OTHER_CURSOR)
            )
        ],
        requests,
        paths
    )

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            with pytest.raises(
                RestHTTPError
            ) as error:

                await engine.incremental_sync()

            assert error.value.status_code == 503

            confirmed = await storage.get_checkpoint(
                account_id
            )

            assert confirmed.cursor == NEXT_CURSOR

            assert confirmed.revision == (
                previous.revision + 1
            )

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(1, 10),
                old[1],
                old[2]
            ]

            result = await engine.incremental_sync()

            assert result.cursor == OTHER_CURSOR

            assert result.revision == (
                previous.revision + 2
            )

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(1, 30),
                old[1],
                old[2]
            ]

    asyncio.run(run())

    assert requests == [
        CURSOR,
        NEXT_CURSOR,
        NEXT_CURSOR
    ]


@pytest.mark.parametrize(
    "count,has_more",
    [
        (0, False),
        (1, False),
        (2, True)
    ],
    ids=[
        "empty-final",
        "nonempty-final",
        "continuation"
    ]
)
def test_incremental_engine_cursor_cycle(
    tmp_path,
    count,
    has_more
):

    requests = []

    paths = []

    handler = scripted_handler(
        [
            (
                CURSOR,
                response(
                    2,
                    NEXT_CURSOR,
                    has_more=True
                )
            ),
            (
                NEXT_CURSOR,
                response(
                    2,
                    OTHER_CURSOR,
                    has_more=True
                )
            ),
            (
                OTHER_CURSOR,
                response(
                    count,
                    CURSOR,
                    has_more=has_more
                )
            )
        ],
        requests,
        paths
    )

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            with pytest.raises(
                RestProtocolError,
                match="cursor cycle detected"
            ):

                await engine.incremental_sync()

            confirmed = await storage.get_checkpoint(
                account_id
            )

            assert confirmed.cursor == OTHER_CURSOR

            assert confirmed.revision == (
                previous.revision + 2
            )

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(1, 20),
                old[1],
                old[2]
            ]

    asyncio.run(run())

    assert requests == [
        CURSOR,
        NEXT_CURSOR,
        OTHER_CURSOR
    ]

    # The cyclic page must not be reconciled or committed.

    assert paths.count(
        conversation_path(1)
    ) == 2

    assert paths.count(
        messages_path(1)
    ) == 2


def test_incremental_engine_page_limit_and_resume(
    tmp_path
):

    requests = []

    paths = []

    handler = scripted_handler(
        [
            (
                CURSOR,
                response(
                    2,
                    NEXT_CURSOR,
                    has_more=True
                )
            ),
            (
                NEXT_CURSOR,
                response(1, OTHER_CURSOR)
            )
        ],
        requests,
        paths
    )

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            with pytest.raises(
                SyncPageLimitError,
                match="page limit reached"
            ):

                await engine.incremental_sync(
                    max_pages=1
                )

            confirmed = await storage.get_checkpoint(
                account_id
            )

            assert confirmed.cursor == NEXT_CURSOR

            assert confirmed.revision == (
                previous.revision + 1
            )

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(1, 10),
                old[1],
                old[2]
            ]

            assert requests == [CURSOR]

            result = await engine.incremental_sync(
                max_pages=1
            )

            assert result.cursor == OTHER_CURSOR

            assert result.revision == (
                previous.revision + 2
            )

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(1, 20),
                old[1],
                old[2]
            ]

    asyncio.run(run())

    assert requests == [
        CURSOR,
        NEXT_CURSOR
    ]


@pytest.mark.parametrize(
    "max_pages",
    [0, -1, True, 1.5, "2", None]
)
def test_incremental_engine_invalid_page_limit(
    tmp_path,
    max_pages
):

    def handler(request):

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with RestClient(
            make_config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            auth = AuthClient(rest)

            engine = SyncEngine(rest, auth)

            with pytest.raises(
                ValueError,
                match="Invalid incremental synchronization page limit"
            ):

                await engine.incremental_sync(
                    max_pages=max_pages
                )

    asyncio.run(run())


def test_incremental_engine_requires_initial_sync(
    tmp_path
):

    async def handler(request):

        pytest.fail("Unexpected synchronization request")

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            previous = await storage.get_checkpoint(
                account_id
            )

            assert previous.cursor is None

            with pytest.raises(
                SyncStateError,
                match="Initial synchronization required"
            ):

                await engine.incremental_sync()

            assert await storage.get_checkpoint(
                account_id
            ) == previous

    asyncio.run(run())


def test_incremental_engine_requires_session(
    tmp_path
):

    def handler(request):

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with RestClient(
            make_config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            engine = SyncEngine(rest, auth)

            with pytest.raises(AuthStateError):

                await engine.incremental_sync()

    asyncio.run(run())
