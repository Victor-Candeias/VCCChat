import asyncio
import json
import time

from contextlib import AsyncExitStack
from uuid import UUID

import pytest

from websockets.exceptions import (
    ConnectionClosed,
    InvalidStatus
)

from tests.test_websocket_auth import (
    client,
    identity,
    create_identity,
    modify_token,
    open_socket,
    receive_event
)


def test_wc01_connection_event(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            event = await receive_event(socket)

            assert event["type"] == (
                "connection.established"
            )

            UUID(event["event_id"])

            UUID(event["data"]["connection_id"])

            assert "timestamp" in event

            assert (
                event["data"]["user_id"]
                == identity["user_id"]
            )

    asyncio.run(run())


def test_wc02_ping_pong(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            await receive_event(socket)

            await socket.send(
                json.dumps({"type": "ping"})
            )

            event = await receive_event(socket)

            assert event["type"] == "pong"

    asyncio.run(run())


def test_wc03_multiple_devices(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as first:

            async with open_socket(
                identity["access_token"]
            ) as second:

                event1 = await receive_event(first)
                event2 = await receive_event(second)

                assert (
                    event1["data"]["connection_id"]
                    != event2["data"]["connection_id"]
                )

                assert (
                    event1["data"]["user_id"]
                    == event2["data"]["user_id"]
                )

    asyncio.run(run())


def test_wc04_multiple_users(client, identity):

    other = create_identity(client)

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as first:

            async with open_socket(
                other["access_token"]
            ) as second:

                event1 = await receive_event(first)
                event2 = await receive_event(second)

                assert (
                    event1["data"]["user_id"]
                    == identity["user_id"]
                )

                assert (
                    event2["data"]["user_id"]
                    == other["user_id"]
                )

                assert (
                    event1["data"]["user_id"]
                    != event2["data"]["user_id"]
                )

    asyncio.run(run())


def test_wc05_normal_disconnect(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            await receive_event(socket)

            await socket.close(code=1000)

            assert socket.close_code == 1000

    asyncio.run(run())


def test_wc06_reconnect(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            first = await receive_event(socket)

        async with open_socket(
            identity["access_token"]
        ) as socket:

            second = await receive_event(socket)

        assert (
            first["data"]["connection_id"]
            != second["data"]["connection_id"]
        )

    asyncio.run(run())


def test_wc07_disconnect_one_device(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as first:

            await receive_event(first)

            async with open_socket(
                identity["access_token"]
            ) as second:

                await receive_event(second)

                await first.close()

                await second.send(
                    '{"type":"ping"}'
                )

                event = await receive_event(second)

                assert event["type"] == "pong"

    asyncio.run(run())


def test_wc08_connection_limit(identity):

    async def run():

        async with AsyncExitStack() as stack:

            for _ in range(10):

                socket = await stack.enter_async_context(
                    open_socket(
                        identity["access_token"]
                    )
                )

                await receive_event(socket)

            with pytest.raises(InvalidStatus):

                async with open_socket(
                    identity["access_token"]
                ):

                    pytest.fail(
                        "Connection limit exceeded"
                    )

    asyncio.run(run())


def test_wc09_cleanup_after_disconnect(identity):

    async def run():

        async with AsyncExitStack() as stack:

            sockets = []

            for _ in range(10):

                socket = await stack.enter_async_context(
                    open_socket(
                        identity["access_token"]
                    )
                )

                await receive_event(socket)

                sockets.append(socket)

            await sockets[0].close()

            for attempt in range(20):

                try:

                    async with open_socket(
                        identity["access_token"]
                    ) as replacement:

                        event = await receive_event(
                            replacement
                        )

                        assert event["type"] == (
                            "connection.established"
                        )

                        return

                except InvalidStatus:

                    await asyncio.sleep(0.1)

            pytest.fail(
                "Disconnected connection not removed"
            )

    asyncio.run(run())


def test_wc10_invalid_json(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            await receive_event(socket)

            await socket.send("invalid-json")

            event = await receive_event(socket)

            assert event["type"] == "error"

            assert event["data"]["code"] == (
                "invalid_json"
            )

    asyncio.run(run())


def test_wc11_unsupported_event(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            await receive_event(socket)

            await socket.send(
                '{"type":"message.created"}'
            )

            event = await receive_event(socket)

            assert event["type"] == "error"

            assert event["data"]["code"] == (
                "unsupported_event"
            )

    asyncio.run(run())


def test_wc12_binary_message_rejected(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            await receive_event(socket)

            await socket.send(b"binary-message")

            with pytest.raises(ConnectionClosed):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=10
                )

            assert socket.close_code == 1003

    asyncio.run(run())


def test_wc13_oversized_message(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            await receive_event(socket)

            await socket.send("x" * 4097)

            with pytest.raises(ConnectionClosed):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=10
                )

            assert socket.close_code == 1009

    asyncio.run(run())


def test_wc14_token_expires_while_connected(identity):

    token = modify_token(
        identity,
        {"exp": int(time.time()) + 5}
    )

    async def run():

        async with open_socket(token) as socket:

            await receive_event(socket)

            with pytest.raises(ConnectionClosed):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=10
                )

            assert socket.close_code == 4401

    asyncio.run(run())


def test_wc15_concurrent_ping(identity):

    async def run():

        async def test_device():

            async with open_socket(
                identity["access_token"]
            ) as socket:

                await receive_event(socket)

                for _ in range(5):

                    await socket.send(
                        '{"type":"ping"}'
                    )

                    event = await receive_event(
                        socket
                    )

                    assert event["type"] == "pong"

        await asyncio.gather(
            *(test_device() for _ in range(5))
        )

    asyncio.run(run())
