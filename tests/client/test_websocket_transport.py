"""Unit tests for the asynchronous WebSocket transport."""

import asyncio

import pytest

from websockets.exceptions import (
    ConnectionClosedError,
    InvalidStatus
)
from websockets.frames import Close
from websockets.http11 import Response
from websockets.datastructures import Headers
from websockets.protocol import State

import Client.websocket as transport_module

from Client.config import ClientConfig
from Client.websocket import (
    WebSocketTransport,
    WebSocketTransportError,
    WebSocketTransportStateError,
    WebSocketTimeoutError,
    WebSocketHandshakeError,
    WebSocketClosedError,
    _NoRedirectConnect
)
from Client.websocket_models import (
    WebSocketProtocolError,
    MAX_INCOMING_MESSAGE_SIZE,
    MAX_OUTGOING_MESSAGE_SIZE
)


TOKEN = "test-access-token"


class FakeConnection:

    def __init__(self):

        self.state = State.OPEN

        self.received = []

        self.sent = []

        self.close_calls = 0

        self.receive_error = None

        self.send_error = None

        self.close_error = None

    async def recv(self):

        if self.receive_error is not None:
            raise self.receive_error

        return self.received.pop(0)

    async def send(self, raw):

        if self.send_error is not None:
            raise self.send_error

        self.sent.append(raw)

    async def close(self):

        self.close_calls += 1

        if self.close_error is not None:
            raise self.close_error

        self.state = State.CLOSED


@pytest.fixture
def config(tmp_path):

    return ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "unused.db",
        test_mode=True
    )


@pytest.fixture
def fake_transport(
    config,
    monkeypatch
):

    connection = FakeConnection()

    calls = []

    async def fake_connect(uri, **kwargs):

        calls.append(
            (uri, kwargs)
        )

        return connection

    monkeypatch.setattr(
        transport_module,
        "_NoRedirectConnect",
        fake_connect
    )

    return (
        WebSocketTransport(config),
        connection,
        calls
    )


def test_initial_state(config):

    transport = WebSocketTransport(config)

    assert not transport.is_open

    assert transport.config is config


def test_open_and_close(fake_transport):

    transport, connection, calls = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        assert transport.is_open

        assert len(calls) == 1

        await transport.aclose()

        assert not transport.is_open

        assert connection.close_calls == 1

    asyncio.run(scenario())


def test_handshake_configuration(fake_transport):

    transport, _, calls = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        uri, options = calls[0]

        assert uri == (
            "ws://127.0.0.1:8001/api/v1/ws"
        )

        assert options["additional_headers"] == {
            "Authorization": f"Bearer {TOKEN}"
        }

        assert options["proxy"] is None

        assert options["open_timeout"] == 10.0

        assert options["close_timeout"] == 5.0

        assert options["ping_interval"] == 20.0

        assert options["ping_timeout"] == 20.0

        assert options["max_size"] == (
            MAX_INCOMING_MESSAGE_SIZE
        )

        assert not options["logger"].propagate

        assert not options["logger"].isEnabledFor(50)

        await transport.aclose()

    asyncio.run(scenario())


def test_secure_endpoint(
    config,
    monkeypatch
):

    secure_config = ClientConfig(
        base_url="https://chat.example.invalid",
        database_path=config.database_path
    )

    calls = []

    async def fake_connect(uri, **kwargs):

        calls.append((uri, kwargs))

        return FakeConnection()

    monkeypatch.setattr(
        transport_module,
        "_NoRedirectConnect",
        fake_connect
    )

    async def scenario():

        transport = WebSocketTransport(
            secure_config
        )

        await transport.open(
            access_token=TOKEN
        )

        uri, options = calls[0]

        assert uri == (
            "wss://chat.example.invalid/api/v1/ws"
        )

        assert "ssl" not in options

        await transport.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "token",
    [
        None,
        "",
        " ",
        "abc def",
        "abc\n",
        "abc\r",
        "abc\t",
        "abc\x00",
        "abc\x7f",
        "abc\u00e9",
        123,
        True,
        []
    ]
)
def test_invalid_access_token(
    fake_transport,
    token
):

    transport, _, calls = fake_transport

    async def scenario():

        with pytest.raises(
            WebSocketProtocolError
        ):
            await transport.open(
                access_token=token
            )

        assert calls == []

        assert not transport.is_open

    asyncio.run(scenario())


def test_duplicate_open(fake_transport):

    transport, _, calls = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        with pytest.raises(
            WebSocketTransportStateError
        ):
            await transport.open(
                access_token=TOKEN
            )

        assert len(calls) == 1

        await transport.aclose()

    asyncio.run(scenario())


def test_close_is_idempotent(fake_transport):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.aclose()

        await transport.open(
            access_token=TOKEN
        )

        await transport.aclose()

        await transport.aclose()

        assert connection.close_calls == 1

    asyncio.run(scenario())


def test_send_before_open(config):

    async def scenario():

        transport = WebSocketTransport(config)

        with pytest.raises(
            WebSocketTransportStateError
        ):
            await transport.send_text("{}")

    asyncio.run(scenario())


