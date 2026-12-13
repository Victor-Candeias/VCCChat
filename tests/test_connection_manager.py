import asyncio

import pytest

from Server.realtime import (
    ConnectionManager,
    ConnectionLimitError,
    ManagerClosedError
)


EVENT = {
    "type": "message.created",
    "data": {
        "content": "Test message"
    }
}


class FakeWebSocket:

    def __init__(
        self,
        fail_send=False,
        delay=0,
        fail_accept=False
    ):

        self.accepted = False
        self.closed = False
        self.close_code = None

        self.messages = []

        self.fail_send = fail_send
        self.fail_accept = fail_accept
        self.delay = delay

        self.active_sends = 0
        self.max_active_sends = 0

    async def accept(self):

        if self.fail_accept:
            raise RuntimeError("Simulated accept failure")

        self.accepted = True

    async def close(self, code=1000):

        self.closed = True
        self.close_code = code

    async def send_json(self, event):

        if self.closed:
            raise RuntimeError("Connection closed")

        if self.fail_send:
            raise RuntimeError("Simulated send failure")

        self.active_sends += 1

        self.max_active_sends = max(
            self.max_active_sends,
            self.active_sends
        )

        try:

            await asyncio.sleep(self.delay)

            self.messages.append(event)

        finally:

            self.active_sends -= 1


def test_ws01_connect():

    async def run():

        manager = ConnectionManager()
        socket = FakeWebSocket()

        connection_id = await manager.connect(
            "user1", socket
        )

        assert connection_id
        assert socket.accepted
        assert await manager.is_connected("user1")
        assert await manager.connection_count() == 1

    asyncio.run(run())


def test_ws02_multiple_users():

    async def run():

        manager = ConnectionManager()

        await manager.connect("user1", FakeWebSocket())
        await manager.connect("user2", FakeWebSocket())

        assert await manager.user_count() == 2
        assert await manager.connection_count() == 2

    asyncio.run(run())


def test_ws03_multiple_devices():

    async def run():

        manager = ConnectionManager()

        first = await manager.connect(
            "user1", FakeWebSocket()
        )

        second = await manager.connect(
            "user1", FakeWebSocket()
        )

        assert first != second
        assert await manager.user_count() == 1
        assert await manager.connection_count("user1") == 2

    asyncio.run(run())


def test_ws04_disconnect():

    async def run():

        manager = ConnectionManager()
        socket = FakeWebSocket()

        connection_id = await manager.connect(
            "user1", socket
        )

        assert await manager.disconnect(
            connection_id,
            close=True
        )

        assert socket.closed
        assert not await manager.is_connected("user1")
        assert await manager.connection_count() == 0

    asyncio.run(run())


def test_ws05_disconnect_one_device():

    async def run():

        manager = ConnectionManager()

        socket1 = FakeWebSocket()
        socket2 = FakeWebSocket()

        first = await manager.connect("user1", socket1)

        await manager.connect("user1", socket2)

        await manager.disconnect(first, close=True)

        assert socket1.closed
        assert not socket2.closed
        assert await manager.is_connected("user1")
        assert await manager.connection_count() == 1

    asyncio.run(run())


def test_ws06_disconnect_user():

    async def run():

        manager = ConnectionManager()

        sockets = [
            FakeWebSocket(),
            FakeWebSocket()
        ]

        for socket in sockets:

            await manager.connect("user1", socket)

        other = FakeWebSocket()

        await manager.connect("user2", other)

        assert await manager.disconnect_user("user1") == 2
        assert all(socket.closed for socket in sockets)
        assert not other.closed
        assert await manager.user_count() == 1

    asyncio.run(run())


def test_ws07_send_to_connection():

    async def run():

        manager = ConnectionManager()
        socket = FakeWebSocket()

        connection_id = await manager.connect(
            "user1", socket
        )

        assert await manager.send_to_connection(
            connection_id,
            EVENT
        )

        assert socket.messages == [EVENT]

    asyncio.run(run())


def test_ws08_send_to_multiple_devices():

    async def run():

        manager = ConnectionManager()

        sockets = [
            FakeWebSocket(),
            FakeWebSocket()
        ]

        for socket in sockets:

            await manager.connect("user1", socket)

        assert await manager.send_to_user(
            "user1", EVENT
        ) == 2

        assert all(
            socket.messages == [EVENT]
            for socket in sockets
        )

    asyncio.run(run())


def test_ws09_send_to_multiple_users():

    async def run():

        manager = ConnectionManager()

        first = FakeWebSocket()
        second = FakeWebSocket()

        await manager.connect("user1", first)
        await manager.connect("user2", second)

        assert await manager.send_to_users(
            ["user1", "user2", "user1"],
            EVENT
        ) == 2

        assert first.messages == [EVENT]
        assert second.messages == [EVENT]

    asyncio.run(run())


def test_ws10_send_to_offline_user():

    async def run():

        manager = ConnectionManager()

        assert await manager.send_to_user(
            "offline", EVENT
        ) == 0

        assert not await manager.send_to_connection(
            "unknown", EVENT
        )

    asyncio.run(run())


