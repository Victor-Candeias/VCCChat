"""Authorized conversation snapshot collection tests."""

import asyncio

from base64 import urlsafe_b64encode
from uuid import UUID

import httpx
import pytest

from Client.rest import (
    RestClient,
    RestHTTPError,
    RestProtocolError,
    RestTransportError
)

from Client.sync import SyncClient

from tests.client.test_sync_reconciliation import (
    ACCESS_TOKEN,
    CONVERSATION_ID,
    OTHER_CONVERSATION_ID,
    USER_ID,
    TIMESTAMP,
    make_config,
    conversation_payload
)


CONVERSATION_PATH = (
    f"/api/v1/conversations/{CONVERSATION_ID}"
)

MESSAGES_PATH = (
    f"/api/v1/sync/conversations/"
    f"{CONVERSATION_ID}/messages"
)


def entity_id(number):

    return str(UUID(int=number))


def message_cursor(number):

    return urlsafe_b64encode(
        entity_id(number).encode("ascii")
    ).decode("ascii").rstrip("=")


def message_item(number, *, status_number=None):

    message_id = entity_id(number)

    if status_number is None:

        status_number = 3000 + number

    return {
        "message": {
            "id": message_id,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "client_message_id": entity_id(
                1000 + number
            ),
            "content": f"Message {number}",
            "message_type": "text",
            "created_at": TIMESTAMP,
            "deleted_at": None
        },
        "statuses": [
            {
                "id": entity_id(status_number),
                "message_id": message_id,
                "user_id": entity_id(2000),
                "delivered_at": TIMESTAMP,
                "read_at": None,
                "status": "delivered"
            }
        ]
    }


def message_page(items, *, next_cursor=None):

    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": next_cursor is not None
    }


def create_rest(tmp_path, handler):

    return RestClient(
        make_config(tmp_path, page_size=1),
        transport=httpx.MockTransport(handler)
    )


async def collect(rest):

    return await SyncClient(
        rest
    ).collect_conversation_snapshot(
        conversation_id=CONVERSATION_ID,
        access_token=ACCESS_TOKEN
    )


def assert_request(request):

    assert request.method == "GET"

    assert request.headers["Authorization"] == (
        f"Bearer {ACCESS_TOKEN}"
    )

    assert request.url.path in {
        CONVERSATION_PATH,
        MESSAGES_PATH
    }


