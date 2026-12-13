"""Application heartbeat and silent failure detection tests."""

import asyncio
import json

from uuid import uuid4

import pytest

import Client.websocket as websocket_module

from Client.config import ClientConfig
from Client.websocket import (
    APPLICATION_HEARTBEAT_TIMEOUT,
    APPLICATION_PONG_SEND_TIMEOUT,
    WebSocketClient,
    WebSocketClosedError,
    WebSocketHeartbeatTimeoutError,
    WebSocketTimeoutError,
    WebSocketTransportError,
    WebSocketTransportStateError
)
from Client.websocket_models import WebSocketProtocolError


USER_ID = str(uuid4())

TOKEN = "test-access-token"

TIMESTAMP = "2026-12-10T09:00:00+00:00"


def event(event_type, data):

    return json.dumps({
        "type": event_type,
        "event_id": str(uuid4()),
        "timestamp": TIMESTAMP,
        "data": data
    })


def established():

    return event(
        "connection.established",
        {
            "user_id": USER_ID,
            "connection_id": str(uuid4())
        }
    )


def ping(ping_id=None):

    return event(
        "ping",
        {"ping_id": ping_id or str(uuid4())}
    )


class FakeTransport:

    def __init__(self):

        self.is_open = False

        self.incoming = asyncio.Queue()

        self.receiving = asyncio.Event()

        self.sending = asyncio.Event()

        self.sent_signal = asyncio.Event()

        self.send_release = asyncio.Event()

        self.sent = []

        self.send_blocked = False

        self.active_receivers = 0

        self.active_senders = 0

        self.maximum_receivers = 0

        self.close_calls = 0

        self.send_error = None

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

        self.active_senders += 1

        self.sending.set()

        try:

            if self.send_error is not None:

                raise self.send_error

            if self.send_blocked:

                await self.send_release.wait()

            self.sent.append(raw)

            self.sent_signal.set()

        finally:

            self.active_senders -= 1

    async def aclose(self):

        self.close_calls += 1

        self.is_open = False

    def queue(self, *messages):

        for raw in messages:

            self.incoming.put_nowait(raw)


@pytest.fixture
def factory(tmp_path, monkeypatch):

    config = ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "unused.db",
        test_mode=True
    )

    def create(**kwargs):

        transport = FakeTransport()

        monkeypatch.setattr(
            websocket_module,
            "WebSocketTransport",
            lambda config: transport
        )

        return (
            WebSocketClient(config, **kwargs),
            transport
        )

    return create


async def connect_client(client, transport):

    transport.queue(established())

    await client.connect(
        access_token=TOKEN,
        expected_user_id=USER_ID
    )


async def start_receiver(client, transport):

    transport.receiving.clear()

    task = asyncio.create_task(
        client.run_receiver()
    )

    await asyncio.wait_for(
        transport.receiving.wait(),
        timeout=2.0
    )

    return task


async def expect_timeout(task, phase):

    with pytest.raises(
        WebSocketHeartbeatTimeoutError
    ) as captured:

        await asyncio.wait_for(
            task,
            timeout=2.0
        )

    assert captured.value.phase == phase

    assert isinstance(
        captured.value,
        WebSocketTimeoutError
    )


def assert_disconnected(client, transport):

    assert not client.is_connected

    assert not client.receiver_running

    assert client.connection_id is None

    assert client.user_id is None

    assert not client.pending_sync

    assert client._heartbeat_deadline is None

    assert transport.active_receivers == 0

    assert transport.active_senders == 0


def test_default_heartbeat_configuration(factory):

    client, _ = factory()

    assert APPLICATION_HEARTBEAT_TIMEOUT == 45.0

    assert APPLICATION_PONG_SEND_TIMEOUT == 10.0

    assert client._heartbeat_timeout == 45.0

    assert client._pong_send_timeout == 10.0

    assert client._heartbeat_deadline is None


@pytest.mark.parametrize(
    "parameter",
    ["heartbeat_timeout", "pong_send_timeout"]
)
@pytest.mark.parametrize(
    "value",
    [
        0,
        -1,
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
        False,
        None,
        "10"
    ]
)
def test_invalid_heartbeat_configuration(
    factory,
    parameter,
    value
):

    with pytest.raises(ValueError):

        factory(**{parameter: value})


def test_valid_heartbeat_configuration(factory):

    client, _ = factory(
        heartbeat_timeout=60,
        pong_send_timeout=5
    )

    assert client._heartbeat_timeout == 60.0

    assert client._pong_send_timeout == 5.0


