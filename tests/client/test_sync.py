import asyncio

from base64 import urlsafe_b64encode
from dataclasses import replace
from uuid import UUID

import httpx
import pytest

from Client.config import ClientConfig

from Client.auth import (
    AuthClient,
    AuthStateError
)

from Client.storage import (
    CursorConflictError,
    LocalStorage,
    SyncCheckpoint
)

from Client.rest import (
    RestClient,
    RestHTTPError,
    RestProtocolError,
    RestTimeoutError,
    RestTransportError
)

from Client.sync import (
    FullSnapshot,
    SyncClient,
    SyncEngine
)


ACCESS_TOKEN = "test-checkpoint-access-token"

CHECKPOINT = "Ab_-0123456789" * 5 + "A"


@pytest.fixture
def config(tmp_path):

    return ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "client_sync.db",
        test_mode=True
    )


def create_rest(config, handler):

    return RestClient(
        config,
        transport=httpx.MockTransport(handler)
    )


def test_get_checkpoint(config):

    calls = []

    async def handler(request):

        calls.append(request)

        assert request.method == "GET"

        assert request.url.path == (
            "/api/v1/sync/checkpoint"
        )

        assert request.url.host == "127.0.0.1"

        assert request.url.port == 8001

        assert not request.url.query

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        return httpx.Response(
            200,
            json={"cursor": CHECKPOINT}
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            result = await sync.get_checkpoint(
                access_token=ACCESS_TOKEN
            )

            assert result == CHECKPOINT

    asyncio.run(run())

    assert len(calls) == 1

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"cursor": None},
        {"cursor": "a" * 70},
        []
    ]
)
def test_invalid_checkpoint_response(config, payload):

    calls = []

    async def handler(request):

        calls.append(request)

        return httpx.Response(
            200,
            json=payload
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestProtocolError):

                await sync.get_checkpoint(
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())

    assert len(calls) == 1

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "status_code",
    [
        400,
        401,
        403,
        410,
        429,
        500,
        503
    ]
)
def test_checkpoint_http_errors(
    config,
    status_code
):

    calls = []

    async def handler(request):

        calls.append(request)

        return httpx.Response(
            status_code,
            json={
                "detail": "Server error"
            }
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await sync.get_checkpoint(
                    access_token=ACCESS_TOKEN
                )

            assert error.value.status_code == status_code

            assert ACCESS_TOKEN not in str(error.value)

    asyncio.run(run())

    assert len(calls) == 1

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "transport_error,expected_error",
    [
        (
            httpx.ReadTimeout,
            RestTimeoutError
        ),
        (
            httpx.ConnectError,
            RestTransportError
        )
    ]
)
def test_checkpoint_transport_failure(
    config,
    transport_error,
    expected_error
):

    calls = []

    async def handler(request):

        calls.append(request)

        raise transport_error(
            "Simulated transport failure",
            request=request
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(expected_error):

                await sync.get_checkpoint(
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())

    assert len(calls) == 1

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "access_token",
    [
        None,
        "",
        42
    ]
)
def test_checkpoint_missing_access_token(
    config,
    access_token
):

    async def handler(request):

        pytest.fail(
            "HTTP request must not be sent"
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(
                ValueError,
                match="Access token required"
            ):

                await sync.get_checkpoint(
                    access_token=access_token
                )

    asyncio.run(run())

    assert not config.database_path.exists()


def test_checkpoint_cancellation(config):

    async def run():

        started = asyncio.Event()

        blocked = asyncio.Event()

        calls = []

        async def handler(request):

            calls.append(request)

            started.set()

            await blocked.wait()

            return httpx.Response(
                200,
                json={"cursor": CHECKPOINT}
            )

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            task = asyncio.create_task(
                sync.get_checkpoint(
                    access_token=ACCESS_TOKEN
                )
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

            finally:

                task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await task

        assert len(calls) == 1

    asyncio.run(run())

    assert not config.database_path.exists()


def conversation_id(number):

    return str(UUID(int=number))


def conversation_item(number):

    return {
        "id": conversation_id(number),
        "type": "group",
        "name": f"Conversation {number}",
        "created_by": conversation_id(999),
        "created_at": "2026-12-09T20:00:00Z"
    }


def conversation_page(numbers, *, more=False):

    return {
        "items": [
            conversation_item(number)
            for number in numbers
        ],
        "next_cursor": (
            conversation_id(numbers[-1])
            if more
            else None
        ),
        "has_more": more
    }


@pytest.mark.parametrize(
    "pages,expected_ids",
    [
        (
            [
                conversation_page([])
            ],
            []
        ),
        (
            [
                conversation_page([1, 2])
            ],
            [1, 2]
        ),
        (
            [
                conversation_page([1, 2], more=True),
                conversation_page([3, 4], more=True),
                conversation_page([5])
            ],
            [1, 2, 3, 4, 5]
        ),
        (
            [
                conversation_page([1, 2], more=True),
                conversation_page([])
            ],
            [1, 2]
        )
    ],
    ids=[
        "empty",
        "single-page",
        "multiple-pages",
        "empty-final-page"
    ]
)
def test_list_conversations(
    config,
    pages,
    expected_ids
):

    config = replace(config, page_size=2)

    calls = []

    async def handler(request):

        index = len(calls)

        assert index < len(pages)

        assert request.method == "GET"

        assert request.url.path == (
            "/api/v1/sync/conversations"
        )

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        expected_params = {
            "limit": "2"
        }

        if index > 0:

            expected_params["cursor"] = (
                pages[index - 1]["next_cursor"]
            )

        assert dict(request.url.params) == (
            expected_params
        )

        calls.append(request)

        return httpx.Response(
            200,
            json=pages[index]
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            result = await sync.list_conversations(
                access_token=ACCESS_TOKEN
            )

            assert result == [
                conversation_item(number)
                for number in expected_ids
            ]

    asyncio.run(run())

    assert len(calls) == len(pages)

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "invalid_case",
    [
        "malformed_conversation",
        "descending_ids",
        "duplicate_id",
        "invalid_cursor",
        "wrong_cursor",
        "short_continuation",
        "duplicate_across_pages",
        "backwards_across_pages"
    ]
)
def test_invalid_conversation_pagination(
    config,
    invalid_case
):

    config = replace(config, page_size=2)

    if invalid_case == "malformed_conversation":

        page = conversation_page([1])

        page["items"][0]["created_by"] = None

        pages = [page]

    elif invalid_case == "descending_ids":

        pages = [
            conversation_page([2, 1])
        ]

    elif invalid_case == "duplicate_id":

        pages = [
            conversation_page([1, 1])
        ]

    elif invalid_case == "invalid_cursor":

        page = conversation_page([1, 2], more=True)

        page["next_cursor"] = "invalid-cursor"

        pages = [page]

    elif invalid_case == "wrong_cursor":

        page = conversation_page([1, 2], more=True)

        page["next_cursor"] = conversation_id(1)

        pages = [page]

    elif invalid_case == "short_continuation":

        pages = [
            conversation_page([1], more=True)
        ]

    elif invalid_case == "duplicate_across_pages":

        pages = [
            conversation_page([1, 2], more=True),
            conversation_page([2, 3])
        ]

    elif invalid_case == "backwards_across_pages":

        pages = [
            conversation_page([2, 3], more=True),
            conversation_page([1])
        ]

    calls = []

    async def handler(request):

        index = len(calls)

        assert index < len(pages)

        calls.append(request)

        return httpx.Response(
            200,
            json=pages[index]
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestProtocolError):

                await sync.list_conversations(
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())

    assert len(calls) == len(pages)

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "status_code",
    [401, 503]
)
def test_conversation_pagination_http_failure(
    config,
    status_code
):

    config = replace(config, page_size=2)

    calls = []

    async def handler(request):

        calls.append(request)

        if len(calls) == 1:

            return httpx.Response(
                200,
                json=conversation_page(
                    [1, 2],
                    more=True
                )
            )

        assert len(calls) == 2

        return httpx.Response(
            status_code,
            json={
                "detail": "Server error"
            }
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await sync.list_conversations(
                    access_token=ACCESS_TOKEN
                )

            assert error.value.status_code == (
                status_code
            )

    asyncio.run(run())

    assert len(calls) == 2

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "access_token",
    [None, "", 42]
)
def test_conversation_pagination_missing_token(
    config,
    access_token
):

    async def handler(request):

        pytest.fail(
            "HTTP request must not be sent"
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(
                ValueError,
                match="Access token required"
            ):

                await sync.list_conversations(
                    access_token=access_token
                )

    asyncio.run(run())

    assert not config.database_path.exists()


def test_conversation_pagination_cancellation(config):

    config = replace(config, page_size=2)

    async def run():

        started = asyncio.Event()

        blocked = asyncio.Event()

        calls = []

        async def handler(request):

            calls.append(request)

            if len(calls) == 1:

                return httpx.Response(
                    200,
                    json=conversation_page(
                        [1, 2],
                        more=True
                    )
                )

            assert len(calls) == 2

            started.set()

            await blocked.wait()

            return httpx.Response(
                200,
                json=conversation_page([3])
            )

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            task = asyncio.create_task(
                sync.list_conversations(
                    access_token=ACCESS_TOKEN
                )
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

            finally:

                task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await task

        assert len(calls) == 2

    asyncio.run(run())

    assert not config.database_path.exists()


MESSAGE_CONVERSATION_ID = conversation_id(999)

MESSAGE_TIME = "2026-12-09T20:00:00Z"


def message_cursor(number):

    return urlsafe_b64encode(
        conversation_id(number).encode("ascii")
    ).decode("ascii").rstrip("=")


def message_item(number):

    message_id = conversation_id(number)

    return {
        "message": {
            "id": message_id,
            "conversation_id": MESSAGE_CONVERSATION_ID,
            "sender_id": conversation_id(998),
            "client_message_id": conversation_id(2000 + number),
            "content": f"Message {number}",
            "message_type": "text",
            "created_at": MESSAGE_TIME,
            "deleted_at": None
        },
        "statuses": [
            {
                "id": conversation_id(3000 + number),
                "message_id": message_id,
                "user_id": conversation_id(997),
                "delivered_at": MESSAGE_TIME,
                "read_at": None,
                "status": "delivered"
            }
        ]
    }


def message_page(numbers, *, more=False):

    return {
        "items": [
            message_item(number)
            for number in numbers
        ],
        "next_cursor": (
            message_cursor(numbers[-1])
            if more
            else None
        ),
        "has_more": more
    }


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "single-page",
        "multiple-pages",
        "empty-final-page",
        "timestamp-order"
    ]
)
def test_list_messages(config, case):

    config = replace(config, page_size=2)

    if case == "empty":

        pages = [
            message_page([])
        ]

    elif case == "single-page":

        pages = [
            message_page([2, 1])
        ]

    elif case == "multiple-pages":

        pages = [
            message_page([5, 4], more=True),
            message_page([3, 2], more=True),
            message_page([1])
        ]

        deleted = pages[1]["items"][0]

        deleted["message"]["content"] = None

        deleted["message"]["deleted_at"] = MESSAGE_TIME

        pages[2]["items"][0]["statuses"] = []

    elif case == "empty-final-page":

        pages = [
            message_page([2, 1], more=True),
            message_page([])
        ]

    elif case == "timestamp-order":

        pages = [
            message_page([1, 5], more=True),
            message_page([9])
        ]

        pages[0]["items"][0]["message"]["created_at"] = (
            "2026-12-09T20:01:00Z"
        )

        pages[0]["items"][1]["message"]["created_at"] = (
            "2026-12-09T21:00:00+01:00"
        )

        pages[1]["items"][0]["message"]["created_at"] = (
            "2026-12-09T19:59:00Z"
        )

    calls = []

    async def handler(request):

        index = len(calls)

        assert index < len(pages)

        assert request.method == "GET"

        assert request.url.path == (
            f"/api/v1/sync/conversations/"
            f"{MESSAGE_CONVERSATION_ID}/messages"
        )

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        params = {
            "limit": "2"
        }

        if index > 0:

            params["cursor"] = (
                pages[index - 1]["next_cursor"]
            )

        assert dict(request.url.params) == params

        calls.append(request)

        return httpx.Response(
            200,
            json=pages[index]
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            result = await sync.list_messages(
                conversation_id=MESSAGE_CONVERSATION_ID.upper(),
                access_token=ACCESS_TOKEN
            )

            expected = [
                item
                for page in pages
                for item in page["items"]
            ]

            assert result == expected

    asyncio.run(run())

    assert len(calls) == len(pages)

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "case",
    [
        "malformed-message",
        "wrong-conversation",
        "wrong-status-message",
        "ascending-timestamp",
        "ascending-id",
        "duplicate-in-page",
        "duplicate-across-pages-changed-time",
        "backwards-across-pages",
        "invalid-cursor",
        "wrong-cursor",
        "short-continuation",
        "repeated-page"
    ]
)
def test_invalid_message_pagination(config, case):

    config = replace(config, page_size=2)

    if case == "malformed-message":

        page = message_page([1])

        page["items"][0]["message"]["content"] = None

        pages = [page]

    elif case == "wrong-conversation":

        page = message_page([1])

        page["items"][0]["message"]["conversation_id"] = (
            conversation_id(123)
        )

        pages = [page]

    elif case == "wrong-status-message":

        page = message_page([1])

        page["items"][0]["statuses"][0]["message_id"] = (
            conversation_id(123)
        )

        pages = [page]

    elif case == "ascending-timestamp":

        page = message_page([2, 1])

        page["items"][1]["message"]["created_at"] = (
            "2026-12-09T20:01:00Z"
        )

        pages = [page]

    elif case == "ascending-id":

        pages = [
            message_page([1, 2])
        ]

    elif case == "duplicate-in-page":

        pages = [
            message_page([1, 1])
        ]

    elif case == "duplicate-across-pages-changed-time":

        pages = [
            message_page([4, 3], more=True),
            message_page([4])
        ]

        pages[1]["items"][0]["message"]["created_at"] = (
            "2026-12-09T19:59:00Z"
        )

    elif case == "backwards-across-pages":

        pages = [
            message_page([4, 3], more=True),
            message_page([5])
        ]

    elif case == "invalid-cursor":

        page = message_page([2, 1], more=True)

        page["next_cursor"] = "invalid-cursor"

        pages = [page]

    elif case == "wrong-cursor":

        page = message_page([2, 1], more=True)

        page["next_cursor"] = message_cursor(2)

        pages = [page]

    elif case == "short-continuation":

        pages = [
            message_page([1], more=True)
        ]

    elif case == "repeated-page":

        pages = [
            message_page([4, 3], more=True),
            message_page([4, 3], more=True)
        ]

    calls = []

    async def handler(request):

        index = len(calls)

        assert index < len(pages)

        calls.append(request)

        return httpx.Response(
            200,
            json=pages[index]
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestProtocolError):

                await sync.list_messages(
                    conversation_id=MESSAGE_CONVERSATION_ID,
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())

    assert len(calls) == len(pages)

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "status_code",
    [401, 404, 503]
)
def test_message_pagination_http_failure(
    config,
    status_code
):

    config = replace(config, page_size=2)

    calls = []

    async def handler(request):

        calls.append(request)

        if len(calls) == 1:

            return httpx.Response(
                200,
                json=message_page([3, 2], more=True)
            )

        assert len(calls) == 2

        return httpx.Response(
            status_code,
            json={"detail": "Server error"}
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await sync.list_messages(
                    conversation_id=MESSAGE_CONVERSATION_ID,
                    access_token=ACCESS_TOKEN
                )

            assert error.value.status_code == status_code

    asyncio.run(run())

    assert len(calls) == 2

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "invalid_id",
    [
        None,
        "invalid-uuid",
        "{" + MESSAGE_CONVERSATION_ID + "}"
    ]
)
def test_message_pagination_invalid_conversation(
    config,
    invalid_id
):

    async def handler(request):

        pytest.fail(
            "HTTP request must not be sent"
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(
                ValueError,
                match="Invalid conversation ID"
            ):

                await sync.list_messages(
                    conversation_id=invalid_id,
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "access_token",
    [None, "", 42]
)
def test_message_pagination_missing_token(
    config,
    access_token
):

    async def handler(request):

        pytest.fail(
            "HTTP request must not be sent"
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(
                ValueError,
                match="Access token required"
            ):

                await sync.list_messages(
                    conversation_id=MESSAGE_CONVERSATION_ID,
                    access_token=access_token
                )

    asyncio.run(run())

    assert not config.database_path.exists()


def test_message_pagination_cancellation(config):

    config = replace(config, page_size=2)

    async def run():

        started = asyncio.Event()

        blocked = asyncio.Event()

        calls = []

        async def handler(request):

            calls.append(request)

            if len(calls) == 1:

                return httpx.Response(
                    200,
                    json=message_page([3, 2], more=True)
                )

            assert len(calls) == 2

            started.set()

            await blocked.wait()

            return httpx.Response(
                200,
                json=message_page([1])
            )

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            task = asyncio.create_task(
                sync.list_messages(
                    conversation_id=MESSAGE_CONVERSATION_ID,
                    access_token=ACCESS_TOKEN
                )
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

            finally:

                task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await task

        assert len(calls) == 2

    asyncio.run(run())

    assert not config.database_path.exists()


def snapshot_message_page(
    conversation_number,
    numbers,
    *,
    more=False
):

    page = message_page(
        numbers,
        more=more
    )

    for item in page["items"]:

        item["message"]["conversation_id"] = (
            conversation_id(conversation_number)
        )

    return page


def test_collect_snapshot_empty(config):

    calls = []

    async def handler(request):

        path = request.url.path

        calls.append(path)

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        if path == "/api/v1/sync/checkpoint":

            return httpx.Response(
                200,
                json={"cursor": CHECKPOINT}
            )

        if path == "/api/v1/sync/conversations":

            return httpx.Response(
                200,
                json=conversation_page([])
            )

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            result = await sync.collect_snapshot(
                access_token=ACCESS_TOKEN
            )

            assert isinstance(result, FullSnapshot)

            assert result.checkpoint_cursor == CHECKPOINT

            assert result.snapshots == []

    asyncio.run(run())

    assert calls == [
        "/api/v1/sync/checkpoint",
        "/api/v1/sync/conversations"
    ]

    assert not config.database_path.exists()


def test_collect_snapshot_multiple_conversations(config):

    config = replace(config, page_size=2)

    prefix = "/api/v1/sync"

    first_messages = snapshot_message_page(
        1,
        [9, 8],
        more=True
    )

    second_messages = snapshot_message_page(
        1,
        [7]
    )

    deleted_messages = snapshot_message_page(
        3,
        [6]
    )

    deleted = deleted_messages["items"][0]

    deleted["message"]["content"] = None

    deleted["message"]["deleted_at"] = MESSAGE_TIME

    deleted["statuses"] = []

    responses = [
        (
            f"{prefix}/checkpoint",
            {},
            {"cursor": CHECKPOINT}
        ),
        (
            f"{prefix}/conversations",
            {"limit": "2"},
            conversation_page([1, 2], more=True)
        ),
        (
            f"{prefix}/conversations",
            {
                "limit": "2",
                "cursor": conversation_id(2)
            },
            conversation_page([3])
        ),
        (
            f"{prefix}/conversations/"
            f"{conversation_id(1)}/messages",
            {"limit": "2"},
            first_messages
        ),
        (
            f"{prefix}/conversations/"
            f"{conversation_id(1)}/messages",
            {
                "limit": "2",
                "cursor": message_cursor(8)
            },
            second_messages
        ),
        (
            f"{prefix}/conversations/"
            f"{conversation_id(2)}/messages",
            {"limit": "2"},
            snapshot_message_page(2, [])
        ),
        (
            f"{prefix}/conversations/"
            f"{conversation_id(3)}/messages",
            {"limit": "2"},
            deleted_messages
        )
    ]

    calls = []

    async def handler(request):

        index = len(calls)

        assert index < len(responses)

        path, params, payload = responses[index]

        assert request.method == "GET"

        assert request.url.path == path

        assert dict(request.url.params) == params

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        calls.append(path)

        return httpx.Response(
            200,
            json=payload
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            result = await sync.collect_snapshot(
                access_token=ACCESS_TOKEN
            )

            assert isinstance(result, FullSnapshot)

            assert result.checkpoint_cursor == CHECKPOINT

            assert result.snapshots == [
                {
                    "conversation": conversation_item(1),
                    "messages": (
                        first_messages["items"]
                        + second_messages["items"]
                    )
                },
                {
                    "conversation": conversation_item(2),
                    "messages": []
                },
                {
                    "conversation": conversation_item(3),
                    "messages": deleted_messages["items"]
                }
            ]

            assert CHECKPOINT not in repr(result)

            assert "Message 9" not in repr(result)

    asyncio.run(run())

    assert len(calls) == len(responses)

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "failure_index,status_code",
    [
        (0, 401),
        (1, 503),
        (3, 401),
        (3, 404),
        (3, 503)
    ]
)
def test_collect_snapshot_http_failure(
    config,
    failure_index,
    status_code
):

    responses = [
        {"cursor": CHECKPOINT},
        conversation_page([1, 2]),
        snapshot_message_page(1, [9]),
        snapshot_message_page(2, [8])
    ]

    calls = []

    async def handler(request):

        index = len(calls)

        assert index <= failure_index

        calls.append(request.url.path)

        if index == failure_index:

            return httpx.Response(
                status_code,
                json={"detail": "Server error"}
            )

        return httpx.Response(
            200,
            json=responses[index]
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await sync.collect_snapshot(
                    access_token=ACCESS_TOKEN
                )

            assert error.value.status_code == status_code

    asyncio.run(run())

    assert len(calls) == failure_index + 1

    assert not config.database_path.exists()


def test_collect_snapshot_invalid_checkpoint(config):

    calls = []

    async def handler(request):

        calls.append(request.url.path)

        assert len(calls) == 1

        assert request.url.path == (
            "/api/v1/sync/checkpoint"
        )

        return httpx.Response(
            200,
            json={"cursor": "invalid-checkpoint"}
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(RestProtocolError):

                await sync.collect_snapshot(
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())

    assert len(calls) == 1

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    "duplicate",
    ["message", "status"]
)
def test_collect_snapshot_duplicate_identifiers(
    config,
    duplicate
):

    first = snapshot_message_page(
        1,
        [9]
    )

    second = snapshot_message_page(
        2,
        [8]
    )

    if duplicate == "message":

        duplicate_id = first["items"][0]["message"]["id"]

        second["items"][0]["message"]["id"] = duplicate_id

        second["items"][0]["statuses"][0]["message_id"] = (
            duplicate_id
        )

    else:

        second["items"][0]["statuses"][0]["id"] = (
            first["items"][0]["statuses"][0]["id"]
        )

    responses = [
        {"cursor": CHECKPOINT},
        conversation_page([1, 2]),
        first,
        second
    ]

    calls = []

    async def handler(request):

        index = len(calls)

        assert index < len(responses)

        calls.append(request.url.path)

        return httpx.Response(
            200,
            json=responses[index]
        )

    async def run():

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            with pytest.raises(
                RestProtocolError,
                match=f"Duplicate {duplicate} ID"
            ):

                await sync.collect_snapshot(
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())

    assert len(calls) == 4

    assert not config.database_path.exists()


def test_collect_snapshot_cancellation(config):

    async def run():

        started = asyncio.Event()

        blocked = asyncio.Event()

        responses = [
            {"cursor": CHECKPOINT},
            conversation_page([1, 2]),
            snapshot_message_page(1, [9])
        ]

        calls = []

        async def handler(request):

            index = len(calls)

            calls.append(request.url.path)

            if index < len(responses):

                return httpx.Response(
                    200,
                    json=responses[index]
                )

            assert index == 3

            started.set()

            await blocked.wait()

            return httpx.Response(
                200,
                json=snapshot_message_page(2, [8])
            )

        async with create_rest(config, handler) as rest:

            sync = SyncClient(rest)

            task = asyncio.create_task(
                sync.collect_snapshot(
                    access_token=ACCESS_TOKEN
                )
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

            finally:

                task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await task

        assert len(calls) == 4

    asyncio.run(run())

    assert not config.database_path.exists()


ENGINE_USER_ID = conversation_id(997)

ENGINE_USERNAME = "test-user"

ENGINE_PASSWORD = "test-password-123"

ENGINE_REFRESH_TOKEN = "r" * 64


def engine_transport(sync_handler):

    async def handler(request):

        path = request.url.path

        if path == "/api/v1/auth/login":

            assert request.method == "POST"

            return httpx.Response(
                200,
                json={
                    "access_token": ACCESS_TOKEN,
                    "refresh_token": ENGINE_REFRESH_TOKEN,
                    "token_type": "bearer",
                    "expires_in": 900
                }
            )

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        if path == "/api/v1/users/me":

            return httpx.Response(
                200,
                json={
                    "id": ENGINE_USER_ID,
                    "username": ENGINE_USERNAME,
                    "email": "test@example.com",
                    "display_name": "Test User",
                    "is_active": True,
                    "created_at": MESSAGE_TIME
                }
            )

        if path == "/api/v1/auth/logout":

            return httpx.Response(
                200,
                json={"status": "logged_out"}
            )

        return await sync_handler(request)

    return handler


async def engine_login(rest, *, persist=True):

    auth = AuthClient(
        rest,
        persist_local_account=persist
    )

    session = await auth.login(
        ENGINE_USERNAME,
        ENGINE_PASSWORD
    )

    return auth, session


def engine_snapshot(number, message_number):

    return {
        "conversation": conversation_item(number),
        "messages": snapshot_message_page(
            number,
            [message_number]
        )["items"]
    }


async def engine_read_cache(storage, account_id):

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


@pytest.mark.parametrize(
    "empty",
    [False, True],
    ids=["replace-cache", "clear-cache"]
)
def test_engine_full_sync(config, empty):

    async def run():

        storage = LocalStorage(config)

        calls = []

        before = None

        account_id = None

        original = engine_snapshot(7, 99)

        replacement = engine_snapshot(1, 9)

        async def handler(request):

            path = request.url.path

            calls.append(path)

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                storage,
                account_id
            ) == [original]

            if path == "/api/v1/sync/checkpoint":

                payload = {
                    "cursor": CHECKPOINT
                }

            elif path == "/api/v1/sync/conversations":

                payload = conversation_page(
                    [] if empty else [1]
                )

            else:

                assert not empty

                assert path == (
                    f"/api/v1/sync/conversations/"
                    f"{conversation_id(1)}/messages"
                )

                payload = snapshot_message_page(
                    1,
                    [9]
                )

            return httpx.Response(
                200,
                json=payload
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            initial = await storage.get_checkpoint(
                account_id
            )

            before = await storage.apply_full_snapshot(
                account_id,
                expected=initial,
                checkpoint_cursor="previous",
                snapshots=[original]
            )

            engine = SyncEngine(rest, auth)

            result = await engine.full_sync()

            assert result == SyncCheckpoint(
                account_id,
                CHECKPOINT,
                before.revision + 1
            )

            assert await storage.get_checkpoint(
                account_id
            ) == result

            expected = (
                []
                if empty
                else [replacement]
            )

            assert await engine_read_cache(
                storage,
                account_id
            ) == expected

            reopened = LocalStorage(config)

            await reopened.initialize()

            assert await reopened.get_checkpoint(
                account_id
            ) == result

            assert await engine_read_cache(
                reopened,
                account_id
            ) == expected

            assert auth.session is session

            assert await auth.logout() is True

        expected_calls = [
            "/api/v1/sync/checkpoint",
            "/api/v1/sync/conversations"
        ]

        if not empty:

            expected_calls.append(
                f"/api/v1/sync/conversations/"
                f"{conversation_id(1)}/messages"
            )

        assert calls == expected_calls

    asyncio.run(run())


@pytest.mark.parametrize(
    "status_code",
    [401, 404, 503]
)
def test_engine_http_failure_preserves_cache(
    config,
    status_code
):

    async def run():

        storage = LocalStorage(config)

        original = engine_snapshot(7, 99)

        async def handler(request):

            path = request.url.path

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            if path == "/api/v1/sync/conversations":

                return httpx.Response(
                    200,
                    json=conversation_page([1, 2])
                )

            if path.endswith(
                f"/{conversation_id(1)}/messages"
            ):

                return httpx.Response(
                    200,
                    json=snapshot_message_page(1, [9])
                )

            return httpx.Response(
                status_code,
                json={"detail": "Server error"}
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            initial = await storage.get_checkpoint(
                account_id
            )

            before = await storage.apply_full_snapshot(
                account_id,
                expected=initial,
                checkpoint_cursor="previous",
                snapshots=[original]
            )

            engine = SyncEngine(rest, auth)

            with pytest.raises(RestHTTPError) as error:

                await engine.full_sync()

            assert error.value.status_code == status_code

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                storage,
                account_id
            ) == [original]

            assert await auth.logout() is True

    asyncio.run(run())


@pytest.mark.parametrize(
    "case",
    [
        "no-session",
        "no-local-account",
        "different-transport"
    ]
)
def test_engine_invalid_authentication(config, case):

    async def handler(request):

        pytest.fail(
            "Synchronization HTTP request must not be sent"
        )

    async def run():

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            if case == "no-session":

                auth = AuthClient(
                    rest,
                    persist_local_account=True
                )

            else:

                auth, _ = await engine_login(
                    rest,
                    persist=case != "no-local-account"
                )

            if case == "different-transport":

                async with create_rest(
                    config,
                    engine_transport(handler)
                ) as other_rest:

                    engine = SyncEngine(
                        other_rest,
                        auth
                    )

                    with pytest.raises(AuthStateError):

                        await engine.full_sync()

            else:

                engine = SyncEngine(rest, auth)

                with pytest.raises(AuthStateError):

                    await engine.full_sync()

            if auth.session is not None:

                assert await auth.logout() is True

    asyncio.run(run())


def test_engine_checkpoint_conflict(config):

    async def run():

        storage = LocalStorage(config)

        account_id = None

        before = None

        winner = None

        newer = engine_snapshot(2, 8)

        async def handler(request):

            nonlocal winner

            path = request.url.path

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            assert path == "/api/v1/sync/conversations"

            other = LocalStorage(config)

            winner = await other.apply_full_snapshot(
                account_id,
                expected=before,
                checkpoint_cursor="concurrent-winner",
                snapshots=[newer]
            )

            return httpx.Response(
                200,
                json=conversation_page([])
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            before = await storage.get_checkpoint(
                account_id
            )

            engine = SyncEngine(rest, auth)

            with pytest.raises(CursorConflictError):

                await engine.full_sync()

            assert winner is not None

            assert await storage.get_checkpoint(
                account_id
            ) == winner

            assert await engine_read_cache(
                storage,
                account_id
            ) == [newer]

            assert await auth.logout() is True

    asyncio.run(run())


def test_engine_expired_during_collection(
    config,
    monkeypatch
):

    from types import SimpleNamespace

    clock = [100.0]

    monkeypatch.setattr(
        "Client.auth.time",
        SimpleNamespace(
            monotonic=lambda: clock[0]
        )
    )

    async def run():

        storage = LocalStorage(config)

        original = engine_snapshot(7, 99)

        async def handler(request):

            path = request.url.path

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            assert path == "/api/v1/sync/conversations"

            clock[0] = 1001.0

            return httpx.Response(
                200,
                json=conversation_page([])
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            initial = await storage.get_checkpoint(
                account_id
            )

            before = await storage.apply_full_snapshot(
                account_id,
                expected=initial,
                checkpoint_cursor="previous",
                snapshots=[original]
            )

            engine = SyncEngine(rest, auth)

            with pytest.raises(
                AuthStateError,
                match="Session expired during synchronization"
            ):

                await engine.full_sync()

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                storage,
                account_id
            ) == [original]

            assert not auth.is_authenticated

    asyncio.run(run())


async def seed_engine_cache(storage, account_id):

    original = engine_snapshot(7, 99)

    initial = await storage.get_checkpoint(
        account_id
    )

    checkpoint = await storage.apply_full_snapshot(
        account_id,
        expected=initial,
        checkpoint_cursor="previous",
        snapshots=[original]
    )

    return original, checkpoint


@pytest.mark.parametrize(
    "cancel_sync",
    [False, True],
    ids=["successful-sync", "cancelled-sync"]
)
def test_engine_logout_during_sync(config, cancel_sync):

    async def run():

        storage = LocalStorage(config)

        started = asyncio.Event()
        release = asyncio.Event()
        logout_started = asyncio.Event()

        calls = []

        async def handler(request):

            path = request.url.path

            calls.append(path)

            if path == "/api/v1/sync/checkpoint":

                started.set()

                await release.wait()

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            assert path == "/api/v1/sync/conversations"

            return httpx.Response(
                200,
                json=conversation_page([])
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            original, before = await seed_engine_cache(
                storage,
                account_id
            )

            engine = SyncEngine(rest, auth)

            sync_task = asyncio.create_task(
                engine.full_sync()
            )

            await asyncio.wait_for(
                started.wait(),
                timeout=5
            )

            async def logout():

                logout_started.set()

                return await auth.logout()

            logout_task = asyncio.create_task(
                logout()
            )

            await asyncio.wait_for(
                logout_started.wait(),
                timeout=5
            )

            assert not logout_task.done()

            assert auth.session is session

            assert await storage.get_checkpoint(
                account_id
            ) == before

            if cancel_sync:

                sync_task.cancel()

                with pytest.raises(
                    asyncio.CancelledError
                ):

                    await sync_task

                assert await storage.get_checkpoint(
                    account_id
                ) == before

                assert await engine_read_cache(
                    storage,
                    account_id
                ) == [original]

                assert len(calls) == 1

            else:

                release.set()

                result = await sync_task

                assert result == SyncCheckpoint(
                    account_id,
                    CHECKPOINT,
                    before.revision + 1
                )

                assert await storage.get_checkpoint(
                    account_id
                ) == result

                assert await engine_read_cache(
                    storage,
                    account_id
                ) == []

                assert len(calls) == 2

            assert await logout_task is True

            assert auth.session is None

            assert not auth.is_authenticated

    asyncio.run(
        asyncio.wait_for(run(), timeout=20)
    )


@pytest.mark.parametrize(
    "cancel_waiter",
    [False, True],
    ids=["serialized", "cancelled-waiter"]
)
def test_engine_concurrent_sync(config, cancel_waiter):

    async def run():

        storage = LocalStorage(config)

        started = asyncio.Event()
        release = asyncio.Event()
        second_started = asyncio.Event()

        calls = []

        async def handler(request):

            path = request.url.path

            calls.append(path)

            if path == "/api/v1/sync/checkpoint":

                if len(calls) == 1:

                    started.set()

                    await release.wait()

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            assert path == "/api/v1/sync/conversations"

            return httpx.Response(
                200,
                json=conversation_page([])
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            before = await storage.get_checkpoint(
                account_id
            )

            first_engine = SyncEngine(rest, auth)

            second_engine = SyncEngine(rest, auth)

            first_task = asyncio.create_task(
                first_engine.full_sync()
            )

            await asyncio.wait_for(
                started.wait(),
                timeout=5
            )

            async def second_sync():

                second_started.set()

                return await second_engine.full_sync()

            second_task = asyncio.create_task(
                second_sync()
            )

            await asyncio.wait_for(
                second_started.wait(),
                timeout=5
            )

            assert not second_task.done()

            assert calls == [
                "/api/v1/sync/checkpoint"
            ]

            if cancel_waiter:

                second_task.cancel()

                with pytest.raises(
                    asyncio.CancelledError
                ):

                    await second_task

                assert not first_task.done()

            release.set()

            first = await first_task

            assert first.revision == (
                before.revision + 1
            )

            if cancel_waiter:

                final = first

                expected_runs = 1

            else:

                final = await second_task

                assert final.revision == (
                    before.revision + 2
                )

                expected_runs = 2

            assert calls == [
                "/api/v1/sync/checkpoint",
                "/api/v1/sync/conversations"
            ] * expected_runs

            assert await storage.get_checkpoint(
                account_id
            ) == final

            assert auth.session is session

            assert await auth.logout() is True

    asyncio.run(
        asyncio.wait_for(run(), timeout=20)
    )


def test_engine_account_removed_during_sync(config):

    async def run():

        storage = LocalStorage(config)

        calls = []

        async def handler(request):

            path = request.url.path

            calls.append(path)

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            assert path == "/api/v1/sync/conversations"

            assert await storage.delete_account(
                ENGINE_USER_ID
            ) is True

            return httpx.Response(
                200,
                json=conversation_page([])
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            assert session.account_id is not None

            engine = SyncEngine(rest, auth)

            with pytest.raises(
                AuthStateError,
                match="Authenticated local account changed"
            ):

                await engine.full_sync()

            assert await storage.get_account_id(
                ENGINE_USER_ID
            ) is None

            assert len(calls) == 2

            assert await auth.logout() is True

    asyncio.run(
        asyncio.wait_for(run(), timeout=20)
    )


def test_engine_invalid_response_preserves_cache(config):

    async def run():

        storage = LocalStorage(config)

        async def handler(request):

            path = request.url.path

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            if path == "/api/v1/sync/conversations":

                return httpx.Response(
                    200,
                    json=conversation_page([1])
                )

            assert path.endswith(
                f"/{conversation_id(1)}/messages"
            )

            payload = snapshot_message_page(
                1,
                [9]
            )

            payload["items"][0]["message"]["sender_id"] = (
                "invalid-uuid"
            )

            return httpx.Response(
                200,
                json=payload
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            original, before = await seed_engine_cache(
                storage,
                account_id
            )

            engine = SyncEngine(rest, auth)

            with pytest.raises(RestProtocolError):

                await engine.full_sync()

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                storage,
                account_id
            ) == [original]

            assert await auth.logout() is True

    asyncio.run(run())


def test_engine_expired_before_sync(config, monkeypatch):

    from types import SimpleNamespace

    clock = [100.0]

    monkeypatch.setattr(
        "Client.auth.time",
        SimpleNamespace(
            monotonic=lambda: clock[0]
        )
    )

    async def handler(request):

        pytest.fail(
            "Synchronization HTTP request must not be sent"
        )

    async def run():

        storage = LocalStorage(config)

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            original, before = await seed_engine_cache(
                storage,
                account_id
            )

            clock[0] = 1001.0

            assert not auth.is_authenticated

            engine = SyncEngine(rest, auth)

            with pytest.raises(
                AuthStateError,
                match="Valid authenticated session required"
            ):

                await engine.full_sync()

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                storage,
                account_id
            ) == [original]

    asyncio.run(run())


def test_engine_storage_rollback(config, monkeypatch):

    async def run():

        storage = LocalStorage(config)

        async def handler(request):

            path = request.url.path

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            if path == "/api/v1/sync/conversations":

                return httpx.Response(
                    200,
                    json=conversation_page([1])
                )

            assert path.endswith(
                f"/{conversation_id(1)}/messages"
            )

            return httpx.Response(
                200,
                json=snapshot_message_page(1, [9])
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            original, before = await seed_engine_cache(
                storage,
                account_id
            )

            original_method = (
                LocalStorage._compare_and_set_cursor_on_connection
            )

            calls = []

            async def fail_after_update(self, *args, **kwargs):

                await original_method(
                    self,
                    *args,
                    **kwargs
                )

                calls.append("cursor-updated")

                raise RuntimeError(
                    "Injected synchronization storage failure"
                )

            engine = SyncEngine(rest, auth)

            with monkeypatch.context() as patch:

                patch.setattr(
                    LocalStorage,
                    "_compare_and_set_cursor_on_connection",
                    fail_after_update
                )

                with pytest.raises(
                    RuntimeError,
                    match="Injected synchronization storage failure"
                ):

                    await engine.full_sync()

            assert calls == ["cursor-updated"]

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                storage,
                account_id
            ) == [original]

            reopened = LocalStorage(config)

            await reopened.initialize()

            assert await reopened.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                reopened,
                account_id
            ) == [original]

            # The authentication lock must have been released.

            assert await asyncio.wait_for(
                auth.logout(),
                timeout=5
            ) is True

    asyncio.run(run())


@pytest.mark.parametrize(
    "after_commit",
    [False, True],
    ids=["before-commit", "after-commit"]
)
def test_engine_commit_cancellation(
    config,
    monkeypatch,
    after_commit
):

    import aiosqlite
    import sqlite3

    async def run():

        storage = LocalStorage(config)

        commit_boundary = asyncio.Event()

        blocked = asyncio.Event()

        target_db = None

        commit_calls = []

        replacement = engine_snapshot(1, 9)

        async def handler(request):

            path = request.url.path

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            if path == "/api/v1/sync/conversations":

                return httpx.Response(
                    200,
                    json=conversation_page([1])
                )

            assert path.endswith(
                f"/{conversation_id(1)}/messages"
            )

            return httpx.Response(
                200,
                json=snapshot_message_page(1, [9])
            )

        async with create_rest(
            config,
            engine_transport(handler)
        ) as rest:

            auth, session = await engine_login(rest)

            account_id = session.account_id

            original, before = await seed_engine_cache(
                storage,
                account_id
            )

            original_cursor_update = (
                LocalStorage._compare_and_set_cursor_on_connection
            )

            original_commit = aiosqlite.Connection.commit

            async def mark_transaction(
                self,
                db,
                *args,
                **kwargs
            ):

                nonlocal target_db

                await original_cursor_update(
                    self,
                    db,
                    *args,
                    **kwargs
                )

                target_db = db

            async def controlled_commit(db):

                if db is not target_db:

                    return await original_commit(db)

                commit_calls.append("commit-entered")

                if after_commit:

                    await original_commit(db)

                    commit_calls.append("commit-completed")

                commit_boundary.set()

                await blocked.wait()

                if not after_commit:

                    await original_commit(db)

                    commit_calls.append("commit-completed")

            engine = SyncEngine(rest, auth)

            with monkeypatch.context() as patch:

                patch.setattr(
                    LocalStorage,
                    "_compare_and_set_cursor_on_connection",
                    mark_transaction
                )

                patch.setattr(
                    aiosqlite.Connection,
                    "commit",
                    controlled_commit
                )

                task = asyncio.create_task(
                    engine.full_sync()
                )

                try:

                    await asyncio.wait_for(
                        commit_boundary.wait(),
                        timeout=5
                    )

                    assert not task.done()

                finally:

                    task.cancel()

                    with pytest.raises(
                        asyncio.CancelledError
                    ):

                        await task

            reopened = LocalStorage(config)

            await reopened.initialize()

            actual_checkpoint = (
                await reopened.get_checkpoint(
                    account_id
                )
            )

            actual_cache = await engine_read_cache(
                reopened,
                account_id
            )

            if after_commit:

                assert commit_calls == [
                    "commit-entered",
                    "commit-completed"
                ]

                assert actual_checkpoint == SyncCheckpoint(
                    account_id,
                    CHECKPOINT,
                    before.revision + 1
                )

                assert actual_cache == [replacement]

            else:

                assert commit_calls == [
                    "commit-entered"
                ]

                assert actual_checkpoint == before

                assert actual_cache == [original]

            assert auth.session is session

            assert await asyncio.wait_for(
                auth.logout(),
                timeout=5
            ) is True

            assert auth.session is None

        db = sqlite3.connect(
            config.database_path
        )

        try:

            assert db.execute(
                "PRAGMA integrity_check"
            ).fetchall() == [("ok",)]

            assert db.execute(
                "PRAGMA foreign_key_check"
            ).fetchall() == []

        finally:

            db.close()

    asyncio.run(
        asyncio.wait_for(run(), timeout=20)
    )


@pytest.mark.parametrize(
    "different_user",
    [False, True],
    ids=["same-user-relogin", "different-user"]
)
def test_engine_waiting_session_changed(
    config,
    different_user
):

    import json

    async def run():

        storage = LocalStorage(config)

        current_username = ENGINE_USERNAME

        second_username = (
            "second-user"
            if different_user
            else ENGINE_USERNAME
        )

        sync_requests = []

        async def sync_handler(request):

            path = request.url.path

            sync_requests.append(path)

            if path == "/api/v1/sync/checkpoint":

                return httpx.Response(
                    200,
                    json={"cursor": CHECKPOINT}
                )

            assert path == "/api/v1/sync/conversations"

            return httpx.Response(
                200,
                json=conversation_page([])
            )

        base_handler = engine_transport(
            sync_handler
        )

        async def handler(request):

            nonlocal current_username

            path = request.url.path

            if path == "/api/v1/auth/login":

                payload = json.loads(
                    request.content
                )

                current_username = payload["username"]

            response = await base_handler(
                request
            )

            if (
                path == "/api/v1/users/me"
                and current_username != ENGINE_USERNAME
            ):

                payload = response.json()

                payload["id"] = conversation_id(996)

                payload["username"] = current_username

                payload["email"] = (
                    "second@example.com"
                )

                return httpx.Response(
                    200,
                    json=payload
                )

            return response

        async def enqueue(operation):

            started = asyncio.Event()

            async def invoke():

                started.set()

                return await operation()

            task = asyncio.create_task(
                invoke()
            )

            await asyncio.wait_for(
                started.wait(),
                timeout=5
            )

            return task

        async with create_rest(
            config,
            handler
        ) as rest:

            auth, first_session = (
                await engine_login(rest)
            )

            account_id = (
                first_session.account_id
            )

            original, before = (
                await seed_engine_cache(
                    storage,
                    account_id
                )
            )

            engine = SyncEngine(rest, auth)

            async with auth.local_session(
                rest=rest
            ):

                logout_task = await enqueue(
                    auth.logout
                )

                login_task = await enqueue(
                    lambda: auth.login(
                        second_username,
                        ENGINE_PASSWORD
                    )
                )

                sync_task = await enqueue(
                    engine.full_sync
                )

                assert not logout_task.done()
                assert not login_task.done()
                assert not sync_task.done()

                assert auth.session is first_session

            assert await logout_task is True

            second_session = await login_task

            assert auth.session is second_session

            assert second_session is not first_session

            assert second_session.user.username == (
                second_username
            )

            if different_user:

                assert (
                    second_session.account_id
                    != account_id
                )

            else:

                assert (
                    second_session.account_id
                    == account_id
                )

            with pytest.raises(
                AuthStateError,
                match=(
                    "Authentication session changed "
                    "while waiting"
                )
            ):

                await sync_task

            assert sync_requests == []

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await engine_read_cache(
                storage,
                account_id
            ) == [original]

            if different_user:

                checkpoint = (
                    await storage.get_checkpoint(
                        second_session.account_id
                    )
                )

                assert checkpoint.cursor is None
                assert checkpoint.revision == 0

                assert await engine_read_cache(
                    storage,
                    second_session.account_id
                ) == []

            assert await asyncio.wait_for(
                auth.logout(),
                timeout=5
            ) is True

    asyncio.run(
        asyncio.wait_for(run(), timeout=20)
    )


def test_checkpoint_sensitive_repr():

    from dataclasses import fields

    checkpoint = SyncCheckpoint(
        account_id=1,
        cursor=CHECKPOINT,
        revision=2
    )

    assert checkpoint.cursor == CHECKPOINT

    assert CHECKPOINT not in repr(checkpoint)

    assert "cursor=" not in repr(checkpoint)

    model_fields = {
        field.name: field
        for field in fields(SyncCheckpoint)
    }

    assert not model_fields["cursor"].repr