@pytest.mark.parametrize(
    "count",
    [0, 1, 3],
    ids=["empty", "single", "multiple-pages"]
)
def test_conversation_snapshot_valid(
    tmp_path,
    count
):

    requests = []

    expected = [
        message_item(number)
        for number in range(count, 0, -1)
    ]

    def handler(request):

        assert_request(request)

        requests.append(request.url.path)

        if request.url.path == CONVERSATION_PATH:

            assert len(requests) == 1

            return httpx.Response(
                200,
                json=conversation_payload()
            )

        index = len(requests) - 2

        params = dict(request.url.params)

        assert params["limit"] == "1"

        if index == 0:

            assert "cursor" not in params

        else:

            assert params["cursor"] == (
                message_cursor(
                    count - index + 1
                )
            )

        if count == 0:

            payload = message_page([])

        else:

            next_cursor = (
                message_cursor(count - index)
                if index + 1 < count
                else None
            )

            payload = message_page(
                [expected[index]],
                next_cursor=next_cursor
            )

        return httpx.Response(
            200,
            json=payload
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            result = await collect(rest)

            assert result == {
                "conversation": conversation_payload(),
                "messages": expected
            }

    asyncio.run(run())

    assert requests == (
        [CONVERSATION_PATH]
        + [MESSAGES_PATH] * max(1, count)
    )


@pytest.mark.parametrize(
    "phase",
    [
        "conversation",
        "first-message-page",
        "later-message-page"
    ]
)
def test_conversation_snapshot_not_found(
    tmp_path,
    phase
):

    requests = []

    def handler(request):

        assert_request(request)

        requests.append(request.url.path)

        if request.url.path == CONVERSATION_PATH:

            if phase == "conversation":

                return httpx.Response(404)

            return httpx.Response(
                200,
                json=conversation_payload()
            )

        if (
            phase == "later-message-page"
            and len(requests) == 2
        ):

            return httpx.Response(
                200,
                json=message_page(
                    [message_item(2)],
                    next_cursor=message_cursor(2)
                )
            )

        return httpx.Response(404)

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            assert await collect(rest) is None

    asyncio.run(run())

    expected_count = {
        "conversation": 1,
        "first-message-page": 2,
        "later-message-page": 3
    }[phase]

    assert len(requests) == expected_count


@pytest.mark.parametrize(
    "status_code",
    [400, 401, 403, 410, 429, 503]
)
@pytest.mark.parametrize(
    "phase",
    ["conversation", "messages"]
)
def test_conversation_snapshot_http_error(
    tmp_path,
    phase,
    status_code
):

    requests = []

    def handler(request):

        assert_request(request)

        requests.append(request.url.path)

        if (
            phase == "messages"
            and request.url.path == CONVERSATION_PATH
        ):

            return httpx.Response(
                200,
                json=conversation_payload()
            )

        return httpx.Response(
            status_code,
            json={"detail": "Server error"}
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(
                RestHTTPError
            ) as error:

                await collect(rest)

            assert error.value.status_code == (
                status_code
            )

    asyncio.run(run())

    assert len(requests) == (
        1 if phase == "conversation" else 2
    )


@pytest.mark.parametrize(
    "case",
    [
        "wrong-conversation",
        "wrong-message-conversation",
        "invalid-later-page"
    ]
)
def test_conversation_snapshot_invalid_response(
    tmp_path,
    case
):

    requests = []

    def handler(request):

        assert_request(request)

        requests.append(request.url.path)

        if request.url.path == CONVERSATION_PATH:

            payload = conversation_payload()

            if case == "wrong-conversation":

                payload["id"] = OTHER_CONVERSATION_ID

            return httpx.Response(
                200,
                json=payload
            )

        if case == "wrong-message-conversation":

            item = message_item(1)

            item["message"]["conversation_id"] = (
                OTHER_CONVERSATION_ID
            )

            return httpx.Response(
                200,
                json=message_page([item])
            )

        if len(requests) == 2:

            return httpx.Response(
                200,
                json=message_page(
                    [message_item(2)],
                    next_cursor=message_cursor(2)
                )
            )

        return httpx.Response(
            200,
            content=b"invalid json"
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(RestProtocolError):

                await collect(rest)

    asyncio.run(run())

    assert len(requests) == {
        "wrong-conversation": 1,
        "wrong-message-conversation": 2,
        "invalid-later-page": 3
    }[case]


def test_conversation_snapshot_duplicate_status(
    tmp_path
):

    requests = []

    def handler(request):

        assert_request(request)

        requests.append(request.url.path)

        if request.url.path == CONVERSATION_PATH:

            return httpx.Response(
                200,
                json=conversation_payload()
            )

        first_page = len(requests) == 2

        item = message_item(
            2 if first_page else 1,
            status_number=5000
        )

        return httpx.Response(
            200,
            json=message_page(
                [item],
                next_cursor=(
                    message_cursor(2)
                    if first_page
                    else None
                )
            )
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(
                RestProtocolError,
                match="Duplicate status ID"
            ):

                await collect(rest)

    asyncio.run(run())

    assert len(requests) == 3


@pytest.mark.parametrize(
    "phase",
    ["conversation", "messages"]
)
def test_conversation_snapshot_transport_error(
    tmp_path,
    phase
):

    requests = []

    def handler(request):

        assert_request(request)

        requests.append(request.url.path)

        if (
            phase == "messages"
            and request.url.path == CONVERSATION_PATH
        ):

            return httpx.Response(
                200,
                json=conversation_payload()
            )

        raise httpx.ConnectError(
            "Simulated connection failure",
            request=request
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(
                RestTransportError
            ):

                await collect(rest)

    asyncio.run(run())

    assert len(requests) == (
        1 if phase == "conversation" else 2
    )


@pytest.mark.parametrize(
    "phase",
    ["conversation", "messages"]
)
def test_conversation_snapshot_cancellation(
    tmp_path,
    phase
):

    async def run():

        started = asyncio.Event()

        requests = []

        async def handler(request):

            assert_request(request)

            requests.append(request.url.path)

            if (
                phase == "messages"
                and request.url.path == CONVERSATION_PATH
            ):

                return httpx.Response(
                    200,
                    json=conversation_payload()
                )

            started.set()

            await asyncio.Event().wait()

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            task = asyncio.create_task(
                collect(rest)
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

        assert len(requests) == (
            1 if phase == "conversation" else 2
        )

    asyncio.run(run())
