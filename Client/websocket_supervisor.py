"""WebSocket reconnection policy and supervision."""

import asyncio
import math
import random

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID
from enum import StrEnum

from Client.config import ClientConfig
from Client.websocket import (
    WebSocketClient,
    WebSocketAuthenticationError,
    WebSocketClosedError,
    WebSocketHandshakeError,
    WebSocketTimeoutError,
    WebSocketTransportError,
    WebSocketTransportStateError
)
from Client.websocket_models import (
    WebSocketProtocolError
)


class ReconnectDecision(StrEnum):
    """Decision after a WebSocket connection failure."""

    RETRY = "RETRY"

    AUTH_REQUIRED = "AUTH_REQUIRED"

    FATAL = "FATAL"

    STOP = "STOP"


RETRYABLE_CLOSE_CODES = frozenset({
    1000,
    1001,
    1006,
    1011,
    1012,
    1013,
    4408
})


FATAL_LOCAL_CLOSE_CODES = frozenset({
    1002,
    1003,
    1007,
    1008,
    1009,
    1010,
    1015
})


RETRYABLE_HTTP_STATUS_CODES = frozenset({
    429,
    502,
    503,
    504
})


AUTH_HTTP_STATUS_CODES = frozenset({
    401,
    403
})


def classify_reconnect_error(
    error: BaseException
) -> ReconnectDecision:
    """Classify a failure without accessing its private payload."""

    if isinstance(error, asyncio.CancelledError):

        return ReconnectDecision.STOP

    if isinstance(
        error,
        (
            WebSocketAuthenticationError,
            WebSocketTransportStateError,
            WebSocketProtocolError
        )
    ):

        return ReconnectDecision.FATAL

    if isinstance(error, WebSocketClosedError):

        # A local protocol rejection must not become
        # retryable merely because no close was received.
        if error.sent_code in FATAL_LOCAL_CLOSE_CODES:

            return ReconnectDecision.FATAL

        if error.received_code == 4401:

            return ReconnectDecision.AUTH_REQUIRED

        if error.code in RETRYABLE_CLOSE_CODES:

            return ReconnectDecision.RETRY

        return ReconnectDecision.FATAL

    if isinstance(error, WebSocketHandshakeError):

        if error.status_code in AUTH_HTTP_STATUS_CODES:

            return ReconnectDecision.AUTH_REQUIRED

        if error.status_code in RETRYABLE_HTTP_STATUS_CODES:

            return ReconnectDecision.RETRY

        return ReconnectDecision.FATAL

    if isinstance(error, WebSocketTimeoutError):

        return ReconnectDecision.RETRY

    # The validated transport currently uses this exact
    # exception for generic communication failures.
    if type(error) is WebSocketTransportError:

        return ReconnectDecision.RETRY

    # Unknown errors must not cause infinite retry loops.
    return ReconnectDecision.FATAL


class ReconnectBackoff:
    """Bounded exponential backoff with equal jitter.

    This component never sleeps, connects or modifies
    authentication and synchronization state.

    One instance belongs to one connection supervisor.
    """

    def __init__(
        self,
        config: ClientConfig,
        *,
        random_source: Callable[[], float] | None = None
    ):

        self._initial_delay = float(
            config.reconnect_initial_delay
        )

        self._max_delay = float(
            config.reconnect_max_delay
        )

        if (
            random_source is not None
            and not callable(random_source)
        ):
            raise ValueError(
                "Random source must be callable"
            )

        self._random_source = (
            random.random
            if random_source is None
            else random_source
        )

        self.reset()

    @property
    def attempts(self) -> int:
        """Number of delays generated since reset."""

        return self._attempts

    @property
    def next_ceiling(self) -> float:
        """Upper bound for the next reconnection delay."""

        return self._next_ceiling

    def reset(self):
        """Reset after explicitly confirmed recovery."""

        self._attempts = 0

        self._next_ceiling = self._initial_delay

    def next_delay(self) -> float:
        """Generate the next positive bounded retry delay."""

        ceiling = self._next_ceiling

        sample = self._random_source()

        if (
            isinstance(sample, bool)
            or not isinstance(sample, (int, float))
            or not 0 <= sample <= 1
        ):

            raise ValueError(
                "Random sample must be between zero and one"
            )

        delay = ceiling * (
            0.5 + 0.5 * float(sample)
        )

        # Protect even the smallest positive float
        # against rounding to zero.
        delay = min(
            ceiling,
            max(
                math.ulp(0.0),
                delay
            )
        )

        self._attempts += 1

        # Saturate instead of calculating an unbounded
        # exponential power for large retry counts.
        self._next_ceiling = min(
            self._max_delay,
            ceiling * 2.0
        )

        return delay


