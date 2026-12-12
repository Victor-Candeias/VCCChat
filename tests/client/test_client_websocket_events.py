"""Tests for continuous WebSocket reception and dispatch."""

import asyncio
import json

from uuid import uuid4

import pytest

import Client.websocket as websocket_module

from Client.config import ClientConfig
from Client.websocket import (
    WebSocketClient,
    WebSocketClosedError,
    WebSocketTransportError,
    WebSocketTransportStateError
)
from Client.websocket_models import (
    WebSocketProtocolError
)


TOKEN = "test-access-token"

TIMESTAMP = "2026-12-10T09:00:00+00:00"

USER_ID = str(uuid4())

OTHER_USER_ID = str(uuid4())


def event(event_type, data):

    return json.dumps({
        "type": event_type,
        "event_id": str(uuid4()),
        "timestamp": TIMESTAMP,
        "data": data
    })


def established(user_id=USER_ID):

    return event(
        "connection.established",
        {
            "user_id": user_id,
            "connection_id": str(uuid4())
        }
    )


def notification(event_type="message.created"):

    if event_type in (
        "message.created",
        "message.deleted"
    ):

        deleted = (
            event_type == "message.deleted"
        )

        data = {
            "id": str(uuid4()),
            "conversation_id": str(uuid4()),
            "sender_id": str(uuid4()),
            "client_message_id": str(uuid4()),
            "content": (
                None
                if deleted
                else "Private test message"
            ),
            "message_type": "text",
            "created_at": TIMESTAMP,
            "deleted_at": (
                TIMESTAMP
                if deleted
                else None
            )
        }

    elif event_type in (
        "message.delivered",
        "message.read"
    ):

        read = (
            event_type == "message.read"
        )

        data = {
            "id": str(uuid4()),
            "message_id": str(uuid4()),
            "user_id": str(uuid4()),
            "delivered_at": TIMESTAMP,
            "read_at": (
                TIMESTAMP
                if read
                else None
            ),
            "status": (
                "read"
                if read
                else "delivered"
            )
        }

    else:

        data = {
            "future_field": "example"
        }

    return event(
        event_type,
        data
    )


class FakeTransport:

    def __init__(self):

        self.is_open = False

        self.incoming = asyncio.Queue()

        self.receiving = asyncio.Event()

        self.sent_signal = asyncio.Event()

        self.sent = []

        self.close_calls = 0

        self.send_error = None

        self.active_receivers = 0

        self.maximum_receivers = 0

    async def open(self, *, access_token):

        self.is_open = True

    async def receive_text(self):

        self.active_receivers += 1

        self.maximum_receivers = max(
            self.maximum_receivers,
            self.active_receivers
        )

        self.receiving.set()

        try:

            raw = await self.incoming.get()

            if isinstance(raw, BaseException):

                raise raw

            return raw

        finally:

            self.active_receivers -= 1

    async def send_text(self, raw):

        if self.send_error is not None:

            raise self.send_error

        self.sent.append(raw)

        self.sent_signal.set()

    async def aclose(self):

        self.close_calls += 1

        self.is_open = False

    def queue(self, *messages):

        for raw in messages:

            self.incoming.put_nowait(raw)


@pytest.fixture
def client_and_transport(
    tmp_path,
    monkeypatch
):

    transport = FakeTransport()

    monkeypatch.setattr(
        websocket_module,
        "WebSocketTransport",
        lambda config: transport
    )

    config = ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "unused.db",
        test_mode=True
    )

    return (
        WebSocketClient(config),
        transport
    )


async def connect_client(
    client,
    transport,
    user_id=USER_ID
):

    transport.queue(
        established(user_id)
    )

    await client.connect(
        access_token=TOKEN,
        expected_user_id=user_id
    )


async def start_receiver(
    client,
    transport
):

    transport.receiving.clear()

    task = asyncio.create_task(
        client.run_receiver()
    )

    await asyncio.wait_for(
        transport.receiving.wait(),
        timeout=1.0
    )

    return task


async def wait_for_sync(client):

    await asyncio.wait_for(
        client.wait_for_sync(),
        timeout=1.0
    )


async def barrier(transport):

    # A processed ping proves that earlier queued
    # events have already been dispatched.
    ping_id = str(uuid4())

    transport.sent_signal.clear()

    transport.queue(
        event(
            "ping",
            {"ping_id": ping_id}
        )
    )

    await asyncio.wait_for(
        transport.sent_signal.wait(),
        timeout=1.0
    )

    assert json.loads(
        transport.sent[-1]
    )["data"]["ping_id"] == ping_id


def test_initial_receiver_state(
    client_and_transport
):

    client, _ = client_and_transport

    assert not client.receiver_running

    assert not client.pending_sync


def test_receiver_requires_confirmation(
    client_and_transport
):

    client, _ = client_and_transport

    async def scenario():

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await client.run_receiver()

    asyncio.run(scenario())


