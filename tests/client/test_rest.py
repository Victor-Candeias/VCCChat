import asyncio
import json

import httpx
import pytest

from Client.config import ClientConfig

from Client.rest import (
    RestClient,
    RestError,
    RestHTTPError,
    RestProtocolError,
    RestTransportError,
    RestTimeoutError
)


@pytest.fixture
def config(tmp_path):

    return ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "client.db",
        test_mode=True
    )


def create_client(config, handler):

    return RestClient(
        config,
        transport=httpx.MockTransport(handler)
    )


def test_get_request(config):

    def handler(request):

        assert request.method == "GET"

        assert request.url.host == "127.0.0.1"
        assert request.url.port == 8001

        assert request.url.path == \
            "/api/v1/sync/changes"

        assert request.url.params["cursor"] == \
            "opaque-cursor"

        assert request.url.params["limit"] == "50"

        assert request.headers["Authorization"] == \
            "Bearer test-access-token"

        assert request.headers["Accept"] == \
            "application/json"

        return httpx.Response(
            200,
            json={
                "items": [],
                "next_cursor": "next-cursor",
                "has_more": False
            }
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            result = await client.get(
                "/sync/changes",
                access_token="test-access-token",
                params={
                    "cursor": "opaque-cursor",
                    "limit": 50
                }
            )

        assert result == {
            "items": [],
            "next_cursor": "next-cursor",
            "has_more": False
        }

    asyncio.run(run())


def test_post_request(config):

    def handler(request):

        assert request.method == "POST"

        assert request.url.path == \
            "/api/v1/auth/login"

        assert "Authorization" not in request.headers

        assert json.loads(request.content) == {
            "username": "test-user",
            "password": "test-password"
        }

        return httpx.Response(
            200,
            json={
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_in": 900
            }
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            result = await client.post(
                "/auth/login",
                payload={
                    "username": "test-user",
                    "password": "test-password"
                }
            )

        assert result["access_token"] == "access-token"

        assert result["refresh_token"] == "refresh-token"

    asyncio.run(run())


def test_request_timeouts(config):

    def handler(request):

        timeouts = request.extensions["timeout"]

        assert timeouts["connect"] == 10.0
        assert timeouts["read"] == 15.0
        assert timeouts["write"] == 15.0
        assert timeouts["pool"] == 15.0

        return httpx.Response(
            200,
            json={"status": "ok"}
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            await client.get("/health")

    asyncio.run(run())


@pytest.mark.parametrize(
    "status_code",
    [
        400,
        401,
        403,
        404,
        410,
        422,
        429,
        500,
        503,
        302
    ]
)
def test_http_errors(config, status_code):

    calls = []

    def handler(request):

        calls.append(request.url)

        return httpx.Response(
            status_code,
            headers={
                "Retry-After": "30",
                "Location": "https://external.example.com"
            },
            json={
                "detail": "sensitive-server-response"
            }
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            with pytest.raises(RestHTTPError) as error:

                await client.get(
                    "/sync/checkpoint",
                    access_token="sensitive-token"
                )

            assert error.value.status_code == status_code

            assert error.value.retry_after == "30"

            assert "sensitive-token" not in str(
                error.value
            )

            assert "sensitive-server-response" not in str(
                error.value
            )

        assert len(calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "content",
    [
        b"{",
        b"[]",
        b"null",
        b"",
        b'{"value": NaN}'
    ]
)
def test_invalid_response(config, content):

    def handler(request):

        return httpx.Response(
            200,
            content=content
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            with pytest.raises(RestProtocolError):

                await client.get("/sync/checkpoint")

    asyncio.run(run())


@pytest.mark.parametrize(
    ("exception_type", "expected_type"),
    [
        (
            httpx.ReadTimeout,
            RestTimeoutError
        ),
        (
            httpx.ConnectError,
            RestTransportError
        ),
        (
            httpx.RemoteProtocolError,
            RestTransportError
        )
    ]
)
def test_transport_errors(
    config,
    exception_type,
    expected_type
):

    calls = []

    def handler(request):

        calls.append(request)

        raise exception_type(
            "sensitive-transport-details",
            request=request
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            with pytest.raises(expected_type) as error:

                await client.get("/sync/checkpoint")

            assert "sensitive-transport-details" not in str(
                error.value
            )

        assert len(calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "path",
    [
        "https://external.example.com",
        "//external.example.com",
        "/../auth",
        "/sync/../health",
        "/sync?x=1",
        "/sync#fragment",
        "/sync/%2e%2e",
        "/sync\\test"
    ]
)
def test_invalid_paths(config, path):

    def handler(request):

        pytest.fail(
            "Invalid path reached HTTP transport"
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            with pytest.raises(
                ValueError,
                match="Invalid API path"
            ):

                await client.get(path)

    asyncio.run(run())


@pytest.mark.parametrize(
    "token",
    [
        "",
        "invalid token",
        "token\r\nheader",
        "token-é",
        42
    ]
)
def test_invalid_access_token(config, token):

    def handler(request):

        pytest.fail(
            "Invalid token reached HTTP transport"
        )

    async def run():

        async with create_client(
            config, handler
        ) as client:

            with pytest.raises(
                ValueError,
                match="Invalid access token"
            ):

                await client.get(
                    "/sync/checkpoint",
                    access_token=token
                )

    asyncio.run(run())


def test_client_lifecycle(config):

    def handler(request):

        return httpx.Response(
            200,
            json={"status": "ok"}
        )

    async def run():

        client = create_client(config, handler)

        with pytest.raises(
            RestError,
            match="REST client is not open"
        ):

            await client.get("/health")

        async with client:

            inner = client._client

            assert inner is not None

            with pytest.raises(
                RestError,
                match="REST client already open"
            ):

                await client.__aenter__()

            result = await client.get("/health")

            assert result == {"status": "ok"}

        assert inner.is_closed

        assert client._client is None

        await client.aclose()

        with pytest.raises(RestError):

            await client.get("/health")

    asyncio.run(run())


def test_client_closes_on_exception(config):

    def handler(request):

        pytest.fail("Unexpected HTTP request")

    async def run():

        client = create_client(config, handler)

        with pytest.raises(
            RuntimeError,
            match="Simulated failure"
        ):

            async with client:

                inner = client._client

                raise RuntimeError(
                    "Simulated failure"
                )

        assert inner.is_closed

        assert client._client is None

    asyncio.run(run())