class SupervisorState(StrEnum):
    """WebSocket-specific lifecycle state."""

    IDLE = "IDLE"

    CONNECTING = "CONNECTING"

    CONNECTED = "CONNECTED"

    CLOSING = "CLOSING"

    BACKOFF = "BACKOFF"

    AUTH_REQUIRED = "AUTH_REQUIRED"

    FAILED = "FAILED"

    STOPPED = "STOPPED"


@dataclass(frozen=True, slots=True)
class SupervisorStatus:
    """Immutable observation of the supervisor lifecycle.

    This snapshot contains no authentication credentials.
    Revisions identify changes within one supervisor instance.
    """

    revision: int

    state: SupervisorState

    generation: int

    connected: bool

    recovered: bool

    running: bool

    stopping: bool


class SupervisorCleanupError(WebSocketTransportError):
    """The previous connection could not be closed safely."""


class _SessionUnavailable(Exception):
    """The original authenticated session is no longer available."""


@dataclass(frozen=True, slots=True)
class SupervisorCredentials:
    """Credentials bound to one logical authentication session.

    The caller must provide a unique session key for each
    authentication session and return None after invalidation.
    """

    session_key: str = field(repr=False)

    user_id: str

    access_token: str = field(repr=False)

    def __post_init__(self):

        if (
            not isinstance(self.session_key, str)
            or not self.session_key.strip()
        ):

            raise ValueError(
                "Invalid session key"
            )

        if not isinstance(self.user_id, str):

            raise ValueError(
                "Invalid user ID"
            )

        try:

            normalized = str(UUID(self.user_id))

        except ValueError:

            raise ValueError(
                "Invalid user ID"
            ) from None

        if self.user_id.lower() != normalized:

            raise ValueError(
                "Invalid user ID"
            )

        object.__setattr__(
            self,
            "user_id",
            normalized
        )

        if (
            not isinstance(self.access_token, str)
            or not self.access_token
            or any(
                not 33 <= ord(char) <= 126
                for char in self.access_token
            )
        ):

            raise ValueError(
                "Invalid access token"
            )


