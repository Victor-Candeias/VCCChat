"""Application authentication tests for the WebSocket client."""

import asyncio
import json

from uuid import uuid4

import pytest

import Client.websocket as websocket_module

from Client.config import ClientConfig
from Client.websocket import (
    WebSocketClient,
    WebSocketAuthenticationError,
    WebSocketConfirmationTimeoutError,
    WebSocketHandshakeError,
    WebSocketClosedError,
    WebSocketTransportError,
    WebSocketTransportStateError
)
from Client.websocket_models import (
    WebSocketProtocolError
)


TOKEN = "test-access-token"

TIMESTAMP = "2026-12-10T08:00:00+00:00"

USER_ID = str(uuid4())

OTHER_USER_ID = str(uuid4())

CONNECTION_ID = str(uuid4())


def event(event_type, data):

    return json.dumps({
        "type": event_type,
        "event_id": str(uuid4()),
        "timestamp": TIMESTAMP,
        "data": data
    })


def established(
    user_id=USER_ID,
    connection_id=CONNECTION_ID
):

    return event(
        "connection.established",
        {
            "user_id": user_id,
            "connection_id": connection_id
        }
    )


def message_created():

    return event(
        "message.created",
        {
            "id": str(uuid4()),
            "conversation_id": str(uuid4()),
            "sender_id": str(uuid4()),
            "client_message_id": str(uuid4()),
            "content": "Private test message",
            "message_type": "text",
            "created_at": TIMESTAMP,
            "deleted_at": None
        }
    )


class FakeTransport:

    def __init__(self):

        self.is_open = False

        self.incoming = asyncio.Queue()

        self.open_calls = []

        self.sent = []

        self.close_calls = 0

        self.open_error = None

        self.receive_error = None

        self.send_error = None

        self.close_error = None

        self.receiving = asyncio.Event()

    async def open(self, *, access_token):

        self.open_calls.append(access_token)

        if self.open_error is not None:
            raise self.open_error

        self.is_open = True

    async def receive_text(self):

        self.receiving.set()

        if self.receive_error is not None:
            raise self.receive_error

        return await self.incoming.get()

    async def send_text(self, raw):

        if self.send_error is not None:
            raise self.send_error

        self.sent.append(raw)

    async def aclose(self):

        self.close_calls += 1

        if self.close_error is not None:
            raise self.close_error

        self.is_open = False

    def queue(self, *messages):

        for raw in messages:
            self.incoming.put_nowait(raw)


@pytest.fixture
def config(tmp_path):

    return ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "unused.db",
        connect_timeout=0.1,
        test_mode=True
    )


@pytest.fixture
def client_and_transport(
    config,
    monkeypatch
):

    transport = FakeTransport()

    monkeypatch.setattr(
        websocket_module,
        "WebSocketTransport",
        lambda config: transport
    )

    return (
        WebSocketClient(config),
        transport
    )


async def connect_client(
    client,
    user_id=USER_ID
):

    await client.connect(
        access_token=TOKEN,
        expected_user_id=user_id
    )


def assert_disconnected(client):

    assert not client.is_connected

    assert client.connection_id is None

    assert client.user_id is None

    assert not client.pending_sync


def test_initial_state(client_and_transport):

    client, transport = client_and_transport

    assert_disconnected(client)

    assert not transport.is_open


def test_valid_connection(client_and_transport):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(established())

        await connect_client(client)

        assert client.is_connected

        assert client.user_id == USER_ID

        assert client.connection_id == CONNECTION_ID

        assert transport.open_calls == [TOKEN]

        assert not client.pending_sync

        await client.aclose()

        assert_disconnected(client)

    asyncio.run(scenario())


def test_transport_open_is_not_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        task = asyncio.create_task(
            connect_client(client)
        )

        try:

            await transport.receiving.wait()

            assert transport.is_open

            assert_disconnected(client)

            transport.queue(established())

            await task

            assert client.is_connected

        finally:

            if not task.done():
                task.cancel()

                await asyncio.gather(
                    task,
                    return_exceptions=True
                )

            await client.aclose()

    asyncio.run(scenario())


def test_user_identity_mismatch(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            established(user_id=OTHER_USER_ID)
        )

        with pytest.raises(
            WebSocketAuthenticationError,
            match="identity mismatch"
        ) as captured:

            await connect_client(client)

        assert OTHER_USER_ID not in str(
            captured.value
        )

        assert TOKEN not in str(captured.value)

        assert_disconnected(client)

        assert not transport.is_open

        assert transport.close_calls == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "user_id",
    [
        None,
        "",
        " ",
        "invalid",
        123,
        True,
        [],
        {},
        USER_ID.replace("-", ""),
        "{" + USER_ID + "}"
    ]
)
def test_invalid_expected_user(
    client_and_transport,
    user_id
):

    client, transport = client_and_transport

    async def scenario():

        with pytest.raises(
            WebSocketAuthenticationError
        ):

            await connect_client(
                client,
                user_id
            )

        assert transport.open_calls == []

        assert_disconnected(client)

    asyncio.run(scenario())


