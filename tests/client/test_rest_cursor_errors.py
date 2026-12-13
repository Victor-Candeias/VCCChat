"""SEC-001 REST cursor error classification regression tests."""

import asyncio
import json

import httpx
import pytest

from Client.config import ClientConfig
from Client.rest import (
    RestClient,
    RestHTTPError,
    RestTimeoutError,
    RestTransportError,
    SyncCursorError,
)


INVALID = "Invalid synchronization cursor"
EXPIRED = "Synchronization cursor expired"
CHANGES = "/sync/changes"


def config(tmp_path):
    return ClientConfig.from_env({
        "VCCCHAT_TEST_URL": "http://127.0.0.1:8001",
        "VCCCHAT_CLIENT_DATABASE_PATH":
            str(tmp_path / "unused-client.db"),
    })


def body(value):
    return json.dumps(value).encode("utf-8")


INVALID_BODY = body({"detail": INVALID})
EXPIRED_BODY = body({"detail": EXPIRED})

EXACT_LIMIT = INVALID_BODY.ljust(4096, b" ")
OVER_LIMIT = INVALID_BODY.ljust(4097, b" ")

GENERIC = RestHTTPError
SPECIAL = SyncCursorError

CASES = [
    (
        "invalid", "GET", CHANGES, 400,
        INVALID_BODY, SPECIAL
    ),
    (
        "expired", "GET", CHANGES, 410,
        EXPIRED_BODY, SPECIAL
    ),
    (
        "wrong-detail-400", "GET", CHANGES, 400,
        EXPIRED_BODY, GENERIC
    ),
    (
        "wrong-detail-410", "GET", CHANGES, 410,
        INVALID_BODY, GENERIC
    ),
    (
        "unauthorized", "GET", CHANGES, 401,
        INVALID_BODY, GENERIC
    ),
    (
        "forbidden", "GET", CHANGES, 403,
        INVALID_BODY, GENERIC
    ),
    (
        "rate-limit", "GET", CHANGES, 429,
        INVALID_BODY, GENERIC
    ),
    (
        "server-error", "GET", CHANGES, 500,
        INVALID_BODY, GENERIC
    ),
    (
        "wrong-checkpoint-endpoint",
        "GET", "/sync/checkpoint", 400,
        INVALID_BODY, GENERIC
    ),
    (
        "wrong-conversations-endpoint",
        "GET", "/sync/conversations", 410,
        EXPIRED_BODY, GENERIC
    ),
    (
        "wrong-http-method", "POST", CHANGES, 400,
        INVALID_BODY, GENERIC
    ),
    (
        "null-json", "GET", CHANGES, 400,
        b"null", GENERIC
    ),
    (
        "array-json", "GET", CHANGES, 400,
        body([{"detail": INVALID}]), GENERIC
    ),
    (
        "array-detail", "GET", CHANGES, 400,
        body({"detail": [INVALID]}), GENERIC
    ),
    (
        "malformed-json", "GET", CHANGES, 400,
        b"{invalid", GENERIC
    ),
    (
        "missing-detail", "GET", CHANGES, 400,
        b"{}", GENERIC
    ),
    (
        "exact-body-limit", "GET", CHANGES, 400,
        EXACT_LIMIT, SPECIAL
    ),
    (
        "above-body-limit", "GET", CHANGES, 400,
        OVER_LIMIT, GENERIC
    ),
    (
        "nonexact-detail", "GET", CHANGES, 400,
        body({"detail": INVALID + " "}), GENERIC
    ),
]


@pytest.mark.parametrize(
    "label,method,path,status,payload,expected",
    CASES,
    ids=[case[0] for case in CASES]
)
def test_cursor_error_classification(
    tmp_path, label, method, path,
    status, payload, expected
):
    requests = []

    async def handler(request):
        requests.append(request)

        assert request.method == method
        assert request.url.path == "/api/v1" + path
        assert request.url.port == 8001

        assert (
            request.headers.get("Authorization")
            == "Bearer synthetic-access-token"
        )

        return httpx.Response(
            status,
            content=payload,
            headers={
                "Content-Type": "application/json",
                "Retry-After": "7",
            }
        )

    async def scenario():
        async with RestClient(
            config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            with pytest.raises(expected) as error:
                if method == "POST":
                    await rest.post(
                        path,
                        payload={},
                        access_token="synthetic-access-token"
                    )
                else:
                    await rest.get(
                        path,
                        access_token="synthetic-access-token"
                    )

            assert type(error.value) is expected
            assert isinstance(error.value, RestHTTPError)
            assert error.value.status_code == status
            assert error.value.retry_after == "7"

            assert str(error.value) == (
                f"HTTP request failed: {status}"
            )

    asyncio.run(scenario())

    assert len(requests) == 1


def test_success_response_not_classified(tmp_path):
    payload = {"detail": INVALID}

    async def handler(request):
        return httpx.Response(200, json=payload)

    async def scenario():
        async with RestClient(
            config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:
            assert await rest.get(CHANGES) == payload

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "transport_error,expected",
    [
        (httpx.ReadTimeout, RestTimeoutError),
        (httpx.ConnectError, RestTransportError),
    ]
)
def test_transport_errors_not_classified(
    tmp_path, transport_error, expected
):
    async def handler(request):
        raise transport_error(
            "Synthetic transport error",
            request=request
        )

    async def scenario():
        async with RestClient(
            config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            with pytest.raises(expected) as error:
                await rest.get(CHANGES)

            assert type(error.value) is expected
            assert not isinstance(error.value, SyncCursorError)

    asyncio.run(scenario())


def test_cancellation_not_classified(tmp_path):
    async def scenario():
        started = asyncio.Event()
        gate = asyncio.Event()

        async def handler(request):
            started.set()
            await gate.wait()

            return httpx.Response(
                400, json={"detail": INVALID}
            )

        async with RestClient(
            config(tmp_path),
            transport=httpx.MockTransport(handler)
        ) as rest:

            task = asyncio.create_task(rest.get(CHANGES))

            try:
                await asyncio.wait_for(
                    started.wait(), timeout=5
                )

                task.cancel()

                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, timeout=5)

                assert task.cancelled()

            finally:
                gate.set()

                if not task.done():
                    task.cancel()

                    await asyncio.gather(
                        task, return_exceptions=True
                    )

    asyncio.run(scenario())