def test_deadline_initialized_after_confirmation(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=5
        )

        loop = asyncio.get_running_loop()

        before = loop.time()

        try:

            await connect_client(client, transport)

            after = loop.time()

            assert (
                before + 5
                <= client._heartbeat_deadline
                <= after + 5
            )

        finally:

            await client.aclose()

        assert_disconnected(client, transport)

    asyncio.run(scenario())


def test_missing_first_ping_times_out(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=0.1
        )

        try:

            await connect_client(client, transport)

            task = asyncio.create_task(
                client.run_receiver()
            )

            await expect_timeout(
                task,
                "receive_ping"
            )

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_ping_renews_deadline(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=5
        )

        try:

            await connect_client(client, transport)

            loop = asyncio.get_running_loop()

            old_deadline = loop.time() + 1

            client._heartbeat_deadline = old_deadline

            task = await start_receiver(
                client,
                transport
            )

            ping_id = str(uuid4()).upper()

            transport.queue(ping(ping_id))

            await asyncio.wait_for(
                transport.sent_signal.wait(),
                timeout=2.0
            )

            assert client._heartbeat_deadline > old_deadline

            assert json.loads(transport.sent[-1]) == {
                "type": "pong",
                "data": {"ping_id": ping_id}
            }

            assert not client.pending_sync

            assert not task.done()

            assert transport.maximum_receivers == 1

        finally:

            await client.aclose()

        assert_disconnected(client, transport)

    asyncio.run(scenario())


def test_missing_subsequent_ping_times_out(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=0.2
        )

        try:

            await connect_client(client, transport)

            transport.queue(ping())

            task = asyncio.create_task(
                client.run_receiver()
            )

            await asyncio.wait_for(
                transport.sent_signal.wait(),
                timeout=2.0
            )

            await expect_timeout(
                task,
                "receive_ping"
            )

            assert len(transport.sent) == 1

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_other_events_do_not_renew_deadline(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=5
        )

        try:

            await connect_client(client, transport)

            deadline = client._heartbeat_deadline

            transport.queue(
                event("pong", {}),
                event(
                    "future.notification",
                    {"example": True}
                )
            )

            await start_receiver(client, transport)

            await asyncio.wait_for(
                client.wait_for_sync(),
                timeout=2.0
            )

            assert client._heartbeat_deadline == deadline

            assert client.take_pending_sync()

            assert not transport.sent

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_buffered_notifications_cannot_hide_timeout(factory):

    async def scenario():

        client, transport = factory()

        try:

            await connect_client(client, transport)

            client._heartbeat_deadline = (
                asyncio.get_running_loop().time() - 1
            )

            for _ in range(100):

                transport.queue(
                    event("future.notification", {})
                )

            task = asyncio.create_task(
                client.run_receiver()
            )

            await expect_timeout(
                task,
                "receive_ping"
            )

            assert transport.incoming.qsize() == 100

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_late_ping_cannot_restore_expired_session(factory):

    async def scenario():

        client, transport = factory()

        try:

            await connect_client(client, transport)

            client._heartbeat_deadline = (
                asyncio.get_running_loop().time() - 1
            )

            transport.queue(ping())

            task = asyncio.create_task(
                client.run_receiver()
            )

            await expect_timeout(
                task,
                "receive_ping"
            )

            assert not transport.sent

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_blocked_pong_send_times_out(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=5,
            pong_send_timeout=0.1
        )

        try:

            await connect_client(client, transport)

            transport.send_blocked = True

            transport.queue(ping())

            task = asyncio.create_task(
                client.run_receiver()
            )

            await expect_timeout(
                task,
                "send_pong"
            )

            assert transport.sending.is_set()

            assert not transport.sent

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_pong_transport_error_is_preserved(factory):

    async def scenario():

        client, transport = factory()

        try:

            await connect_client(client, transport)

            transport.send_error = (
                WebSocketTransportError(
                    "WebSocket send failed"
                )
            )

            transport.queue(ping())

            task = asyncio.create_task(
                client.run_receiver()
            )

            with pytest.raises(
                WebSocketTransportError
            ) as captured:

                await asyncio.wait_for(
                    task,
                    timeout=2.0
                )

            assert not isinstance(
                captured.value,
                WebSocketHeartbeatTimeoutError
            )

            assert captured.value is transport.send_error

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