def test_receive_before_open(config):

    async def scenario():

        transport = WebSocketTransport(config)

        with pytest.raises(
            WebSocketTransportStateError
        ):
            await transport.receive_text()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        '{"type":"ping"}',
        "Ol\u00e1",
        "\U0001f600"
    ]
)
def test_send_and_receive(
    fake_transport,
    raw
):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        await transport.send_text(raw)

        assert connection.sent == [raw]

        connection.received.append(raw)

        assert await transport.receive_text() == raw

        await transport.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "raw",
    [
        None,
        b"{}",
        bytearray(b"{}"),
        123,
        "\ud800"
    ]
)
def test_invalid_outgoing_text(
    fake_transport,
    raw
):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        with pytest.raises(
            WebSocketProtocolError
        ):
            await transport.send_text(raw)

        assert connection.sent == []

        await transport.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "raw",
    [
        b"{}",
        bytearray(b"{}"),
        None,
        123,
        "\ud800"
    ]
)
def test_invalid_incoming_text(
    fake_transport,
    raw
):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        connection.received.append(raw)

        with pytest.raises(
            WebSocketProtocolError
        ):
            await transport.receive_text()

        connection.received.append("{}")

        assert await transport.receive_text() == "{}"

        await transport.aclose()

    asyncio.run(scenario())


def test_send_size_boundary(fake_transport):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        raw = "x" * MAX_OUTGOING_MESSAGE_SIZE

        await transport.send_text(raw)

        with pytest.raises(
            WebSocketProtocolError
        ):
            await transport.send_text(raw + "x")

        assert connection.sent == [raw]

        await transport.aclose()

    asyncio.run(scenario())


def test_send_size_uses_utf8_bytes(
    fake_transport
):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        raw = "\U0001f600" * 1024

        await transport.send_text(raw)

        with pytest.raises(
            WebSocketProtocolError
        ):
            await transport.send_text(raw + "x")

        assert connection.sent == [raw]

        await transport.aclose()

    asyncio.run(scenario())


def test_receive_size_boundary(fake_transport):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        raw = "x" * MAX_INCOMING_MESSAGE_SIZE

        connection.received.extend([
            raw,
            raw + "x"
        ])

        assert await transport.receive_text() == raw

        with pytest.raises(
            WebSocketProtocolError
        ):
            await transport.receive_text()

        await transport.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            TimeoutError("sensitive timeout"),
            WebSocketTimeoutError
        ),
        (
            OSError("sensitive network error"),
            WebSocketTransportError
        )
    ]
)
def test_connection_failure(
    config,
    monkeypatch,
    error,
    expected
):

    async def fail(uri, **kwargs):

        raise error

    monkeypatch.setattr(
        transport_module,
        "_NoRedirectConnect",
        fail
    )

    async def scenario():

        transport = WebSocketTransport(config)

        with pytest.raises(expected) as captured:

            await transport.open(
                access_token=TOKEN
            )

        assert "sensitive" not in str(
            captured.value
        )

        assert TOKEN not in str(
            captured.value
        )

        assert not transport.is_open

        await transport.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status_code",
    [301, 302, 307, 308, 401, 403, 429, 503]
)
def test_http_handshake_rejection(
    config,
    monkeypatch,
    status_code
):

    response = Response(
        status_code,
        "Sensitive response",
        Headers()
    )

    async def fail(uri, **kwargs):

        raise InvalidStatus(response)

    monkeypatch.setattr(
        transport_module,
        "_NoRedirectConnect",
        fail
    )

    async def scenario():

        transport = WebSocketTransport(config)

        with pytest.raises(
            WebSocketHandshakeError
        ) as captured:

            await transport.open(
                access_token=TOKEN
            )

        assert captured.value.status_code == (
            status_code
        )

        assert "Sensitive" not in str(
            captured.value
        )

        assert not transport.is_open

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status_code",
    [301, 302, 303, 307, 308]
)
@pytest.mark.parametrize(
    "location",
    [
        "ws://127.0.0.1:8001/other",
        "wss://other.example.invalid/ws"
    ]
)
def test_redirect_policy(
    status_code,
    location
):

    response = Response(
        status_code,
        "Redirect",
        Headers({
            "Location": location
        })
    )

    error = InvalidStatus(response)

    connector = _NoRedirectConnect(
        "ws://127.0.0.1:8001/api/v1/ws",
        proxy=None
    )

    assert connector.process_redirect(
        error
    ) is error


@pytest.mark.parametrize(
    "code",
    [
        1001,
        1003,
        1008,
        1009,
        1011,
        1013,
        4401,
        4408
    ]
)
def test_receive_close_codes(
    fake_transport,
    code
):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        connection.receive_error = (
            ConnectionClosedError(
                Close(code, "Sensitive reason"),
                None
            )
        )

        connection.state = State.CLOSED

        with pytest.raises(
            WebSocketClosedError
        ) as captured:

            await transport.receive_text()

        assert captured.value.code == code

        assert captured.value.received_code == code

        assert captured.value.sent_code is None

        assert "Sensitive" not in str(
            captured.value
        )

        assert not transport.is_open

        await transport.aclose()

    asyncio.run(scenario())