class WebSocketSupervisor:
    """Supervise one authenticated WebSocket connection.

    Run run() in a dedicated asyncio task.

    The credential provider must be synchronous and must
    return valid credentials or None.

    This supervisor does not renew tokens, synchronize
    storage or transition the application to ONLINE.
    """

    def __init__(
        self,
        config: ClientConfig,
        *,
        credential_provider: Callable[
            [], SupervisorCredentials | None
        ],
        random_source: Callable[[], float] | None = None,
        sleep: Callable[
            [float], Awaitable[None]
        ] = asyncio.sleep
    ):

        if not callable(credential_provider):

            raise ValueError(
                "Credential provider must be callable"
            )

        if not callable(sleep):

            raise ValueError(
                "Sleep function must be callable"
            )

        self._credential_provider = credential_provider

        self._sleep = sleep

        self._client = WebSocketClient(config)

        self._backoff = ReconnectBackoff(
            config,
            random_source=random_source
        )

        self._state = SupervisorState.IDLE

        self._state_changed = asyncio.Event()

        self._status_revision = 0

        self._task = None

        self._stop_requested = False

        self._stop_lock = asyncio.Lock()

        self._closing = False

        self._cleanup_required = False

        self._connection_generation = 0

        self._active_credentials = None

        self._confirmed_generation = None

        self._last_decision = None

    @property
    def state(self) -> SupervisorState:

        return self._state

    @property
    def running(self) -> bool:

        return self._task is not None

    @property
    def is_connected(self) -> bool:

        return (
            self._state == SupervisorState.CONNECTED
            and self._client.is_connected
        )

    @property
    def connection_generation(self) -> int:

        return self._connection_generation

    @property
    def retry_attempts(self) -> int:

        return self._backoff.attempts

    @property
    def last_decision(self) -> ReconnectDecision | None:

        return self._last_decision

    @property
    def cleanup_required(self) -> bool:

        return self._cleanup_required

    @property
    def status(self) -> SupervisorStatus:
        """Return the current immutable supervisor status."""

        connected = self.is_connected

        stopping = (
            self.running
            and self._stop_requested
        )

        recovered = (
            connected
            and not stopping
            and self._confirmed_generation
            == self._connection_generation
        )

        return SupervisorStatus(
            revision=self._status_revision,
            state=self._state,
            generation=self._connection_generation,
            connected=connected,
            recovered=recovered,
            running=self.running,
            stopping=stopping
        )

    async def wait_for_status(
        self,
        *,
        after_revision: int
    ) -> SupervisorStatus:
        """Wait for a newer status without polling.

        Observers receive the latest snapshot rather than
        an unbounded history of intermediate transitions.

        Observers may remain attached across restarts
        of the same supervisor instance.
        """

        if (
            type(after_revision) is not int
            or after_revision < 0
            or after_revision > self._status_revision
        ):

            raise ValueError(
                "Invalid supervisor status revision"
            )

        while True:

            current = self.status

            if current.revision > after_revision:

                return current

            signal = self._state_changed

            await signal.wait()

    def _publish_status(self):
        """Notify status and connection observers."""

        self._status_revision += 1

        previous_signal = self._state_changed

        self._state_changed = asyncio.Event()

        previous_signal.set()

    def _set_state(
        self,
        state: SupervisorState
    ):
        """Publish a lifecycle transition to connection waiters."""

        if self._state == state:

            return

        self._state = state

        self._publish_status()

    def is_current_generation(
        self,
        generation: int
    ) -> bool:
        """Check whether a generation is currently connected."""

        return (
            type(generation) is int
            and generation > 0
            and self.is_connected
            and generation == self._connection_generation
        )

    def _require_generation(
        self,
        generation: int
    ):
        """Prevent access to notifications from another generation."""

        if not self.is_current_generation(generation):

            raise WebSocketTransportStateError(
                "WebSocket connection generation is not active"
            )

    async def wait_for_connection(
        self,
        *,
        after_generation: int = 0
    ) -> int:
        """Wait for an authenticated connection newer than a generation.

        The supervisor run task must already have started.

        A waiter belongs to the current run and must not
        silently attach to a later supervisor execution.
        """

        if (
            type(after_generation) is not int
            or after_generation < 0
        ):

            raise ValueError(
                "Invalid connection generation"
            )

        run_task = self._task

        if run_task is None:

            raise WebSocketTransportStateError(
                "WebSocket supervisor is not running"
            )

        terminal_states = {
            SupervisorState.AUTH_REQUIRED,
            SupervisorState.FAILED,
            SupervisorState.STOPPED
        }

        while True:

            if (
                self._task is not run_task
                or self._state in terminal_states
            ):

                raise WebSocketTransportStateError(
                    "WebSocket supervision ended"
                )

            if (
                self.is_connected
                and not self._stop_requested
                and self._connection_generation > after_generation
            ):

                return self._connection_generation

            # A stop request is not a terminal state.
            # Wait for physical cleanup to finish before
            # reporting STOPPED or FAILED to consumers.
            signal = self._state_changed

            await signal.wait()

    def pending_sync(
        self,
        generation: int
    ) -> bool:
        """Inspect the notification signal without consuming it."""

        self._require_generation(generation)

        return self._client.pending_sync

    def take_pending_sync(
        self,
        generation: int
    ) -> bool:
        """Consume the signal belonging to the current generation."""

        self._require_generation(generation)

        return self._client.take_pending_sync()

    async def wait_for_sync(
        self,
        generation: int
    ):
        """Wait for a signal belonging to one connection generation."""

        self._require_generation(generation)

        await self._client.wait_for_sync()

        # The connection may have changed while awaiting.
        self._require_generation(generation)

    def matches_credentials(
        self,
        generation: int,
        credentials: SupervisorCredentials
    ) -> bool:
        """Check session binding without exposing credentials."""

        if (
            not self.is_current_generation(generation)
            or not isinstance(
                credentials,
                SupervisorCredentials
            )
            or self._active_credentials != credentials
        ):

            return False

        try:

            self._read_credentials(credentials)

        except _SessionUnavailable:

            return False

        return True

    def _invalidate_recovery(self, generation: int) -> bool:
        """Invalidate only the current connection's recovery."""

        if not self.is_current_generation(generation):
            return False

        if self._confirmed_generation == generation:
            self._confirmed_generation = None
            self._publish_status()

        return True

    def confirm_recovery(
        self,
        generation: int
    ) -> bool:
        """Reset backoff only for the current recovered connection.

        The synchronization coordinator must call this
        only after successful synchronization.
        """

        if (
            type(generation) is not int
            or not self.is_connected
            or generation != self._connection_generation
        ):

            return False

        if self._confirmed_generation != generation:

            self._backoff.reset()

            self._confirmed_generation = generation

            self._publish_status()

        return True

    def _read_credentials(
        self,
        expected: SupervisorCredentials | None = None
    ) -> SupervisorCredentials:

        credentials = self._credential_provider()

        if credentials is None:

            raise _SessionUnavailable()

        if not isinstance(
            credentials,
            SupervisorCredentials
        ):

            raise TypeError(
                "Invalid credential provider result"
            )

        if (
            expected is not None
            and credentials != expected
        ):

            raise _SessionUnavailable()

        return credentials

    async def _close_client(self):
        """Close the old connection before permitting another.

        Shield physical cleanup from cancellation of the
        supervising task and wait for cleanup to finish.
        """

        if not self._cleanup_required:

            return

        self._closing = True

        cancelled = False

        try:

            close_task = asyncio.create_task(
                self._client.aclose()
            )

            while not close_task.done():

                try:

                    await asyncio.shield(close_task)

                except asyncio.CancelledError:

                    cancelled = True

                except Exception:

                    break

            try:

                close_task.result()

            except (Exception, asyncio.CancelledError):

                raise SupervisorCleanupError(
                    "WebSocket cleanup failed; retry close before restart"
                ) from None

            self._cleanup_required = False

            if cancelled:

                raise asyncio.CancelledError()

        finally:

            self._closing = False

    async def run(self):
        """Run reconnection supervision in one dedicated task."""

        if (
            self._task is not None
            or self._closing
            or self._stop_lock.locked()
        ):

            raise WebSocketTransportStateError(
                "WebSocket supervisor is already active"
            )

        if self._cleanup_required:

            raise WebSocketTransportStateError(
                "Previous WebSocket cleanup is required"
            )

        task = asyncio.current_task()

        if task is None:

            raise WebSocketTransportStateError(
                "Supervisor requires an asyncio task"
            )

        self._task = task

        self._stop_requested = False

        self._last_decision = None

        self._backoff.reset()

        self._confirmed_generation = None

        self._publish_status()

        credentials = None

        try:

            while not self._stop_requested:

                credentials = self._read_credentials(
                    credentials
                )

                self._set_state(SupervisorState.CONNECTING)

                self._cleanup_required = True

                failure = None

                try:

                    await self._client.connect(
                        access_token=credentials.access_token,
                        expected_user_id=credentials.user_id
                    )

                    if self._stop_requested:

                        break

                    self._read_credentials(credentials)

                    self._active_credentials = credentials

                    self._connection_generation += 1

                    self._set_state(SupervisorState.CONNECTED)

                    await self._client.run_receiver()

                    raise WebSocketTransportStateError(
                        "WebSocket receiver returned unexpectedly"
                    )

                except _SessionUnavailable:

                    raise

                except Exception as error:

                    failure = error

                finally:

                    self._active_credentials = None

                    self._set_state(SupervisorState.CLOSING)

                    await self._close_client()

                if self._stop_requested:

                    break

                decision = classify_reconnect_error(
                    failure
                )

                self._last_decision = decision

                if decision == ReconnectDecision.AUTH_REQUIRED:

                    self._set_state(SupervisorState.AUTH_REQUIRED)

                    return

                if decision == ReconnectDecision.STOP:

                    break

                if decision != ReconnectDecision.RETRY:

                    raise failure

                # Do not retry with expired or replaced
                # credentials, even when the network failed.
                self._read_credentials(credentials)

                delay = self._backoff.next_delay()

                self._set_state(SupervisorState.BACKOFF)

                await self._sleep(delay)

                # The next iteration validates the same
                # credentials again before connecting.

            self._last_decision = ReconnectDecision.STOP

            self._set_state(SupervisorState.STOPPED)

        except _SessionUnavailable:

            self._last_decision = ReconnectDecision.AUTH_REQUIRED

            self._set_state(SupervisorState.AUTH_REQUIRED)

        except asyncio.CancelledError:

            self._last_decision = ReconnectDecision.STOP

            self._set_state(SupervisorState.STOPPED)

            raise

        except Exception:

            self._last_decision = ReconnectDecision.FATAL

            self._set_state(SupervisorState.FAILED)

            raise

        finally:

            self._task = None

            self._publish_status()

    async def stop(self):
        """Stop reconnection and wait for connection cleanup.

        If a previous cleanup failed, retry that cleanup
        without establishing another connection.
        """

        if asyncio.current_task() is self._task:

            raise WebSocketTransportStateError(
                "Supervisor cannot stop itself"
            )

        async with self._stop_lock:

            task = self._task

            if task is not None:

                if not self._stop_requested:

                    self._stop_requested = True

                    self._publish_status()

                    if not self._closing:

                        task.cancel()

                try:

                    await asyncio.shield(task)

                except asyncio.CancelledError:

                    current = asyncio.current_task()

                    if (
                        not task.cancelled()
                        or (
                            current is not None
                            and current.cancelling()
                        )
                    ):

                        raise

                return

            if self._cleanup_required:

                self._set_state(SupervisorState.CLOSING)

                try:

                    await self._close_client()

                finally:

                    if self._cleanup_required:

                        self._set_state(SupervisorState.FAILED)

                        self._last_decision = ReconnectDecision.FATAL

                    else:

                        self._set_state(SupervisorState.STOPPED)

                        self._last_decision = ReconnectDecision.STOP
