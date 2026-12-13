"""Asynchronous WebSocket transport for VCCChat."""

import asyncio
import logging
import math

from uuid import UUID

from websockets.asyncio.client import connect
from websockets.exceptions import (
    ConnectionClosed,
    InvalidStatus,
    WebSocketException
)
from websockets.protocol import State

from Client.config import ClientConfig
from Client.websocket_models import (
    MAX_INCOMING_MESSAGE_SIZE,
    MAX_OUTGOING_MESSAGE_SIZE,
    WebSocketProtocolError,
    WebSocketEventType,
    parse_server_event,
    encode_pong
)


CLOSE_TIMEOUT = 5.0

NATIVE_PING_INTERVAL = 20.0

NATIVE_PING_TIMEOUT = 20.0

APPLICATION_HEARTBEAT_TIMEOUT = 45.0

APPLICATION_PONG_SEND_TIMEOUT = 10.0


class WebSocketTransportError(RuntimeError):
    """WebSocket transport operation failed."""


class WebSocketTransportStateError(
    WebSocketTransportError
):
    """Operation is incompatible with transport state."""


class WebSocketTimeoutError(
    WebSocketTransportError
):
    """WebSocket connection timed out."""


class WebSocketHeartbeatTimeoutError(
    WebSocketTimeoutError
):
    """Local application heartbeat deadline expired."""

    def __init__(self, phase: str):

        self.phase = phase

        super().__init__(
            f"WebSocket application heartbeat timeout: {phase}"
        )


class WebSocketHandshakeError(
    WebSocketTransportError
):
    """WebSocket HTTP handshake was rejected."""

    def __init__(
        self,
        status_code: int
    ):

        self.status_code = status_code

        super().__init__(
            f"WebSocket handshake rejected: HTTP {status_code}"
        )


class WebSocketClosedError(
    WebSocketTransportError
):
    """WebSocket connection was closed."""

    def __init__(
        self,
        *,
        received_code: int | None,
        sent_code: int | None
    ):

        self.received_code = received_code

        self.sent_code = sent_code

        self.code = (
            received_code
            if received_code is not None
            else 1006
        )

        super().__init__(
            f"WebSocket closed: {self.code}"
        )

    @classmethod
    def from_exception(
        cls,
        error: ConnectionClosed
    ):

        return cls(
            received_code=(
                error.rcvd.code
                if error.rcvd is not None
                else None
            ),
            sent_code=(
                error.sent.code
                if error.sent is not None
                else None
            )
        )


class _NoRedirectConnect(connect):
    """Prevent forwarding authentication to redirects."""

    def process_redirect(self, exc):

        return exc


def _create_transport_logger():

    logger = logging.Logger(
        "vccchat.websocket.transport",
        level=logging.CRITICAL + 1
    )

    logger.propagate = False

    logger.addHandler(
        logging.NullHandler()
    )

    return logger


def _validate_access_token(
    access_token: str
) -> str:

    if (
        not isinstance(access_token, str)
        or not access_token
        or any(
            not 33 <= ord(char) <= 126
            for char in access_token
        )
    ):
        raise WebSocketProtocolError(
            "Invalid access token"
        )

    return access_token


def _validate_text(
    raw: str,
    *,
    limit: int
) -> str:

    if not isinstance(raw, str):
        raise WebSocketProtocolError(
            "WebSocket message must be text"
        )

    try:
        size = len(
            raw.encode("utf-8")
        )

    except UnicodeError:
        raise WebSocketProtocolError(
            "Invalid WebSocket text encoding"
        ) from None

    if size > limit:
        raise WebSocketProtocolError(
            "WebSocket message exceeds size limit"
        )

    return raw