def test_ws11_remove_failed_connection():

    async def run():

        manager = ConnectionManager()

        failed = FakeWebSocket(fail_send=True)
        healthy = FakeWebSocket()

        await manager.connect("user1", failed)
        await manager.connect("user1", healthy)

        assert await manager.send_to_user(
            "user1", EVENT
        ) == 1

        assert failed.closed
        assert failed.close_code == 1011
        assert healthy.messages == [EVENT]
        assert await manager.connection_count() == 1

    asyncio.run(run())


def test_ws12_user_isolation():

    async def run():

        manager = ConnectionManager()

        first = FakeWebSocket()
        second = FakeWebSocket()

        await manager.connect("user1", first)
        await manager.connect("user2", second)

        await manager.send_to_user("user1", EVENT)

        assert first.messages == [EVENT]
        assert second.messages == []

    asyncio.run(run())


def test_ws13_concurrent_connections():

    async def run():

        manager = ConnectionManager(
            max_connections_per_user=50
        )

        connection_ids = await asyncio.gather(
            *(
                manager.connect(
                    "user1",
                    FakeWebSocket()
                )
                for _ in range(25)
            )
        )

        assert len(set(connection_ids)) == 25
        assert await manager.connection_count() == 25

        await asyncio.gather(
            *(
                manager.disconnect(
                    connection_id,
                    close=True
                )
                for connection_id in connection_ids
            )
        )

        assert await manager.connection_count() == 0
        assert await manager.user_count() == 0

    asyncio.run(run())


def test_ws14_concurrent_sends():

    async def run():

        manager = ConnectionManager()

        socket = FakeWebSocket(delay=0.01)

        connection_id = await manager.connect(
            "user1", socket
        )

        results = await asyncio.gather(
            *(
                manager.send_to_connection(
                    connection_id,
                    {"sequence": index}
                )
                for index in range(20)
            )
        )

        assert all(results)
        assert len(socket.messages) == 20
        assert socket.max_active_sends == 1

        assert {
            event["sequence"]
            for event in socket.messages
        } == set(range(20))

    asyncio.run(run())


def test_ws15_connection_counters():

    async def run():

        manager = ConnectionManager()

        await manager.connect("user1", FakeWebSocket())
        await manager.connect("user1", FakeWebSocket())
        await manager.connect("user2", FakeWebSocket())

        assert await manager.connection_count() == 3
        assert await manager.connection_count("user1") == 2
        assert await manager.connection_count("user2") == 1
        assert await manager.connection_count("unknown") == 0
        assert await manager.user_count() == 2

    asyncio.run(run())


def test_ws16_shutdown():

    async def run():

        manager = ConnectionManager()

        sockets = [
            FakeWebSocket(),
            FakeWebSocket(),
            FakeWebSocket()
        ]

        for index, socket in enumerate(sockets):

            await manager.connect(
                f"user{index}",
                socket
            )

        assert await manager.shutdown() == 3

        assert all(socket.closed for socket in sockets)

        assert all(
            socket.close_code == 1001
            for socket in sockets
        )

        assert await manager.connection_count() == 0
        assert await manager.user_count() == 0

    asyncio.run(run())


def test_ws17_user_connection_limit():

    async def run():

        manager = ConnectionManager(
            max_connections_per_user=2
        )

        await manager.connect("user1", FakeWebSocket())
        await manager.connect("user1", FakeWebSocket())

        rejected = FakeWebSocket()

        with pytest.raises(ConnectionLimitError):

            await manager.connect("user1", rejected)

        assert not rejected.accepted
        assert await manager.connection_count() == 2

    asyncio.run(run())


def test_ws18_global_connection_limit():

    async def run():

        manager = ConnectionManager(
            max_connections=2
        )

        await manager.connect("user1", FakeWebSocket())
        await manager.connect("user2", FakeWebSocket())

        with pytest.raises(ConnectionLimitError):

            await manager.connect(
                "user3",
                FakeWebSocket()
            )

        assert await manager.connection_count() == 2

    asyncio.run(run())


def test_ws19_send_timeout():

    async def run():

        manager = ConnectionManager(
            send_timeout=0.05
        )

        socket = FakeWebSocket(delay=1)

        await manager.connect("user1", socket)

        assert await manager.send_to_user(
            "user1", EVENT
        ) == 0

        assert socket.closed
        assert await manager.connection_count() == 0

    asyncio.run(run())


def test_ws20_disconnect_idempotency():

    async def run():

        manager = ConnectionManager()

        connection_id = await manager.connect(
            "user1",
            FakeWebSocket()
        )

        assert await manager.disconnect(connection_id)
        assert not await manager.disconnect(connection_id)

        assert await manager.connection_count() == 0

    asyncio.run(run())


def test_ws21_connect_after_shutdown():

    async def run():

        manager = ConnectionManager()

        await manager.shutdown()

        with pytest.raises(ManagerClosedError):

            await manager.connect(
                "user1",
                FakeWebSocket()
            )

        assert await manager.connection_count() == 0

    asyncio.run(run())


def test_ws22_accept_failure_cleanup():

    async def run():

        manager = ConnectionManager()

        with pytest.raises(RuntimeError):

            await manager.connect(
                "user1",
                FakeWebSocket(fail_accept=True)
            )

        assert await manager.connection_count() == 0
        assert await manager.user_count() == 0

        await manager.connect("user1", FakeWebSocket())

        assert await manager.connection_count() == 1

    asyncio.run(run())
