"""Incremental page reconciliation tests."""

import asyncio

from dataclasses import FrozenInstanceError, replace

import httpx
import pytest

from Client.rest import (
    RestHTTPError,
    RestProtocolError,
    RestClient
)

from Client.sync import (
    ReconciledPage,
    SyncClient
)

from tests.client.test_sync_affected import (
    CURSOR,
    entity_id,
    event,
    page
)

from tests.client.test_sync_reconciliation import (
    ACCESS_TOKEN,
    make_config,
    conversation_payload
)

from tests.client.test_sync_conversation_snapshot import (
    message_item,
    message_page
)


def create_rest(tmp_path, handler):

    return RestClient(
        make_config(tmp_path),
        transport=httpx.MockTransport(handler)
    )


def conversation_path(number):

    return (
        f"/api/v1/conversations/{entity_id(number)}"
    )


def messages_path(number):

    return (
        f"/api/v1/sync/conversations/"
        f"{entity_id(number)}/messages"
    )


def snapshot_message(
    conversation_number,
    message_number,
    *,
    status_number=None
):

    item = message_item(
        message_number,
        status_number=status_number
    )

    item["message"]["conversation_id"] = (
        entity_id(conversation_number)
    )

    return item


def assert_request(request):

    assert request.method == "GET"

    assert request.headers["Authorization"] == (
        f"Bearer {ACCESS_TOKEN}"
    )


async def reconcile(rest, changes):

    return await SyncClient(rest).reconcile_page(
        page=changes,
        access_token=ACCESS_TOKEN
    )


@pytest.mark.parametrize(
    "next_cursor",
    [CURSOR, "B" * 71],
    ids=["same-cursor", "different-cursor"]
)
def test_reconciled_empty_page(
    tmp_path,
    next_cursor
):

    changes = replace(
        page([]),
        next_cursor=next_cursor
    )

    def handler(request):

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(
            tmp_path, handler
        ) as rest:

            result = await reconcile(
                rest, changes
            )

            assert isinstance(
                result, ReconciledPage
            )

            assert result.snapshots == []

            assert result.removed_conversation_ids == []

            assert result.next_cursor == next_cursor

            assert result.has_more is False

    asyncio.run(run())


@pytest.mark.parametrize(
    "removal_phase",
    ["conversation", "messages"]
)
def test_reconciled_mixed_page(
    tmp_path,
    removal_phase
):

    changes = page(
        [
            event(9, "conversation.member_removed"),
            event(2, "message.created"),
            event(9, "conversation.member_added"),
            event(1, "message.read")
        ],
        has_more=True,
        limit=4
    )

    requests = []

    expected = [
        {
            "conversation": conversation_payload(
                entity_id(number)
            ),
            "messages": [
                snapshot_message(number, number)
            ]
        }
        for number in (9, 1)
    ]

    def handler(request):

        assert_request(request)

        path = request.url.path

        requests.append(path)

        for number in (9, 2, 1):

            if path == conversation_path(number):

                if (
                    number == 2
                    and removal_phase == "conversation"
                ):

                    return httpx.Response(404)

                return httpx.Response(
                    200,
                    json=conversation_payload(
                        entity_id(number)
                    )
                )

            if path == messages_path(number):

                if number == 2:

                    return httpx.Response(404)

                return httpx.Response(
                    200,
                    json=message_page([
                        snapshot_message(
                            number,
                            number
                        )
                    ])
                )

        pytest.fail("Unexpected REST path")

    async def run():

        async with create_rest(
            tmp_path, handler
        ) as rest:

            result = await reconcile(
                rest, changes
            )

            assert result.snapshots == expected

            assert result.removed_conversation_ids == [
                entity_id(2)
            ]

            assert result.next_cursor == CURSOR

            assert result.has_more is True

            assert len(changes.items) == 4

    asyncio.run(run())

    expected_paths = [
        conversation_path(9),
        messages_path(9),
        conversation_path(2)
    ]

    if removal_phase == "messages":

        expected_paths.append(
            messages_path(2)
        )

    expected_paths.extend([
        conversation_path(1),
        messages_path(1)
    ])

    assert requests == expected_paths


def test_reconciled_all_removed(tmp_path):

    requests = []

    changes = page([
        event(3, "conversation.member_removed"),
        event(2, "conversation.member_removed"),
        event(3, "conversation.member_removed")
    ])

    def handler(request):

        assert_request(request)

        requests.append(
            request.url.path
        )

        return httpx.Response(404)

    async def run():

        async with create_rest(
            tmp_path, handler
        ) as rest:

            result = await reconcile(
                rest, changes
            )

            assert result.snapshots == []

            assert result.removed_conversation_ids == [
                entity_id(3),
                entity_id(2)
            ]

            assert result.next_cursor == CURSOR

    asyncio.run(run())

    assert requests == [
        conversation_path(3),
        conversation_path(2)
    ]