def test_uppercase_user_id(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(established())

        await connect_client(
            client,
            USER_ID.upper()
        )

        assert client.user_id == USER_ID

        await client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "field",
    ["user_id", "connection_id"]
)
def test_missing_confirmation_field(
    client_and_transport,
    field
):

    client, transport = client_and_transport

    async def scenario():

        data = {
            "user_id": USER_ID,
            "connection_id": CONNECTION_ID
        }

        del data[field]

        transport.queue(
            event(
                "connection.established",
                data
            )
        )

        with pytest.raises(
            WebSocketProtocolError
        ):
            await connect_client(client)

        assert_disconnected(client)

        assert not transport.is_open

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "connection_id",
    [
        None,
        "",
        "invalid",
        123,
        "00000000-0000-0000-0000-000000000000"
    ]
)
def test_invalid_connection_id(
    client_and_transport,
    connection_id
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            established(
                connection_id=connection_id
            )
        )

        with pytest.raises(
            WebSocketProtocolError
        ):
            await connect_client(client)

        assert_disconnected(client)

        assert not transport.is_open

    asyncio.run(scenario())


def test_confirmation_timeout(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        with pytest.raises(
            WebSocketConfirmationTimeoutError
        ):
            await connect_client(client)

        assert_disconnected(client)

        assert not transport.is_open

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_notification_before_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            message_created(),
            established()
        )

        await connect_client(client)

        assert client.is_connected

        assert client.pending_sync

        assert client.take_pending_sync()

        assert not client.pending_sync

        assert not client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_multiple_early_notifications_are_coalesced(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            *(
                message_created()
                for _ in range(20)
            ),
            established()
        )

        await connect_client(client)

        assert client.take_pending_sync()

        assert not client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_unknown_notification_before_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            event(
                "future.notification",
                {"value": "example"}
            ),
            established()
        )

        await connect_client(client)

        assert client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_pending_signal_discarded_on_identity_mismatch(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            message_created(),
            established(
                user_id=OTHER_USER_ID
            )
        )

        with pytest.raises(
            WebSocketAuthenticationError
        ):
            await connect_client(client)

        assert_disconnected(client)

        with pytest.raises(
            WebSocketTransportStateError
        ):
            client.take_pending_sync()

        transport.queue(established())

        await connect_client(client)

        assert not client.pending_sync

        await client.aclose()

    asyncio.run(scenario())


def test_ping_before_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    ping_id = str(uuid4())

    async def scenario():

        transport.queue(
            event(
                "ping",
                {"ping_id": ping_id}
            ),
            established()
        )

        await connect_client(client)

        assert len(transport.sent) == 1

        assert json.loads(
            transport.sent[0]
        ) == {
            "type": "pong",
            "data": {
                "ping_id": ping_id
            }
        }

        assert not client.pending_sync

        await client.aclose()

    asyncio.run(scenario())


def test_pong_before_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            event("pong", {}),
            established()
        )

        await connect_client(client)

        assert client.is_connected

        assert not client.pending_sync

        assert transport.sent == []

        await client.aclose()

    asyncio.run(scenario())


def test_server_error_before_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            event(
                "error",
                {
                    "code": "invalid_json",
                    "message": "PRIVATE-SERVER-DATA"
                }
            )
        )

        with pytest.raises(
            WebSocketProtocolError
        ) as captured:

            await connect_client(client)

        assert "PRIVATE-SERVER-DATA" not in str(
            captured.value
        )

        assert_disconnected(client)

        assert not transport.is_open

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{",
        "[]",
        "null",
        b"{}",
        '{"type":"connection.established"}'
    ]
)
def test_malformed_confirmation(
    client_and_transport,
    raw
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(raw)

        with pytest.raises(
            WebSocketProtocolError
        ):
            await connect_client(client)

        assert_disconnected(client)

        assert not transport.is_open

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status_code",
    [401, 403, 429, 503]
)
def test_http_handshake_failure(
    client_and_transport,
    status_code
):

    client, transport = client_and_transport

    async def scenario():

        transport.open_error = (
            WebSocketHandshakeError(status_code)
        )

        with pytest.raises(
            WebSocketHandshakeError
        ) as captured:

            await connect_client(client)

        assert captured.value.status_code == (
            status_code
        )

        assert_disconnected(client)

        assert not transport.is_open

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "code",
    [
        1000,
        1001,
        1008,
        1011,
        1013,
        4401,
        4408,
        1006
    ]
)
def test_connection_closed_before_confirmation(
    client_and_transport,
    code
):

    client, transport = client_and_transport

    async def scenario():

        transport.receive_error = (
            WebSocketClosedError(
                received_code=(
                    None
                    if code == 1006
                    else code
                ),
                sent_code=None
            )
        )

        with pytest.raises(
            WebSocketClosedError
        ) as captured:

            await connect_client(client)

        assert captured.value.code == code

        assert_disconnected(client)

        assert not transport.is_open

    asyncio.run(scenario())