def test_abnormal_disconnect(fake_transport):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        connection.receive_error = (
            ConnectionClosedError(
                None,
                None
            )
        )

        with pytest.raises(
            WebSocketClosedError
        ) as captured:

            await transport.receive_text()

        assert captured.value.code == 1006

        assert captured.value.received_code is None

        await transport.aclose()

    asyncio.run(scenario())


def test_send_closed_connection(fake_transport):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        connection.send_error = (
            ConnectionClosedError(
                Close(4401, ""),
                None
            )
        )

        with pytest.raises(
            WebSocketClosedError
        ) as captured:

            await transport.send_text("{}")

        assert captured.value.code == 4401

        await transport.aclose()

    asyncio.run(scenario())


def test_receive_network_failure(fake_transport):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        connection.receive_error = OSError(
            "Sensitive data"
        )

        with pytest.raises(
            WebSocketTransportError
        ) as captured:

            await transport.receive_text()

        assert "Sensitive" not in str(
            captured.value
        )

        await transport.aclose()

    asyncio.run(scenario())


def test_send_network_failure(fake_transport):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        connection.send_error = OSError(
            "Sensitive data"
        )

        with pytest.raises(
            WebSocketTransportError
        ) as captured:

            await transport.send_text("{}")

        assert "Sensitive" not in str(
            captured.value
        )

        await transport.aclose()

    asyncio.run(scenario())


def test_close_failure_can_be_retried(
    fake_transport
):

    transport, connection, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        connection.close_error = OSError(
            "Sensitive data"
        )

        with pytest.raises(
            WebSocketTransportError
        ):
            await transport.aclose()

        connection.close_error = None

        await transport.aclose()

        assert not transport.is_open

        assert connection.close_calls == 2

    asyncio.run(scenario())


def test_concurrent_receive_is_rejected(
    fake_transport
):

    transport, connection, _ = fake_transport

    async def scenario():

        started = asyncio.Event()

        release = asyncio.Event()

        async def receive():

            started.set()

            await release.wait()

            return "{}"

        connection.recv = receive

        await transport.open(
            access_token=TOKEN
        )

        task = asyncio.create_task(
            transport.receive_text()
        )

        await started.wait()

        try:

            with pytest.raises(
                WebSocketTransportStateError
            ):
                await transport.receive_text()

        finally:

            release.set()

            assert await task == "{}"

            await transport.aclose()

    asyncio.run(scenario())


def test_receive_cancellation_releases_state(
    fake_transport
):

    transport, connection, _ = fake_transport

    async def scenario():

        started = asyncio.Event()

        release = asyncio.Event()

        async def receive():

            started.set()

            await release.wait()

            return "{}"

        original_receive = connection.recv

        connection.recv = receive

        await transport.open(
            access_token=TOKEN
        )

        task = asyncio.create_task(
            transport.receive_text()
        )

        await started.wait()

        task.cancel()

        with pytest.raises(
            asyncio.CancelledError
        ):
            await task

        connection.recv = original_receive

        connection.received.append("{}")

        assert await transport.receive_text() == "{}"

        await transport.aclose()

    asyncio.run(scenario())


def test_concurrent_sends_are_serialized(
    fake_transport
):

    transport, connection, _ = fake_transport

    async def scenario():

        active = 0

        maximum_active = 0

        async def send(raw):

            nonlocal active, maximum_active

            active += 1

            maximum_active = max(
                active,
                maximum_active
            )

            try:

                await asyncio.sleep(0)

                connection.sent.append(raw)

            finally:

                active -= 1

        connection.send = send

        await transport.open(
            access_token=TOKEN
        )

        await asyncio.gather(
            *(
                transport.send_text(str(number))
                for number in range(20)
            )
        )

        assert maximum_active == 1

        assert len(connection.sent) == 20

        await transport.aclose()

    asyncio.run(scenario())


def test_open_cancellation(
    config,
    monkeypatch
):

    async def scenario():

        started = asyncio.Event()

        release = asyncio.Event()

        async def connect_pending(uri, **kwargs):

            started.set()

            await release.wait()

            return FakeConnection()

        monkeypatch.setattr(
            transport_module,
            "_NoRedirectConnect",
            connect_pending
        )

        transport = WebSocketTransport(config)

        task = asyncio.create_task(
            transport.open(
                access_token=TOKEN
            )
        )

        await started.wait()

        task.cancel()

        with pytest.raises(
            asyncio.CancelledError
        ):
            await task

        assert not transport.is_open

        await transport.aclose()

    asyncio.run(scenario())


def test_transport_does_not_create_database(
    fake_transport
):

    transport, _, _ = fake_transport

    async def scenario():

        await transport.open(
            access_token=TOKEN
        )

        await transport.aclose()

        assert not transport.config.database_path.exists()

    asyncio.run(scenario())