def test_wait_requires_confirmation(
    client_and_transport
):

    client, _ = client_and_transport

    async def scenario():

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await client.wait_for_sync()

    asyncio.run(scenario())


def test_receiver_starts_after_confirmation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        assert not client.receiver_running

        task = await start_receiver(
            client,
            transport
        )

        assert client.receiver_running

        assert client.is_connected

        assert not task.done()

        await client.aclose()

        assert task.cancelled()

        assert not client.receiver_running

        assert not client.is_connected

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "event_type",
    [
        "message.created",
        "message.deleted",
        "message.delivered",
        "message.read",
        "future.notification"
    ]
)
def test_notifications_signal_sync(
    client_and_transport,
    event_type
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(
            notification(event_type)
        )

        await wait_for_sync(client)

        assert client.pending_sync

        assert client.take_pending_sync()

        assert not client.pending_sync

        assert not client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_multiple_notifications_are_coalesced(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(
            *(
                notification()
                for _ in range(100)
            )
        )

        await barrier(transport)

        assert client.take_pending_sync()

        assert not client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_notification_after_consumption(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(notification())

        await wait_for_sync(client)

        assert client.take_pending_sync()

        transport.queue(notification())

        await wait_for_sync(client)

        assert client.take_pending_sync()

        assert not client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_wait_does_not_consume_signal(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(notification())

        await wait_for_sync(client)

        await wait_for_sync(client)

        assert client.pending_sync

        assert client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_wait_blocks_without_notification(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        with pytest.raises(TimeoutError):

            await asyncio.wait_for(
                client.wait_for_sync(),
                timeout=0.02
            )

        assert not client.pending_sync

        transport.queue(notification())

        await wait_for_sync(client)

        assert client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_early_notification_remains_available(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        transport.queue(notification())

        await connect_client(
            client,
            transport
        )

        await wait_for_sync(client)

        assert client.take_pending_sync()

        assert not client.pending_sync

        await start_receiver(
            client,
            transport
        )

        transport.queue(notification())

        await wait_for_sync(client)

        assert client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_ping_response(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        ping_id = str(uuid4())

        transport.queue(
            event(
                "ping",
                {"ping_id": ping_id}
            )
        )

        await asyncio.wait_for(
            transport.sent_signal.wait(),
            timeout=1.0
        )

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


def test_ping_while_sync_is_pending(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(notification())

        await wait_for_sync(client)

        await barrier(transport)

        assert client.pending_sync

        assert client.take_pending_sync()

        assert client.receiver_running

        await client.aclose()

    asyncio.run(scenario())


def test_heartbeat_during_external_async_work(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        release = asyncio.Event()

        async def external_work():

            await release.wait()

        work = asyncio.create_task(
            external_work()
        )

        try:

            await barrier(transport)

            assert not work.done()

            assert client.receiver_running

        finally:

            release.set()

            await work

            await client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"ping_id": "client-probe"}
    ]
)
def test_pong_does_not_request_sync(
    client_and_transport,
    data
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(
            event("pong", data)
        )

        await barrier(transport)

        assert len(transport.sent) == 1

        assert not client.pending_sync

        await client.aclose()

    asyncio.run(scenario())


def test_duplicate_receiver_is_rejected(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await client.run_receiver()

        assert not task.done()

        assert client.receiver_running

        assert transport.maximum_receivers == 1

        await client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{",
        "[]",
        "null",
        b"{}",
        '{"type":"ping"}'
    ]
)
def test_invalid_event_terminates_receiver(
    client_and_transport,
    raw
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        transport.queue(raw)

        with pytest.raises(
            WebSocketProtocolError
        ):

            await asyncio.wait_for(
                task,
                timeout=1.0
            )

        assert not client.receiver_running

        assert not client.is_connected

        assert client.user_id is None

        assert client.connection_id is None

        await client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "user_id",
    [USER_ID, OTHER_USER_ID]
)
def test_unexpected_connection_confirmation(
    client_and_transport,
    user_id
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        transport.queue(
            established(user_id)
        )

        with pytest.raises(
            WebSocketProtocolError,
            match="Unexpected connection confirmation"
        ):

            await asyncio.wait_for(
                task,
                timeout=1.0
            )

        assert not client.is_connected

        await client.aclose()

    asyncio.run(scenario())


def test_server_error_does_not_expose_payload(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        transport.queue(
            event(
                "error",
                {
                    "code": "invalid_pong",
                    "message": "PRIVATE-SERVER-DATA"
                }
            )
        )

        with pytest.raises(
            WebSocketProtocolError
        ) as captured:

            await asyncio.wait_for(
                task,
                timeout=1.0
            )

        assert "PRIVATE-SERVER-DATA" not in str(
            captured.value
        )

        assert not client.is_connected

        await client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "code",
    [
        1000,
        1001,
        1003,
        1008,
        1009,
        1011,
        1013,
        4401,
        4408,
        1006
    ]
)
def test_connection_close_propagates(
    client_and_transport,
    code
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        transport.queue(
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

            await asyncio.wait_for(
                task,
                timeout=1.0
            )

        assert captured.value.code == code

        assert not client.is_connected

        assert not client.receiver_running

        await client.aclose()

    asyncio.run(scenario())


def test_network_failure_propagates(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        transport.queue(
            WebSocketTransportError(
                "WebSocket receive failed"
            )
        )

        with pytest.raises(
            WebSocketTransportError
        ):

            await asyncio.wait_for(
                task,
                timeout=1.0
            )

        assert not client.is_connected

        await client.aclose()

    asyncio.run(scenario())


def test_pong_send_failure_propagates(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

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

            await asyncio.wait_for(
                task,
                timeout=1.0
            )

        assert not client.is_connected

        await client.aclose()

    asyncio.run(scenario())


def test_close_cancels_receiver(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        await client.aclose()

        assert task.cancelled()

        assert transport.active_receivers == 0

        assert not client.receiver_running

        assert not client.is_connected

        assert not transport.is_open

        await client.aclose()

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_external_receiver_cancellation(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        task.cancel()

        with pytest.raises(
            asyncio.CancelledError
        ):

            await task

        assert not client.is_connected

        assert not client.receiver_running

        assert transport.active_receivers == 0

        await client.aclose()

    asyncio.run(scenario())


def test_waiter_wakes_when_client_closes(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        waiter = asyncio.create_task(
            client.wait_for_sync()
        )

        await asyncio.sleep(0)

        assert not waiter.done()

        await client.aclose()

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await asyncio.wait_for(
                waiter,
                timeout=1.0
            )

    asyncio.run(scenario())


def test_waiter_wakes_on_receiver_failure(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        receiver = await start_receiver(
            client,
            transport
        )

        waiter = asyncio.create_task(
            client.wait_for_sync()
        )

        await asyncio.sleep(0)

        transport.queue(
            WebSocketClosedError(
                received_code=4408,
                sent_code=None
            )
        )

        with pytest.raises(
            WebSocketClosedError
        ):

            await asyncio.wait_for(
                receiver,
                timeout=1.0
            )

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await asyncio.wait_for(
                waiter,
                timeout=1.0
            )

        await client.aclose()

    asyncio.run(scenario())


def test_cancel_waiter_preserves_receiver(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        receiver = await start_receiver(
            client,
            transport
        )

        waiter = asyncio.create_task(
            client.wait_for_sync()
        )

        await asyncio.sleep(0)

        waiter.cancel()

        with pytest.raises(
            asyncio.CancelledError
        ):

            await waiter

        assert not receiver.done()

        transport.queue(notification())

        await wait_for_sync(client)

        assert client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_failed_receiver_requires_explicit_close(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        task = await start_receiver(
            client,
            transport
        )

        transport.queue(
            WebSocketClosedError(
                received_code=1001,
                sent_code=None
            )
        )

        with pytest.raises(
            WebSocketClosedError
        ):

            await asyncio.wait_for(
                task,
                timeout=1.0
            )

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await client.connect(
                access_token=TOKEN,
                expected_user_id=USER_ID
            )

        await client.aclose()

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        assert client.is_connected

        assert client.receiver_running

        await client.aclose()

    asyncio.run(scenario())


def test_pending_signal_discarded_on_reconnect(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(notification())

        await wait_for_sync(client)

        assert client.pending_sync

        await client.aclose()

        await connect_client(
            client,
            transport,
            OTHER_USER_ID
        )

        await start_receiver(
            client,
            transport
        )

        assert client.user_id == OTHER_USER_ID

        assert not client.pending_sync

        assert not client.take_pending_sync()

        transport.queue(notification())

        await wait_for_sync(client)

        assert client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_old_waiter_cannot_observe_new_session(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        old_waiter = asyncio.create_task(
            client.wait_for_sync()
        )

        await asyncio.sleep(0)

        await client.aclose()

        await connect_client(
            client,
            transport,
            OTHER_USER_ID
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(notification())

        await wait_for_sync(client)

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await asyncio.wait_for(
                old_waiter,
                timeout=1.0
            )

        assert client.take_pending_sync()

        await client.aclose()

    asyncio.run(scenario())


def test_receiver_has_no_storage_side_effects(
    client_and_transport
):

    client, transport = client_and_transport

    async def scenario():

        await connect_client(
            client,
            transport
        )

        await start_receiver(
            client,
            transport
        )

        transport.queue(
            notification("message.created"),
            notification("message.delivered"),
            notification("message.read"),
            notification("message.deleted")
        )

        await barrier(transport)

        assert client.take_pending_sync()

        assert not client.config.database_path.exists()

        await client.aclose()

        assert not client.config.database_path.exists()

    asyncio.run(scenario())
