"""REST transport tests for incremental synchronization."""

import asyncio

import httpx
import pytest

from Client.config import ClientConfig

from Client.rest import (
    RestClient,
    RestHTTPError,
    RestProtocolError,
    RestTimeoutError,
    RestTransportError
)

from Client.sync import SyncClient

from Client.sync_models import (
    SyncChangesPage,
    parse_sync_change
)


ACCESS_TOKEN = "test-incremental-access-token"

CURSOR = "A" * 71

NEXT_CURSOR = "B" * 71

CONVERSATION_ID = "550e8400-e29b-41d4-a716-446655440000"

MESSAGE_ID = "660e8400-e29b-41d4-a716-446655440001"

TIMESTAMP = "2026-12-10T00:55:00Z"


def make_config(tmp_path, *, page_size=50):

    return ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "incremental.db",
        page_size=page_size,
        test_mode=True
    )


def event_payload():

    return {
        "event_type": "message.created",
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
        "subject_user_id": None,
        "created_at": TIMESTAMP
    }


def page_payload(
    count=0,
    *,
    next_cursor=NEXT_CURSOR,
    has_more=False
):

    return {
        "items": [
            event_payload()
            for _ in range(count)
        ],
        "next_cursor": next_cursor,
        "has_more": has_more
    }


@pytest.mark.parametrize(
    "limit,count,has_more,next_cursor",
    [
        (1, 1, True, NEXT_CURSOR),
        (2, 1, False, NEXT_CURSOR),
        (2, 2, False, NEXT_CURSOR),
        (50, 0, False, NEXT_CURSOR),
        (100, 0, False, CURSOR)
    ],
    ids=[
        "continuation",
        "short-final",
        "full-final",
        "empty-advanced-cursor",
        "empty-identical-cursor"
    ]
)
def test_get_changes_valid_page(
    tmp_path,
    limit,
    count,
    has_more,
    next_cursor
):

    config = make_config(
        tmp_path,
        page_size=limit
    )

    requests = []

    payload = page_payload(
        count,
        next_cursor=next_cursor,
        has_more=has_more
    )

    def handler(request):

        requests.append(request)

        assert request.method == "GET"

        assert request.url.path == (
            "/api/v1/sync/changes"
        )

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        assert dict(request.url.params) == {
            "cursor": CURSOR,
            "limit": str(limit)
        }

        return httpx.Response(
            200,
            json=payload
        )

    async def run():

        async with RestClient(
            config,
            transport=httpx.MockTransport(handler)
        ) as rest:

            page = await SyncClient(rest).get_changes(
                access_token=ACCESS_TOKEN,
                cursor=CURSOR
            )

            assert isinstance(page, SyncChangesPage)

            assert page.next_cursor == next_cursor

            assert page.has_more is has_more

            assert page.items == tuple(
                parse_sync_change(item)
                for item in payload["items"]
            )

        assert len(requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "access_token",
    [None, "", 42, []]
)
def test_get_changes_requires_access_token(
    tmp_path,
    access_token
):

    def handler(request):

        pytest.fail(
            "Unexpected HTTP request"
        )

    async def run():

        async with RestClient(
            make_config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            with pytest.raises(
                ValueError,
                match="Access token required"
            ):

                await SyncClient(rest).get_changes(
                    access_token=access_token,
                    cursor=CURSOR
                )

    asyncio.run(run())


@pytest.mark.parametrize(
    "cursor",
    [
        None,
        "",
        "A" * 70,
        "A" * 72,
        "!" * 71,
        "=" * 71,
        42,
        []
    ]
)
def test_get_changes_invalid_cursor(
    tmp_path,
    cursor
):

    def handler(request):

        pytest.fail(
            "Unexpected HTTP request"
        )

    async def run():

        async with RestClient(
            make_config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            with pytest.raises(
                ValueError,
                match="Invalid incremental synchronization cursor"
            ):

                await SyncClient(rest).get_changes(
                    access_token=ACCESS_TOKEN,
                    cursor=cursor
                )

    asyncio.run(run())


@pytest.mark.parametrize(
    "status_code",
    [400, 401, 403, 404, 410, 429, 500, 503]
)
def test_get_changes_http_error(
    tmp_path,
    status_code
):

    requests = []

    def handler(request):

        requests.append(request)

        return httpx.Response(
            status_code,
            json={
                "detail": "Server error"
            }
        )

    async def run():

        async with RestClient(
            make_config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            with pytest.raises(
                RestHTTPError
            ) as error:

                await SyncClient(rest).get_changes(
                    access_token=ACCESS_TOKEN,
                    cursor=CURSOR
                )

            assert error.value.status_code == status_code

            assert CURSOR not in str(error.value)

            assert ACCESS_TOKEN not in str(error.value)

        assert len(requests) == 1

    asyncio.run(run())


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
def test_get_changes_transport_error(
    tmp_path,
    transport_error,
    expected_error
):

    requests = []

    def handler(request):

        requests.append(request)

        raise transport_error(
            "Simulated transport failure",
            request=request
        )

    async def run():

        async with RestClient(
            make_config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            with pytest.raises(expected_error):

                await SyncClient(rest).get_changes(
                    access_token=ACCESS_TOKEN,
                    cursor=CURSOR
                )

        assert len(requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "case",
    [
        "missing-cursor",
        "invalid-cursor",
        "invalid-event",
        "invalid-flag",
        "incomplete-continuation",
        "invalid-json"
    ]
)
def test_get_changes_invalid_response(
    tmp_path,
    case
):

    requests = []

    def handler(request):

        requests.append(request)

        payload = page_payload(1)

        if case == "missing-cursor":

            del payload["next_cursor"]

        elif case == "invalid-cursor":

            payload["next_cursor"] = None

        elif case == "invalid-event":

            payload["items"][0]["message_id"] = None

        elif case == "invalid-flag":

            payload["has_more"] = 1

        elif case == "incomplete-continuation":

            payload["has_more"] = True

        elif case == "invalid-json":

            return httpx.Response(
                200,
                content=b"invalid json"
            )

        return httpx.Response(
            200,
            json=payload
        )

    async def run():

        async with RestClient(
            make_config(tmp_path, page_size=2),
            transport=httpx.MockTransport(handler)
        ) as rest:

            with pytest.raises(RestProtocolError):

                await SyncClient(rest).get_changes(
                    access_token=ACCESS_TOKEN,
                    cursor=CURSOR
                )

        assert len(requests) == 1

    asyncio.run(run())


def test_get_changes_cancellation(tmp_path):

    async def run():

        started = asyncio.Event()

        requests = []

        async def handler(request):

            requests.append(request)

            started.set()

            await asyncio.Event().wait()

        async with RestClient(
            make_config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            task = asyncio.create_task(
                SyncClient(rest).get_changes(
                    access_token=ACCESS_TOKEN,
                    cursor=CURSOR
                )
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

                assert len(requests) == 1

            finally:

                if not task.done():

                    task.cancel()

                    await asyncio.gather(
                        task,
                        return_exceptions=True
                    )

    asyncio.run(run())
