"""Incremental conversation reconciliation tests."""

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


ACCESS_TOKEN = "test-reconciliation-access-token"

CONVERSATION_ID = (
    "550e8400-e29b-41d4-a716-446655440000"
)

OTHER_CONVERSATION_ID = (
    "550e8400-e29b-41d4-a716-446655440001"
)

USER_ID = (
    "660e8400-e29b-41d4-a716-446655440002"
)

TIMESTAMP = "2026-12-10T01:00:00Z"


def make_config(tmp_path, *, page_size=50):

    return ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "reconciliation.db",
        page_size=page_size,
        test_mode=True
    )


def conversation_payload(
    conversation_id=CONVERSATION_ID
):

    return {
        "id": conversation_id,
        "type": "group",
        "name": "Reconciliation test",
        "created_by": USER_ID,
        "created_at": TIMESTAMP
    }


def create_rest(tmp_path, handler):

    return RestClient(
        make_config(tmp_path),
        transport=httpx.MockTransport(handler)
    )


@pytest.mark.parametrize(
    "uppercase",
    [False, True],
    ids=["canonical", "uppercase"]
)
def test_get_conversation_valid(
    tmp_path,
    uppercase
):

    requests = []

    requested_id = (
        CONVERSATION_ID.upper()
        if uppercase
        else CONVERSATION_ID
    )

    def handler(request):

        requests.append(request)

        assert request.method == "GET"

        assert request.url.path == (
            f"/api/v1/conversations/{CONVERSATION_ID}"
        )

        assert request.headers["Authorization"] == (
            f"Bearer {ACCESS_TOKEN}"
        )

        assert not request.url.params

        return httpx.Response(
            200,
            json=conversation_payload(requested_id)
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            result = await SyncClient(
                rest
            ).get_conversation(
                conversation_id=requested_id,
                access_token=ACCESS_TOKEN
            )

            assert result == conversation_payload()

        assert len(requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "conversation_id",
    [
        None,
        "",
        42,
        [],
        "invalid",
        CONVERSATION_ID.replace("-", ""),
        "{" + CONVERSATION_ID + "}",
        "urn:uuid:" + CONVERSATION_ID
    ]
)
def test_get_conversation_invalid_id(
    tmp_path,
    conversation_id
):

    def handler(request):

        pytest.fail(
            "Unexpected HTTP request"
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(
                ValueError,
                match="Invalid conversation ID"
            ):

                await SyncClient(
                    rest
                ).get_conversation(
                    conversation_id=conversation_id,
                    access_token=ACCESS_TOKEN
                )

    asyncio.run(run())


@pytest.mark.parametrize(
    "access_token",
    [None, "", 42, []]
)
def test_get_conversation_invalid_token(
    tmp_path,
    access_token
):

    def handler(request):

        pytest.fail(
            "Unexpected HTTP request"
        )

    async def run():

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(
                ValueError,
                match="Access token required"
            ):

                await SyncClient(
                    rest
                ).get_conversation(
                    conversation_id=CONVERSATION_ID,
                    access_token=access_token
                )

    asyncio.run(run())


@pytest.mark.parametrize(
    "case",
    [
        "wrong-conversation",
        "missing-field",
        "invalid-type",
        "invalid-json"
    ]
)
def test_get_conversation_invalid_response(
    tmp_path,
    case
):

    requests = []

    def handler(request):

        requests.append(request)

        payload = conversation_payload()

        if case == "wrong-conversation":

            payload["id"] = OTHER_CONVERSATION_ID

        elif case == "missing-field":

            del payload["created_by"]

        elif case == "invalid-type":

            payload["type"] = "unsupported"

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

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(
                RestProtocolError
            ) as error:

                await SyncClient(
                    rest
                ).get_conversation(
                    conversation_id=CONVERSATION_ID,
                    access_token=ACCESS_TOKEN
                )

            if case == "wrong-conversation":

                assert str(error.value) == (
                    "Conversation response ID mismatch"
                )

        assert len(requests) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "status_code",
    [400, 401, 403, 404, 410, 429, 500, 503]
)
def test_get_conversation_http_error(
    tmp_path,
    status_code
):

    requests = []

    def handler(request):

        requests.append(request)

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

                await SyncClient(
                    rest
                ).get_conversation(
                    conversation_id=CONVERSATION_ID,
                    access_token=ACCESS_TOKEN
                )

            assert (
                error.value.status_code
                == status_code
            )

            assert ACCESS_TOKEN not in str(
                error.value
            )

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
def test_get_conversation_transport_error(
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

        async with create_rest(
            tmp_path,
            handler
        ) as rest:

            with pytest.raises(expected_error):

                await SyncClient(
                    rest
                ).get_conversation(
                    conversation_id=CONVERSATION_ID,
                    access_token=ACCESS_TOKEN
                )

        assert len(requests) == 1

    asyncio.run(run())
