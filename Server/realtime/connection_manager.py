import asyncio
import logging

from dataclasses import dataclass, field
from typing import Any, Iterable, Callable, Awaitable
from uuid import uuid4

from fastapi import WebSocket


logger = logging.getLogger(__name__)


class ConnectionLimitError(RuntimeError):
    pass


class ManagerClosedError(RuntimeError):
    pass


@dataclass(slots=True)
class Connection:

    connection_id: str
    user_id: str
    websocket: WebSocket
    session_id: str | None = None
    expires_at: float | None = None

    send_lock: asyncio.Lock = field(
        default_factory=asyncio.Lock
    )

    active: bool = True


class ConnectionManager:

    def __init__(
        self,
        max_connections: int = 200,
        max_connections_per_user: int = 10,
        send_timeout: float = 5.0,
        close_timeout: float = 3.0
    ):

        if min(
            max_connections,
            max_connections_per_user,
            send_timeout,
            close_timeout
        ) <= 0:
            raise ValueError(
                "Connection limits and timeouts must be positive"
            )

        self._connections: dict[str, Connection] = {}

        self._users: dict[
            str,
            dict[str, Connection]
        ] = {}

        self._lock = asyncio.Lock()

        self._closed = False

        self.max_connections = max_connections

        self.max_connections_per_user = (
            max_connections_per_user
        )

        self.send_timeout = send_timeout
        self.close_timeout = close_timeout

    async def connect(
        self,
        user_id: str,
        websocket: WebSocket,
        *,
        session_id: str | None = None,
        expires_at: float | None = None
    ) -> str:

        if not user_id:
            raise ValueError("user_id is required")

        connection_id = str(uuid4())

        connection = Connection(
            connection_id=connection_id,
            user_id=user_id,
            websocket=websocket,
            session_id=session_id,
            expires_at=expires_at,
            active=False
        )

        async with self._lock:

            if self._closed:
                raise ManagerClosedError(
                    "Connection manager is closed"
                )

            if len(self._connections) >= self.max_connections:
                raise ConnectionLimitError(
                    "Global connection limit reached"
                )

            user_connections = self._users.get(
                user_id, {}
            )

            if (
                len(user_connections)
                >= self.max_connections_per_user
            ):
                raise ConnectionLimitError(
                    "User connection limit reached"
                )

            self._connections[connection_id] = connection

            self._users.setdefault(
                user_id, {}
            )[connection_id] = connection

        try:

            async with connection.send_lock:

                if self._closed:
                    raise ManagerClosedError(
                        "Connection manager is closed"
                    )

                await asyncio.wait_for(
                    websocket.accept(),
                    timeout=self.send_timeout
                )

                async with self._lock:

                    if (
                        self._closed
                        or connection_id not in self._connections
                    ):
                        raise ManagerClosedError(
                            "Connection no longer available"
                        )

                    connection.active = True

        except BaseException:

            await self.disconnect(
                connection_id,
                close=True
            )

            raise

        logger.debug(
            "WebSocket connected: user=%s connection=%s",
            user_id,
            connection_id
        )

        return connection_id

    async def _remove(
        self,
        connection_id: str
    ) -> Connection | None:

        async with self._lock:

            connection = self._connections.pop(
                connection_id, None
            )

            if connection is None:
                return None

            connection.active = False

            user_connections = self._users.get(
                connection.user_id
            )

            if user_connections is not None:

                user_connections.pop(
                    connection_id, None
                )

                if not user_connections:

                    self._users.pop(
                        connection.user_id, None
                    )

            return connection

    async def _close_connection(
        self,
        connection: Connection,
        code: int = 1000
    ) -> None:

        async def close_socket():

            async with connection.send_lock:

                await connection.websocket.close(
                    code=code
                )

        try:

            await asyncio.wait_for(
                close_socket(),
                timeout=self.close_timeout
            )

        except Exception:

            logger.debug(
                "WebSocket close failed: %s",
                connection.connection_id,
                exc_info=True
            )

    async def disconnect(
        self,
        connection_id: str,
        *,
        close: bool = False,
        code: int = 1000
    ) -> bool:

        connection = await self._remove(
            connection_id
        )

        if connection is None:
            return False

        if close:

            await self._close_connection(
                connection,
                code
            )

        logger.debug(
            "WebSocket disconnected: %s",
            connection_id
        )

        return True

    async def disconnect_user(
        self,
        user_id: str,
        code: int = 1000
    ) -> int:

        async with self._lock:

            connections = list(
                self._users.get(
                    user_id, {}
                ).values()
            )

        if not connections:
            return 0

        results = await asyncio.gather(
            *(
                self.disconnect(
                    connection.connection_id,
                    close=True,
                    code=code
                )
                for connection in connections
            )
        )

        return sum(results)

    async def _send(
        self,
        connection: Connection,
        event: dict[str, Any],
        authorize: Callable[
            [Connection], Awaitable[bool]
        ] | None = None
    ) -> bool:

        async def send_event():

            async with connection.send_lock:

                if not connection.active:
                    return False

                if authorize is not None:

                    if not await authorize(connection):
                        return False

                if not connection.active:
                    return False

                await connection.websocket.send_json(
                    event
                )

                return True

        try:

            return await asyncio.wait_for(
                send_event(),
                timeout=self.send_timeout
            )

        except asyncio.CancelledError:

            await self.disconnect(
                connection.connection_id,
                close=True,
                code=1011
            )

            raise

        except Exception:

            logger.debug(
                "WebSocket send failed: %s",
                connection.connection_id,
                exc_info=True
            )

            await self.disconnect(
                connection.connection_id,
                close=True,
                code=1011
            )

            return False

    async def send_to_connection(
        self,
        connection_id: str,
        event: dict[str, Any]
    ) -> bool:

        async with self._lock:

            connection = self._connections.get(
                connection_id
            )

        if connection is None:
            return False

        return await self._send(
            connection,
            event
        )

    async def send_to_user(
        self,
        user_id: str,
        event: dict[str, Any]
    ) -> int:

        return await self.send_to_users(
            [user_id],
            event
        )

    async def send_to_users(
        self,
        user_ids: Iterable[str],
        event: dict[str, Any],
        *,
        authorize: Callable[
            [Connection], Awaitable[bool]
        ] | None = None
    ) -> int:

        async with self._lock:

            connections = [
                connection

                for user_id in set(user_ids)

                for connection in self._users.get(
                    user_id, {}
                ).values()

                if connection.active
            ]

        if not connections:
            return 0

        results = await asyncio.gather(
            *(
                self._send(connection, event, authorize)
                for connection in connections
            )
        )

        return sum(results)

    async def is_connected(
        self,
        user_id: str
    ) -> bool:

        return (
            await self.connection_count(user_id)
        ) > 0

    async def connection_count(
        self,
        user_id: str | None = None
    ) -> int:

        async with self._lock:

            if user_id is not None:

                connections = self._users.get(
                    user_id, {}
                )

            else:

                connections = self._connections

            return sum(
                connection.active
                for connection in connections.values()
            )

    async def user_count(self) -> int:

        async with self._lock:

            return sum(
                any(
                    connection.active
                    for connection in connections.values()
                )
                for connections in self._users.values()
            )

    async def shutdown(self) -> int:

        async with self._lock:

            self._closed = True

            connection_ids = list(
                self._connections.keys()
            )

        if not connection_ids:
            return 0

        results = await asyncio.gather(
            *(
                self.disconnect(
                    connection_id,
                    close=True,
                    code=1001
                )
                for connection_id in connection_ids
            )
        )

        return sum(results)