@pytest.mark.parametrize(
    "status_code",
    [401, 403, 429, 503]
)
def test_reconciled_later_error(
    tmp_path,
    status_code
):

    requests = []

    changes = page([
        event(1),
        event(2),
        event(3)
    ])

    def handler(request):

        assert_request(request)

        path = request.url.path

        requests.append(path)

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
                json=message_page([])
            )

        if path == conversation_path(2):

            return httpx.Response(
                status_code
            )

        pytest.fail("Unexpected REST path")

    async def run():

        async with create_rest(
            tmp_path, handler
        ) as rest:

            with pytest.raises(
                RestHTTPError
            ) as error:

                await reconcile(
                    rest, changes
                )

            assert error.value.status_code == (
                status_code
            )

    asyncio.run(run())

    assert requests == [
        conversation_path(1),
        messages_path(1),
        conversation_path(2)
    ]


@pytest.mark.parametrize(
    "duplicate",
    ["message", "status"]
)
def test_reconciled_duplicate_global_id(
    tmp_path,
    duplicate
):

    changes = page([
        event(1),
        event(2)
    ])

    def handler(request):

        assert_request(request)

        path = request.url.path

        for number in (1, 2):

            if path == conversation_path(number):

                return httpx.Response(
                    200,
                    json=conversation_payload(
                        entity_id(number)
                    )
                )

            if path == messages_path(number):

                item = snapshot_message(
                    number,
                    10 if duplicate == "message" else number,
                    status_number=(
                        5000
                        if duplicate == "status"
                        else 5000 + number
                    )
                )

                return httpx.Response(
                    200,
                    json=message_page([item])
                )

        pytest.fail("Unexpected REST path")

    async def run():

        async with create_rest(
            tmp_path, handler
        ) as rest:

            with pytest.raises(
                RestProtocolError,
                match=f"Duplicate {duplicate} ID"
            ):

                await reconcile(
                    rest, changes
                )

    asyncio.run(run())


def test_reconciled_cancellation(tmp_path):

    async def run():

        started = asyncio.Event()

        requests = []

        changes = page([
            event(1),
            event(2),
            event(3)
        ])

        async def handler(request):

            assert_request(request)

            path = request.url.path

            requests.append(path)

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
                    json=message_page([])
                )

            if path == conversation_path(2):

                started.set()

                await asyncio.Event().wait()

            pytest.fail("Unexpected REST path")

        async with create_rest(
            tmp_path, handler
        ) as rest:

            task = asyncio.create_task(
                reconcile(rest, changes)
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

                task.cancel()

                with pytest.raises(
                    asyncio.CancelledError
                ):

                    await asyncio.wait_for(
                        task,
                        timeout=5
                    )

            finally:

                if not task.done():

                    task.cancel()

                    await asyncio.gather(
                        task,
                        return_exceptions=True
                    )

        assert requests == [
            conversation_path(1),
            messages_path(1),
            conversation_path(2)
        ]

    asyncio.run(run())


def test_reconciled_requires_validated_page(
    tmp_path
):

    def handler(request):

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(
            tmp_path, handler
        ) as rest:

            with pytest.raises(
                TypeError,
                match="Validated incremental page required"
            ):

                await reconcile(
                    rest, {}
                )

    asyncio.run(run())


@pytest.mark.parametrize(
    "token",
    [None, "", 42, []]
)
def test_reconciled_requires_access_token(
    tmp_path,
    token
):

    def handler(request):

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(
            tmp_path, handler
        ) as rest:

            with pytest.raises(
                ValueError,
                match="Access token required"
            ):

                await SyncClient(rest).reconcile_page(
                    page=page([]),
                    access_token=token
                )

    asyncio.run(run())


def test_reconciled_sensitive_repr():

    result = ReconciledPage(
        next_cursor=CURSOR,
        has_more=False,
        snapshots=[
            {
                "conversation": conversation_payload(
                    entity_id(1)
                ),
                "messages": [
                    snapshot_message(1, 10)
                ]
            }
        ],
        removed_conversation_ids=[
            entity_id(2)
        ]
    )

    representation = repr(result)

    assert CURSOR not in representation

    assert entity_id(1) not in representation

    assert entity_id(2) not in representation

    assert "Message 10" not in representation

    with pytest.raises(FrozenInstanceError):

        result.has_more = True