class WebSocketTransport:
    """Manage a single asynchronous WebSocket connection.

    This component does not validate the authenticated
    user identity, synchronize storage or reconnect.

    A higher-level client owns the connection lifecycle.
    """

    def __init__(
        self,
        config: ClientConfig
    ):

        self._config = config

        self._connection = None

        self._lifecycle_lock = asyncio.Lock()

        self._send_lock = asyncio.Lock()

        self._receiving = False

        self._logger = _create_transport_logger()

    @property
    def config(self) -> ClientConfig:

        return self._config

    @property
    def is_open(self) -> bool:

        return (
            self._connection is not None
            and self._connection.state is State.OPEN
        )

    def _require_connection(self):

        connection = self._connection

        if connection is None:
            raise WebSocketTransportStateError(
                "WebSocket connection is not initialized"
            )

        return connection

    async def open(
        self,
        *,
        access_token: str
    ):

        token = _validate_access_token(
            access_token
        )

        async with self._lifecycle_lock:

            if self._connection is not None:
                raise WebSocketTransportStateError(
                    "Close existing WebSocket connection first"
                )

            try:

                connection = await _NoRedirectConnect(
                    self._config.websocket_url,
                    additional_headers={
                        "Authorization": f"Bearer {token}"
                    },
                    proxy=None,
                    open_timeout=(
                        self._config.connect_timeout
                    ),
                    close_timeout=CLOSE_TIMEOUT,
                    ping_interval=NATIVE_PING_INTERVAL,
                    ping_timeout=NATIVE_PING_TIMEOUT,
                    max_size=MAX_INCOMING_MESSAGE_SIZE,
                    logger=self._logger
                )

            except TimeoutError:
                raise WebSocketTimeoutError(
                    "WebSocket connection timed out"
                ) from None

            except InvalidStatus as error:
                raise WebSocketHandshakeError(
                    error.response.status_code
                ) from None

            except (
                OSError,
                WebSocketException
            ):
                raise WebSocketTransportError(
                    "WebSocket connection failed"
                ) from None

            self._connection = connection

    async def receive_text(self) -> str:

        connection = self._require_connection()

        if self._receiving:
            raise WebSocketTransportStateError(
                "Concurrent WebSocket receive is not allowed"
            )

        self._receiving = True

        try:

            raw = await connection.recv()

            return _validate_text(
                raw,
                limit=MAX_INCOMING_MESSAGE_SIZE
            )

        except ConnectionClosed as error:

            raise WebSocketClosedError.from_exception(
                error
            ) from None

        except (
            OSError,
            WebSocketException
        ):
            raise WebSocketTransportError(
                "WebSocket receive failed"
            ) from None

        finally:

            self._receiving = False

    async def send_text(
        self,
        raw: str
    ):

        raw = _validate_text(
            raw,
            limit=MAX_OUTGOING_MESSAGE_SIZE
        )

        async with self._send_lock:

            connection = self._require_connection()

            try:

                await connection.send(raw)

            except ConnectionClosed as error:

                raise WebSocketClosedError.from_exception(
                    error
                ) from None

            except (
                OSError,
                WebSocketException
            ):
                raise WebSocketTransportError(
                    "WebSocket send failed"
                ) from None

    async def aclose(self):

        async with self._lifecycle_lock:

            connection = self._connection

            if connection is None:
                return

            try:

                await connection.close()

            except ConnectionClosed:

                pass

            except (
                OSError,
                WebSocketException
            ):
                raise WebSocketTransportError(
                    "WebSocket close failed"
                ) from None

            self._connection = None


class WebSocketAuthenticationError(
    WebSocketTransportError
):
    """WebSocket application identity could not be confirmed."""


class WebSocketConfirmationTimeoutError(
    WebSocketTimeoutError
):
    """Application connection confirmation timed out."""


def _validate_expected_user_id(value: str) -> str:

    if not isinstance(value, str):

        raise WebSocketAuthenticationError(
            "Invalid expected user ID"
        )

    try:

        normalized = str(UUID(value))

    except ValueError:

        raise WebSocketAuthenticationError(
            "Invalid expected user ID"
        ) from None

    if value.lower() != normalized:

        raise WebSocketAuthenticationError(
            "Invalid expected user ID"
        )

    return normalized