def test_heartbeat_send_failure(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.send_error = (
            WebSocketTransportError(
                "WebSocket send failed"
            )
        )

        transport.queue(
            event(
                "ping",
                {"ping_id": str(uuid4())}
            )
        )

        with pytest.raises(
            WebSocketTransportError
        ):
            await connect_client(client)

        assert_disconnected(client)

        assert not transport.is_open

    asyncio.run(scenario())


def test_duplicate_connect(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(established())

        await connect_client(client)

        with pytest.raises(
            WebSocketTransportStateError
        ):
            await connect_client(client)

        assert client.is_connected

        assert len(transport.open_calls) == 1

        await client.aclose()

    asyncio.run(scenario())


def test_concurrent_connect(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(established())

        results = await asyncio.gather(
            connect_client(client),
            connect_client(client),
            return_exceptions=True
        )

        assert results.count(None) == 1

        assert sum(
            isinstance(
                result,
                WebSocketTransportStateError
            )
            for result in results
        ) == 1

        assert len(transport.open_calls) == 1

        await client.aclose()

    asyncio.run(scenario())


def test_close_is_idempotent(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await client.aclose()

        transport.queue(established())

        await connect_client(client)

        await client.aclose()

        await client.aclose()

        assert transport.close_calls == 1

        assert_disconnected(client)

    asyncio.run(scenario())


def test_reconnect_after_explicit_close(
    client_and_transport
):

    client, transport = client_and_transport

    new_connection_id = str(uuid4())

    async def scenario():

        transport.queue(established())

        await connect_client(client)

        await client.aclose()

        transport.queue(
            established(
                connection_id=new_connection_id
            )
        )

        await connect_client(client)

        assert client.connection_id == (
            new_connection_id
        )

        assert client.is_connected

        assert len(transport.open_calls) == 2

        await client.aclose()

    asyncio.run(scenario())


def test_account_change_after_close(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            message_created(),
            established()
        )

        await connect_client(client)

        assert client.pending_sync

        await client.aclose()

        transport.queue(
            established(
                user_id=OTHER_USER_ID,
                connection_id=str(uuid4())
            )
        )

        await connect_client(
            client,
            OTHER_USER_ID
        )

        assert client.user_id == OTHER_USER_ID

        assert not client.pending_sync

        await client.aclose()

    asyncio.run(scenario())


def test_cancel_connection_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        task = asyncio.create_task(
            connect_client(client)
        )

        await transport.receiving.wait()

        task.cancel()

        with pytest.raises(
            asyncio.CancelledError
        ):
            await task

        assert_disconnected(client)

        assert not transport.is_open

        assert transport.close_calls == 1

        transport.queue(established())

        await connect_client(client)

        assert client.is_connected

        await client.aclose()

    asyncio.run(scenario())


def test_pending_signal_requires_confirmation(
    client_and_transport
):

    client, _ = client_and_transport

    with pytest.raises(
        WebSocketTransportStateError
    ):
        client.take_pending_sync()


def test_transport_disconnected_after_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(established())

        await connect_client(client)

        transport.is_open = False

        assert_disconnected(client)

        await client.aclose()

    asyncio.run(scenario())


def test_close_failure_requires_retry(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(established())

        await connect_client(client)

        transport.close_error = (
            WebSocketTransportError(
                "Close failed"
            )
        )

        with pytest.raises(
            WebSocketTransportError
        ):
            await client.aclose()

        assert_disconnected(client)

        with pytest.raises(
            WebSocketTransportStateError
        ):
            await connect_client(client)

        transport.close_error = None

        await client.aclose()

        assert not transport.is_open

        assert transport.close_calls == 2

    asyncio.run(scenario())


def test_cleanup_failure_preserves_primary_error(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            established(
                user_id=OTHER_USER_ID
            )
        )

        transport.close_error = (
            WebSocketTransportError(
                "PRIVATE-CLEANUP-DETAIL"
            )
        )

        with pytest.raises(
            WebSocketAuthenticationError
        ) as captured:

            await connect_client(client)

        notes = getattr(
            captured.value,
            "__notes__",
            []
        )

        assert notes == [
            "WebSocket cleanup failed; close must be retried"
        ]

        assert_disconnected(client)

        transport.close_error = None

        await client.aclose()

        assert not transport.is_open

    asyncio.run(scenario())


def test_failed_connection_can_be_retried(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            established(
                user_id=OTHER_USER_ID
            )
        )

        with pytest.raises(
            WebSocketAuthenticationError
        ):
            await connect_client(client)

        transport.queue(established())

        await connect_client(client)

        assert client.is_connected

        await client.aclose()

    asyncio.run(scenario())


def test_confirmation_does_not_create_database(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(
            message_created(),
            established()
        )

        await connect_client(client)

        assert client.pending_sync

        await client.aclose()

        assert not client.config.database_path.exists()

    asyncio.run(scenario())