@pytest.mark.parametrize("code", [4401, 4408, 1006])
def test_server_close_code_is_preserved(factory, code):

    async def scenario():

        client, transport = factory()

        try:

            await connect_client(client, transport)

            transport.queue(
                WebSocketClosedError(
                    received_code=(
                        None if code == 1006 else code
                    ),
                    sent_code=None
                )
            )

            task = asyncio.create_task(
                client.run_receiver()
            )

            with pytest.raises(
                WebSocketClosedError
            ) as captured:

                await asyncio.wait_for(
                    task,
                    timeout=2.0
                )

            assert captured.value.code == code

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_timeout_wakes_sync_waiter(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=0.2
        )

        waiter = None

        try:

            await connect_client(client, transport)

            task = await start_receiver(
                client,
                transport
            )

            waiter = asyncio.create_task(
                client.wait_for_sync()
            )

            await asyncio.sleep(0)

            assert not waiter.done()

            await expect_timeout(
                task,
                "receive_ping"
            )

            with pytest.raises(
                WebSocketTransportStateError
            ):

                await asyncio.wait_for(
                    waiter,
                    timeout=2.0
                )

            assert_disconnected(client, transport)

        finally:

            if waiter is not None:

                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True
                )

            await client.aclose()

    asyncio.run(scenario())


def test_close_during_heartbeat_wait(factory):

    async def scenario():

        client, transport = factory()

        await connect_client(client, transport)

        task = await start_receiver(
            client,
            transport
        )

        await client.aclose()

        assert task.cancelled()

        assert_disconnected(client, transport)

        assert not transport.is_open

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_close_during_blocked_pong(factory):

    async def scenario():

        client, transport = factory()

        await connect_client(client, transport)

        transport.send_blocked = True

        transport.queue(ping())

        task = asyncio.create_task(
            client.run_receiver()
        )

        try:

            await asyncio.wait_for(
                transport.sending.wait(),
                timeout=2.0
            )

        finally:

            await client.aclose()

        assert task.cancelled()

        assert_disconnected(client, transport)

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_timeout_requires_explicit_close(factory):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=0.1
        )

        try:

            await connect_client(client, transport)

            task = asyncio.create_task(
                client.run_receiver()
            )

            await expect_timeout(
                task,
                "receive_ping"
            )

            with pytest.raises(
                WebSocketTransportStateError
            ):

                await client.connect(
                    access_token=TOKEN,
                    expected_user_id=USER_ID
                )

        finally:

            await client.aclose()

        assert not transport.is_open

    asyncio.run(scenario())


def test_reconnection_creates_new_deadline(factory):

    async def scenario():

        client, transport = factory()

        try:

            await connect_client(client, transport)

            old_connection = client.connection_id

            client._heartbeat_deadline = (
                asyncio.get_running_loop().time() - 1
            )

            task = asyncio.create_task(
                client.run_receiver()
            )

            await expect_timeout(
                task,
                "receive_ping"
            )

            await client.aclose()

            await connect_client(client, transport)

            assert client.connection_id != old_connection

            assert (
                client._heartbeat_deadline
                > asyncio.get_running_loop().time()
            )

            assert not client.pending_sync

            transport.sent_signal.clear()

            transport.queue(ping())

            await start_receiver(client, transport)

            await asyncio.wait_for(
                transport.sent_signal.wait(),
                timeout=2.0
            )

            assert client.is_connected

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_invalid_ping_remains_protocol_error(factory):

    async def scenario():

        client, transport = factory()

        try:

            await connect_client(client, transport)

            transport.queue(
                event(
                    "ping",
                    {"ping_id": "invalid"}
                )
            )

            task = asyncio.create_task(
                client.run_receiver()
            )

            with pytest.raises(WebSocketProtocolError):

                await asyncio.wait_for(
                    task,
                    timeout=2.0
                )

            assert not transport.sent

            assert_disconnected(client, transport)

        finally:

            await client.aclose()

    asyncio.run(scenario())


def test_no_database_or_orphan_tasks(factory, tmp_path):

    async def scenario():

        client, transport = factory(
            heartbeat_timeout=0.1
        )

        original_tasks = set(
            asyncio.all_tasks()
        )

        try:

            await connect_client(client, transport)

            task = asyncio.create_task(
                client.run_receiver()
            )

            await expect_timeout(
                task,
                "receive_ping"
            )

        finally:

            await client.aclose()

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

        assert not list(tmp_path.iterdir())

        assert_disconnected(client, transport)

    asyncio.run(scenario())