class WebSocketClient:
    """Authenticated VCCChat application connection.

    The transport handshake and application identity
    confirmation are separate operations.

    Notifications never modify local storage or cursors.
    """

    def __init__(
        self,
        config: ClientConfig,
        *,
        heartbeat_timeout: float = APPLICATION_HEARTBEAT_TIMEOUT,
        pong_send_timeout: float = APPLICATION_PONG_SEND_TIMEOUT
    ):

        for value in (heartbeat_timeout, pong_send_timeout):

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(
                    "Heartbeat timeouts must be finite and positive"
                )

        self._config = config

        self._heartbeat_timeout = float(heartbeat_timeout)

        self._pong_send_timeout = float(pong_send_timeout)

        self._heartbeat_deadline = None

        self._transport = WebSocketTransport(config)

        self._lifecycle_lock = asyncio.Lock()

        self._started = False

        self._connection_id = None

        self._user_id = None

        self._pending_sync = False

        self._sync_signal = asyncio.Event()

        self._receiver_task = None

    @property
    def config(self) -> ClientConfig:

        return self._config

    @property
    def is_connected(self) -> bool:

        return (
            self._connection_id is not None
            and self._user_id is not None
            and self._transport.is_open
        )

    @property
    def connection_id(self) -> str | None:

        if not self.is_connected:
            return None

        return self._connection_id

    @property
    def user_id(self) -> str | None:

        if not self.is_connected:
            return None

        return self._user_id

    @property
    def pending_sync(self) -> bool:

        return (
            self.is_connected
            and self._pending_sync
        )

    def take_pending_sync(self) -> bool:
        """Consume the accumulated synchronization signal."""

        if not self.is_connected:

            raise WebSocketTransportStateError(
                "WebSocket identity is not confirmed"
            )

        pending = self._pending_sync

        self._pending_sync = False

        self._sync_signal.clear()

        return pending

    def _mark_pending_sync(self):

        self._pending_sync = True

        self._sync_signal.set()

    def _clear_identity(self):

        self._heartbeat_deadline = None

        self._connection_id = None

        self._user_id = None

        self._pending_sync = False

        # Wake waiters belonging to the old connection.
        self._sync_signal.set()

        # Never reuse synchronization signals across sessions.
        self._sync_signal = asyncio.Event()

    async def _confirm_connection(
        self,
        expected_user_id: str
    ):

        try:

            async with asyncio.timeout(
                self._config.connect_timeout
            ):

                while True:

                    raw = await self._transport.receive_text()

                    event = parse_server_event(raw)

                    if (
                        event.type
                        == WebSocketEventType.CONNECTION_ESTABLISHED
                    ):

                        if (
                            event.data["user_id"]
                            != expected_user_id
                        ):

                            raise WebSocketAuthenticationError(
                                "WebSocket user identity mismatch"
                            )

                        if not self._transport.is_open:

                            raise WebSocketTransportStateError(
                                "WebSocket closed before confirmation"
                            )

                        self._user_id = expected_user_id

                        self._connection_id = (
                            event.data["connection_id"]
                        )

                        self._heartbeat_deadline = (
                            asyncio.get_running_loop().time()
                            + self._heartbeat_timeout
                        )

                        return

                    if event.type == WebSocketEventType.PING:

                        await self._transport.send_text(
                            encode_pong(
                                event.data["ping_id"]
                            )
                        )

                        continue

                    if event.type == WebSocketEventType.PONG:

                        continue

                    if event.type == WebSocketEventType.ERROR:

                        raise WebSocketProtocolError(
                            "Server error before connection confirmation"
                        )

                    if event.requires_sync:

                        self._mark_pending_sync()

        except TimeoutError:

            raise WebSocketConfirmationTimeoutError(
                "WebSocket connection confirmation timed out"
            ) from None

    async def connect(
        self,
        *,
        access_token: str,
        expected_user_id: str
    ):
        """Open and confirm the authenticated application connection."""

        user_id = _validate_expected_user_id(
            expected_user_id
        )

        async with self._lifecycle_lock:

            if self._started:

                raise WebSocketTransportStateError(
                    "Close existing WebSocket client first"
                )

            self._clear_identity()

            self._started = True

            try:

                await self._transport.open(
                    access_token=access_token
                )

                await self._confirm_connection(
                    user_id
                )

            except BaseException as error:

                try:

                    await self._close_locked()

                except Exception:

                    # Preserve the primary failure without
                    # exposing secondary exception details.
                    error.add_note(
                        "WebSocket cleanup failed; close must be retried"
                    )

                raise

    async def _close_locked(self):

        self._clear_identity()

        receiver = self._receiver_task

        if receiver is not None:

            receiver.cancel()

            await asyncio.gather(
                receiver,
                return_exceptions=True
            )

        if not self._started:

            return

        await self._transport.aclose()

        self._started = False

    async def aclose(self):
        """Close the connection and discard its session identity."""

        async with self._lifecycle_lock:

            await self._close_locked()


    @property
    def receiver_running(self) -> bool:
        """Indicate whether the receive task is active."""

        return (
            self._receiver_task is not None
            and not self._receiver_task.done()
        )

    async def wait_for_sync(self):
        """Wait for a synchronization notification.

        This operation does not consume the signal.
        The synchronization coordinator must call
        take_pending_sync() before beginning its work.

        Signals belong to one authenticated connection.
        """

        if not self.is_connected:

            raise WebSocketTransportStateError(
                "WebSocket identity is not confirmed"
            )

        signal = self._sync_signal

        while True:

            if (
                signal is not self._sync_signal
                or not self.is_connected
            ):

                raise WebSocketTransportStateError(
                    "WebSocket connection changed"
                )

            if self._pending_sync:

                return

            await signal.wait()

    async def _dispatch_event(self, event):
        """Handle one validated application event."""

        if (
            event.type
            == WebSocketEventType.CONNECTION_ESTABLISHED
        ):

            raise WebSocketProtocolError(
                "Unexpected connection confirmation"
            )

        if event.type == WebSocketEventType.PING:

            await self._transport.send_text(
                encode_pong(
                    event.data["ping_id"]
                )
            )

            return

        if event.type == WebSocketEventType.PONG:

            return

        if event.type == WebSocketEventType.ERROR:

            raise WebSocketProtocolError(
                "Server reported a WebSocket protocol error"
            )

        if event.requires_sync:

            self._mark_pending_sync()

    async def _receive_with_heartbeat_deadline(self):

        deadline = self._heartbeat_deadline

        if deadline is None:
            raise WebSocketTransportStateError(
                "Application heartbeat is not initialized"
            )

        loop = asyncio.get_running_loop()

        if loop.time() >= deadline:
            raise WebSocketHeartbeatTimeoutError(
                "receive_ping"
            )

        timer = asyncio.timeout_at(deadline)

        try:

            async with timer:

                raw = await self._transport.receive_text()

        except TimeoutError:

            if timer.expired():
                raise WebSocketHeartbeatTimeoutError(
                    "receive_ping"
                ) from None

            raise

        # Buffered messages may complete without suspending.
        if loop.time() >= deadline:
            raise WebSocketHeartbeatTimeoutError(
                "receive_ping"
            )

        return raw

    async def _dispatch_heartbeat_event(self, event):

        loop = asyncio.get_running_loop()

        if loop.time() >= self._heartbeat_deadline:
            raise WebSocketHeartbeatTimeoutError(
                "receive_ping"
            )

        self._heartbeat_deadline = (
            loop.time() + self._heartbeat_timeout
        )

        deadline = min(
            self._heartbeat_deadline,
            loop.time() + self._pong_send_timeout
        )

        timer = asyncio.timeout_at(deadline)

        try:

            async with timer:

                await self._dispatch_event(event)

        except TimeoutError:

            if timer.expired():
                raise WebSocketHeartbeatTimeoutError(
                    "send_pong"
                ) from None

            raise

        if loop.time() >= deadline:
            raise WebSocketHeartbeatTimeoutError(
                "send_pong"
            )

    async def run_receiver(self):
        """Continuously receive and dispatch server events.

        Run this coroutine in a dedicated asyncio task.
        The caller owns and supervises that task.

        Transport failures and protocol errors propagate
        to the caller. The application identity is
        invalidated whenever the receive task terminates.

        The caller must close the client before reconnecting.
        """

        if self._receiver_task is not None:

            raise WebSocketTransportStateError(
                "WebSocket receiver is already running"
            )

        if not self.is_connected:

            raise WebSocketTransportStateError(
                "WebSocket identity is not confirmed"
            )

        task = asyncio.current_task()

        if task is None:

            raise WebSocketTransportStateError(
                "WebSocket receiver requires an asyncio task"
            )

        self._receiver_task = task

        try:

            while True:

                raw = await self._receive_with_heartbeat_deadline()

                event = parse_server_event(raw)

                if event.type == WebSocketEventType.PING:

                    await self._dispatch_heartbeat_event(event)

                else:

                    await self._dispatch_event(event)

                # Do not let a large backlog of already
                # buffered messages monopolize the event loop.
                await asyncio.sleep(0)

        finally:

            self._clear_identity()

            self._receiver_task = None
