"""Atomic persistence tests for incremental synchronization."""

import asyncio

from contextlib import asynccontextmanager

import httpx
import pytest

from Client.auth import AuthClient, AuthStateError

from Client.rest import (
    RestClient,
    RestHTTPError,
    RestProtocolError
)

from Client.storage import (
    LocalStorage,
    CursorConflictError
)

from Client.sync import (
    SyncEngine,
    SyncStateError,
    IncrementalPageResult
)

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


CURSOR = "A" * 71

NEXT_CURSOR = "B" * 71

OTHER_CURSOR = "C" * 71

CHANGES_PATH = "/api/v1/sync/changes"


def feed_payload(
    items,
    *,
    next_cursor=NEXT_CURSOR,
    has_more=False
):

    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more
    }


def snapshot(number, message_number=None):

    if message_number is None:

        message_number = number

    return {
        "conversation": conversation_payload(
            entity_id(number)
        ),
        "messages": [
            snapshot_message(
                number,
                message_number
            )
        ]
    }


async def seed(storage, account_id):

    snapshots = [
        snapshot(1),
        snapshot(2),
        snapshot(3)
    ]

    initial = await storage.get_checkpoint(
        account_id
    )

    checkpoint = await storage.apply_full_snapshot(
        account_id,
        expected=initial,
        checkpoint_cursor=CURSOR,
        snapshots=snapshots
    )

    return snapshots, checkpoint


async def read_cache(storage, account_id):

    conversations = await storage.list_conversations(
        account_id
    )

    return [
        {
            "conversation": conversation,
            "messages": await storage.list_messages(
                account_id,
                conversation["id"]
            )
        }
        for conversation in conversations
    ]


@asynccontextmanager
async def environment(tmp_path, handler):

    config = make_config(
        tmp_path,
        page_size=2
    )

    transport = httpx.MockTransport(
        engine_transport(handler)
    )

    async with RestClient(
        config,
        transport=transport
    ) as rest:

        auth, session = await engine_login(rest)

        storage = LocalStorage(config)

        try:

            yield (
                SyncEngine(rest, auth),
                storage,
                session.account_id
            )

        finally:

            await auth.logout()


def assert_feed_request(request):

    assert request.method == "GET"

    assert request.url.path == CHANGES_PATH

    assert dict(request.url.params) == {
        "cursor": CURSOR,
        "limit": "2"
    }


def test_incremental_atomic_mixed_page(tmp_path):

    requests = []

    async def handler(request):

        path = request.url.path

        requests.append(path)

        if path == CHANGES_PATH:

            assert_feed_request(request)

            return httpx.Response(
                200,
                json=feed_payload(
                    [
                        event(1),
                        event(
                            2,
                            "conversation.member_removed"
                        )
                    ],
                    has_more=True
                )
            )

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

        if path == conversation_path(2):

            return httpx.Response(404)

        pytest.fail("Unexpected REST path")

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            result = await engine.incremental_sync_page()

            assert isinstance(
                result,
                IncrementalPageResult
            )

            assert result.has_more is True

            assert result.checkpoint.cursor == NEXT_CURSOR

            assert result.checkpoint.revision == (
                previous.revision + 1
            )

            assert await storage.get_checkpoint(
                account_id
            ) == result.checkpoint

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(1, 10),
                old[2]
            ]

            assert await storage.get_conversation(
                account_id,
                entity_id(2)
            ) is None

            assert await storage.list_messages(
                account_id,
                entity_id(2)
            ) == []

            assert NEXT_CURSOR not in repr(result)

    asyncio.run(run())

    assert requests == [
        CHANGES_PATH,
        conversation_path(1),
        messages_path(1),
        conversation_path(2)
    ]


@pytest.mark.parametrize(
    "next_cursor",
    [CURSOR, NEXT_CURSOR],
    ids=["identical-cursor", "different-cursor"]
)
def test_incremental_atomic_empty_page(
    tmp_path,
    next_cursor
):

    requests = []

    async def handler(request):

        assert_feed_request(request)

        requests.append(request.url.path)

        return httpx.Response(
            200,
            json=feed_payload(
                [],
                next_cursor=next_cursor
            )
        )

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            result = await engine.incremental_sync_page()

            assert result.has_more is False

            assert result.checkpoint.cursor == next_cursor

            assert result.checkpoint.revision == (
                previous.revision + 1
            )

            assert await storage.get_checkpoint(
                account_id
            ) == result.checkpoint

            assert await read_cache(
                storage, account_id
            ) == old

    asyncio.run(run())

    assert requests == [CHANGES_PATH]


