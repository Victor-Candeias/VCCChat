import asyncio
import json

from uuid import UUID

import pytest

from websockets.exceptions import ConnectionClosed

from Server.realtime.heartbeat import (
    HeartbeatSettings,
    HEARTBEAT_TIMEOUT_CODE
)

from tests.test_websocket_auth import (
    client,
    identity,
    open_socket,
    receive_event
)


async def receive_heartbeat(socket):

    settings = HeartbeatSettings.from_env()

    raw = await asyncio.wait_for(
        socket.recv(),
        timeout=settings.interval + 10
    )

    event = json.loads(raw)

    assert event["type"] == "ping"

    UUID(event["data"]["ping_id"])

    return event


async def send_pong(socket, ping_id):

    await socket.send(
        json.dumps(
            {
                "type": "pong",
                "data": {
                    "ping_id": ping_id
                }
            }
        )
    )


def test_wh01_server_heartbeat_and_valid_pong(
    identity
):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            established = await receive_event(
                socket
            )

            assert established["type"] == (
                "connection.established"
            )

            # First server heartbeat.

            first = await receive_heartbeat(
                socket
            )

            first_id = first["data"]["ping_id"]

            await send_pong(
                socket,
                first_id
            )

            # Duplicate pong must be rejected.

            await send_pong(
                socket,
                first_id
            )

            error = await receive_event(socket)

            assert error["type"] == "error"

            assert error["data"]["code"] == (
                "invalid_pong"
            )

            # Client initiated ping remains supported.

            await socket.send(
                json.dumps(
                    {
                        "type": "ping",
                        "data": {
                            "ping_id": "client-test"
                        }
                    }
                )
            )

            pong = await receive_event(socket)

            assert pong["type"] == "pong"

            assert pong["data"]["ping_id"] == (
                "client-test"
            )

            # A second heartbeat proves that the
            # connection remained healthy.

            second = await receive_heartbeat(
                socket
            )

            second_id = second["data"]["ping_id"]

            assert first_id != second_id

            await send_pong(
                socket,
                second_id
            )

    asyncio.run(run())


def test_wh02_heartbeat_timeout_and_cleanup(
    identity
):

    async def run():

        settings = HeartbeatSettings.from_env()

        token = identity["access_token"]

        async with open_socket(token) as socket:

            first = await receive_event(socket)

            assert first["type"] == (
                "connection.established"
            )

            heartbeat = await receive_heartbeat(
                socket
            )

            assert heartbeat["type"] == "ping"

            # Incorrect pong must not reset timeout.

            await send_pong(
                socket,
                "invalid-ping-id"
            )

            error = await receive_event(socket)

            assert error["type"] == "error"

            assert error["data"]["code"] == (
                "invalid_pong"
            )

            with pytest.raises(ConnectionClosed):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=settings.timeout + 10
                )

            assert (
                socket.close_code
                == HEARTBEAT_TIMEOUT_CODE
            )

        # Reconnect after timeout.

        async with open_socket(token) as socket:

            second = await receive_event(socket)

            assert second["type"] == (
                "connection.established"
            )

            assert (
                first["data"]["connection_id"]
                != second["data"]["connection_id"]
            )

    asyncio.run(run())