def test_incremental_atomic_requires_initial_sync(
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

                await engine.incremental_sync_page()

            assert await storage.get_checkpoint(
                account_id
            ) == previous

    asyncio.run(run())


@pytest.mark.parametrize(
    "status_code",
    [400, 401, 410, 503]
)
def test_incremental_atomic_feed_error(
    tmp_path,
    status_code
):

    async def handler(request):

        assert_feed_request(request)

        return httpx.Response(status_code)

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

                await engine.incremental_sync_page()

            assert error.value.status_code == status_code

            assert await storage.get_checkpoint(
                account_id
            ) == previous

            assert await read_cache(
                storage, account_id
            ) == old

    asyncio.run(run())


def test_incremental_atomic_later_error(
    tmp_path
):

    async def handler(request):

        path = request.url.path

        if path == CHANGES_PATH:

            assert_feed_request(request)

            return httpx.Response(
                200,
                json=feed_payload([
                    event(1),
                    event(2)
                ])
            )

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

        if path == conversation_path(2):

            return httpx.Response(503)

        pytest.fail("Unexpected REST path")

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            with pytest.raises(RestHTTPError):

                await engine.incremental_sync_page()

            assert await storage.get_checkpoint(
                account_id
            ) == previous

            assert await read_cache(
                storage, account_id
            ) == old

    asyncio.run(run())


def test_incremental_atomic_cursor_conflict(
    tmp_path
):

    state = {}

    async def handler(request):

        assert_feed_request(request)

        storage = state["storage"]

        state["latest"] = (
            await storage.apply_incremental_page(
                state["account_id"],
                expected=state["previous"],
                next_cursor=OTHER_CURSOR,
                snapshots=[],
                removed_conversation_ids=[]
            )
        )

        return httpx.Response(
            200,
            json=feed_payload([])
        )

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            state.update({
                "storage": storage,
                "account_id": account_id,
                "previous": previous
            })

            with pytest.raises(CursorConflictError):

                await engine.incremental_sync_page()

            assert await storage.get_checkpoint(
                account_id
            ) == state["latest"]

            assert state["latest"].cursor == OTHER_CURSOR

            assert await read_cache(
                storage, account_id
            ) == old

    asyncio.run(run())


def test_incremental_atomic_rollback(
    tmp_path,
    monkeypatch
):

    async def handler(request):

        path = request.url.path

        if path == CHANGES_PATH:

            assert_feed_request(request)

            return httpx.Response(
                200,
                json=feed_payload([
                    event(1),
                    event(
                        2,
                        "conversation.member_removed"
                    )
                ])
            )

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

        if path == conversation_path(2):

            return httpx.Response(404)

        pytest.fail("Unexpected REST path")

    async def run():

        async with environment(
            tmp_path, handler
        ) as (engine, storage, account_id):

            old, previous = await seed(
                storage, account_id
            )

            original = (
                LocalStorage._compare_and_set_cursor_on_connection
            )

            async def fail_after_update(
                self,
                *args,
                **kwargs
            ):

                await original(
                    self,
                    *args,
                    **kwargs
                )

                raise RuntimeError(
                    "Simulated failure before COMMIT"
                )

            with monkeypatch.context() as patch:

                patch.setattr(
                    LocalStorage,
                    "_compare_and_set_cursor_on_connection",
                    fail_after_update
                )

                with pytest.raises(
                    RuntimeError,
                    match="Simulated failure before COMMIT"
                ):

                    await engine.incremental_sync_page()

            assert await storage.get_checkpoint(
                account_id
            ) == previous

            assert await read_cache(
                storage, account_id
            ) == old

            result = await engine.incremental_sync_page()

            assert result.checkpoint.cursor == NEXT_CURSOR

            assert result.checkpoint.revision == (
                previous.revision + 1
            )

            assert await read_cache(
                storage, account_id
            ) == [
                snapshot(1, 10),
                old[2]
            ]

    asyncio.run(run())


@pytest.mark.parametrize(
    "has_more",
    [False, True],
    ids=["final", "continuation"]
)
def test_incremental_atomic_repeated_nonempty_cursor(
    tmp_path,
    has_more
):

    requests = []

    async def handler(request):

        assert_feed_request(request)

        requests.append(request.url.path)

        items = [event(1)]

        if has_more:

            items.append(event(2))

        return httpx.Response(
            200,
            json=feed_payload(
                items,
                next_cursor=CURSOR,
                has_more=has_more
            )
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
                match="repeated its input cursor"
            ):

                await engine.incremental_sync_page()

            assert await storage.get_checkpoint(
                account_id
            ) == previous

            assert await read_cache(
                storage, account_id
            ) == old

    asyncio.run(run())

    assert requests == [CHANGES_PATH]


def test_incremental_atomic_requires_session(
    tmp_path
):

    def handler(request):

        pytest.fail("Unexpected REST request")

    async def run():

        config = make_config(tmp_path)

        async with RestClient(
            config,
            transport=httpx.MockTransport(handler)
        ) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            engine = SyncEngine(rest, auth)

            with pytest.raises(AuthStateError):

                await engine.incremental_sync_page()

    asyncio.run(run())
