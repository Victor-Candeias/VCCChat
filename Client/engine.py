"""Application-independent VCCChat client lifecycle."""

import asyncio

from dataclasses import dataclass, replace
from uuid import uuid4
from time import monotonic

import httpx

from Client.auth import (
    AuthClient,
    AuthenticatedUser,
    AuthStateError
)
from Client.config import ClientConfig
from Client.rest import RestClient, RestHTTPError

from Client.rest import SyncCursorError
from Client.state import ClientState
from Client.sync_coordinator import SynchronizationCoordinator

from Client.websocket_supervisor import (
    SupervisorCredentials,
    SupervisorState,
    SupervisorStatus,
    WebSocketSupervisor
)


class ClientEngineError(RuntimeError):
    """Client engine lifecycle failure."""


class ClientEngineStateError(ClientEngineError):
    """Invalid client engine lifecycle operation."""


@dataclass(frozen=True, slots=True)
class ClientEngineStatus:
    """Immutable client lifecycle snapshot.

    Contains no credentials, tokens or private account data.
    Revisions are scoped to one ClientEngine instance.
    """

    revision: int

    state: ClientState

    started: bool

    stopping: bool

    cleanup_failed: bool


class ClientEngine:
    """Own the lifecycle of a single application client.

    The engine is independent of graphical interfaces.

    All asynchronous operations must execute on the
    same event loop.

    STOPPED is terminal for this instance. Applications
    requiring another lifecycle must create a new engine.
    """

    def __init__(
        self,
        config: ClientConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None
    ):

        if not isinstance(config, ClientConfig):

            raise TypeError(
                "Valid client configuration required"
            )

        self._config = config

        self._transport = transport

        self._rest: RestClient | None = None

        self._auth: AuthClient | None = None

        self._session_key: str | None = None

        self._expiry_task: asyncio.Task | None = None

        self._shutdown_other_failure = False

        self._supervisor: WebSocketSupervisor | None = None

        self._supervisor_task: asyncio.Task | None = None

        self._supervisor_observer: asyncio.Task | None = None

        self._coordinator: SynchronizationCoordinator | None = None

        self._coordinator_task: asyncio.Task | None = None

        self._sync_failure_state: ClientState | None = None

        self._lifecycle_lock = asyncio.Lock()

        self._status_changed = asyncio.Event()

        self._status = ClientEngineStatus(
            revision=0,
            state=ClientState.DISCONNECTED,
            started=False,
            stopping=False,
            cleanup_failed=False
        )

    @property
    def config(self) -> ClientConfig:

        return self._config

    @property
    def status(self) -> ClientEngineStatus:

        current = self._status

        if (
            current.state == ClientState.ONLINE
            and not current.stopping
        ):

            if not self.is_authenticated:

                self._publish_status(
                    state=ClientState.AUTH_REQUIRED
                )

            elif (
                self._supervisor is not None
                and self._session_key is not None
            ):

                self._apply_supervisor_status(
                    self._supervisor,
                    self._session_key,
                    self._supervisor.status
                )

            else:

                self._publish_status(
                    state=ClientState.DISCONNECTED
                )

        return self._status

    @property
    def state(self) -> ClientState:

        return self.status.state

    @property
    def started(self) -> bool:

        return self._status.started

    @property
    def is_authenticated(self) -> bool:

        return (
            self._auth is not None
            and self._session_key is not None
            and self._auth.is_authenticated
            and not self._status.stopping
        )

    @property
    def user(self) -> AuthenticatedUser | None:
        """Expose the authenticated user without session tokens."""

        if not self.is_authenticated:

            return None

        session = self._auth.session

        return session.user if session is not None else None

    @property
    def is_connected(self) -> bool:
        """Return whether the current session has a live WebSocket."""

        return (
            self.started
            and self.is_authenticated
            and not self.status.stopping
            and self._sync_failure_state is None
            and self._supervisor is not None
            and self._supervisor.is_connected
        )

    @property
    def is_online(self) -> bool:

        return (
            self.started
            and not self._status.stopping
            and self.is_authenticated
            and self.is_connected
            and self.state == ClientState.ONLINE
            and self._coordinator_task is not None
            and not self._coordinator_task.done()
            and self._supervisor.status.recovered
        )

    def _publish_status(self, **changes):

        current = self._status

        updated = replace(
            current,
            **changes
        )

        if updated == current:

            return

        self._status = replace(
            updated,
            revision=current.revision + 1
        )

        previous_signal = self._status_changed

        self._status_changed = asyncio.Event()

        previous_signal.set()

    async def wait_for_status(
        self,
        *,
        after_revision: int
    ) -> ClientEngineStatus:
        """Wait for a newer lifecycle snapshot without polling.

        Intermediate revisions may be coalesced.
        Observers do not receive authentication credentials.
        """

        if (
            type(after_revision) is not int
            or after_revision < 0
            or after_revision > self.status.revision
        ):

            raise ValueError(
                "Invalid client engine status revision"
            )

        while True:

            current = self.status

            if current.revision > after_revision:

                return current

            signal = self._status_changed

            await signal.wait()

    async def start(self):
        """Initialize client resources without authenticating."""

        async with self._lifecycle_lock:

            if self.state == ClientState.STOPPED:

                raise ClientEngineStateError(
                    "Client engine has been stopped"
                )

            if self.started:

                return

            rest = RestClient(
                self._config,
                transport=self._transport
            )

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            await rest.__aenter__()

            self._rest = rest

            self._auth = auth

            self._publish_status(
                started=True,
                state=ClientState.DISCONNECTED
            )

    def _require_started(self):

        if (
            not self.started
            or self.status.stopping
            or self.state == ClientState.STOPPED
            or self._auth is None
            or self._rest is None
        ):

            raise ClientEngineStateError(
                "Client engine is not available"
            )

    async def login(
        self,
        username: str,
        password: str
    ) -> AuthenticatedUser:
        """Authenticate and bind one private engine session."""

        async with self._lifecycle_lock:

            self._require_started()

            auth = self._auth

            if self._supervisor is not None:

                raise ClientEngineStateError(
                    "Previous WebSocket lifecycle must be closed"
                )

            if auth.session is not None:

                raise ClientEngineStateError(
                    "An authentication session already exists"
                )

            self._session_key = None

            self._publish_status(
                state=ClientState.AUTHENTICATING
            )

            try:

                session = await auth.login(
                    username,
                    password
                )

            except RestHTTPError as error:

                self._publish_status(
                    state=(
                        ClientState.AUTH_REQUIRED
                        if error.status_code in {401, 403}
                        else ClientState.DISCONNECTED
                    )
                )

                raise

            except BaseException:

                self._publish_status(
                    state=ClientState.DISCONNECTED
                )

                raise

            self._session_key = str(uuid4())

            self._expiry_task = asyncio.create_task(
                self._monitor_session_expiry(
                    auth,
                    session,
                    self._session_key
                )
            )

            self._publish_status(
                state=ClientState.CONNECTING
            )

            return session.user

    def _owns_supervisor(
        self,
        supervisor: WebSocketSupervisor,
        session_key: str
    ) -> bool:

        return (
            self._supervisor is supervisor
            and self._session_key == session_key
            and not self._status.stopping
        )

    def _apply_supervisor_status(
        self,
        supervisor: WebSocketSupervisor,
        session_key: str,
        status: SupervisorStatus
    ):
        """Translate connection status without exposing credentials."""

        if not self._owns_supervisor(
            supervisor,
            session_key
        ):

            return

        if self._sync_failure_state is not None:

            self._publish_status(
                state=self._sync_failure_state
            )

            return

        if status.state in {
            SupervisorState.AUTH_REQUIRED,
            SupervisorState.FAILED,
            SupervisorState.STOPPED
        }:

            task = self._coordinator_task

            if task is not None and not task.done():

                task.cancel()

        if status.state == SupervisorState.AUTH_REQUIRED:

            self._session_key = None

            self._publish_status(
                state=ClientState.AUTH_REQUIRED
            )

            return

        if status.state in {
            SupervisorState.FAILED,
            SupervisorState.STOPPED
        }:

            self._publish_status(
                state=ClientState.DISCONNECTED
            )

            return

        if status.state in {
            SupervisorState.BACKOFF,
            SupervisorState.CLOSING
        }:

            self._publish_status(
                state=ClientState.RECONNECTING
            )

            return

        if status.state == SupervisorState.CONNECTING:

            self._publish_status(
                state=(
                    ClientState.RECONNECTING
                    if (
                        status.generation > 0
                        or supervisor.retry_attempts > 0
                    )
                    else ClientState.CONNECTING
                )
            )

            return

        if status.state == SupervisorState.CONNECTED:

            if status.connected and not status.stopping:

                task = self._coordinator_task

                if task is not None and task.done():

                    self._publish_status(
                        state=ClientState.DISCONNECTED
                    )

                    return

                recovered = (
                    status.recovered
                    and getattr(
                        self._coordinator,
                        "_resync_required",
                        False
                    ) is not True
                    and task is not None
                    and not task.done()
                    and self.is_authenticated
                )

                self._publish_status(
                    state=(
                        ClientState.ONLINE
                        if recovered
                        else ClientState.SYNCHRONIZING
                    )
                )

            else:

                self._publish_status(
                    state=ClientState.RECONNECTING
                )

    async def _run_supervisor(
        self,
        supervisor: WebSocketSupervisor,
        session_key: str
    ):
        """Own supervision and consume terminal transport failures."""

        try:

            await supervisor.run()

        except asyncio.CancelledError:

            raise

        except Exception:

            # The supervisor publishes its terminal state.
            # Do not expose transport exceptions or credentials.

            pass

        finally:

            self._apply_supervisor_status(
                supervisor,
                session_key,
                supervisor.status
            )

    async def _observe_supervisor(
        self,
        supervisor: WebSocketSupervisor,
        session_key: str
    ):

        status = supervisor.status

        while self._owns_supervisor(
            supervisor,
            session_key
        ):

            self._apply_supervisor_status(
                supervisor,
                session_key,
                status
            )

            if (
                not status.running
                and status.state in {
                    SupervisorState.AUTH_REQUIRED,
                    SupervisorState.FAILED,
                    SupervisorState.STOPPED
                }
            ):

                return

            if not self._owns_supervisor(
                supervisor,
                session_key
            ):

                return

            status = await supervisor.wait_for_status(
                after_revision=status.revision
            )

    async def _run_synchronization(
        self,
        coordinator: SynchronizationCoordinator,
        supervisor: WebSocketSupervisor,
        session_key: str
    ):
        """Run synchronization within the owned session lifecycle."""

        try:

            if not self._owns_supervisor(
                supervisor,
                session_key
            ):

                return

            if not supervisor.running:

                return

            await coordinator.run()

            if (
                supervisor.running
                and supervisor.state not in {
                    SupervisorState.AUTH_REQUIRED,
                    SupervisorState.FAILED,
                    SupervisorState.STOPPED
                }
            ):

                raise ClientEngineError(
                    "Synchronization ended unexpectedly"
                )

        except asyncio.CancelledError:

            raise

        except Exception as error:

            if not self._owns_supervisor(
                supervisor,
                session_key
            ):

                return

            auth_required = (
                isinstance(error, AuthStateError)
                or (
                    isinstance(error, RestHTTPError)
                    and error.status_code in {401, 403}
                )
            )

            resync_required = (
                isinstance(error, SyncCursorError)
                or getattr(
                    coordinator,
                    "_resync_required",
                    False
                ) is True
            )

            if auth_required:
                self._sync_failure_state = ClientState.AUTH_REQUIRED
            elif resync_required:
                self._sync_failure_state = ClientState.RESYNC_REQUIRED
            else:
                self._sync_failure_state = ClientState.DISCONNECTED

            if auth_required:

                self._session_key = None

            self._publish_status(
                state=self._sync_failure_state
            )

            try:

                await supervisor.stop()

            except Exception:

                # Retain ownership for later cleanup retry.

                pass

    async def connect(
        self,
        *,
        synchronize: bool = False
    ):
        """Start the authenticated WebSocket lifecycle.

        When synchronize=True, also run automatic initial
        and incremental synchronization.

        Returns without waiting for ONLINE.
        """

        if type(synchronize) is not bool:

            raise ValueError(
                "Invalid synchronization option"
            )

        async with self._lifecycle_lock:

            self._require_started()

            if not self.is_authenticated:

                raise ClientEngineStateError(
                    "Authentication required"
                )

            if self._supervisor is not None:

                task = self._supervisor_task

                if (
                    task is not None
                    and not task.done()
                ):

                    if synchronize != (
                        self._coordinator is not None
                    ):

                        raise ClientEngineStateError(
                            "Connection synchronization mode cannot change"
                        )

                    return

                raise ClientEngineStateError(
                    "Previous WebSocket lifecycle must be closed"
                )

            auth = self._auth

            session = auth.session

            session_key = self._session_key

            def credential_provider():

                if (
                    self._auth is not auth
                    or self._session_key != session_key
                    or self.status.stopping
                    or auth.session is not session
                    or not auth.is_authenticated
                ):

                    return None

                return SupervisorCredentials(
                    session_key=session_key,
                    user_id=session.user.id,
                    access_token=session.tokens.access_token
                )

            supervisor = WebSocketSupervisor(
                self._config,
                credential_provider=credential_provider
            )

            coordinator = (
                SynchronizationCoordinator(
                    self._rest,
                    auth,
                    supervisor,
                    session_key=session_key,
                    initialize_if_missing=True
                )
                if synchronize
                else None
            )

            self._supervisor = supervisor

            self._coordinator = coordinator

            self._sync_failure_state = None

            self._publish_status(
                state=ClientState.CONNECTING
            )

            self._supervisor_task = asyncio.create_task(
                self._run_supervisor(
                    supervisor,
                    session_key
                )
            )

            self._supervisor_observer = asyncio.create_task(
                self._observe_supervisor(
                    supervisor,
                    session_key
                )
            )

            if coordinator is not None:

                self._coordinator_task = asyncio.create_task(
                    self._run_synchronization(
                        coordinator,
                        supervisor,
                        session_key
                    )
                )

    async def _stop_synchronization(self):

        task = self._coordinator_task

        if task is not None:

            if not task.done():

                task.cancel()

            await asyncio.gather(
                task,
                return_exceptions=True
            )

        self._coordinator_task = None

        self._coordinator = None

    async def _stop_websocket(self):
        """Stop synchronization and join all owned WebSocket tasks."""

        await self._stop_synchronization()

        supervisor = self._supervisor

        task = self._supervisor_task

        observer = self._supervisor_observer

        if supervisor is None:

            return

        failed = False

        try:

            # The run task may have been scheduled without
            # having entered supervisor.run() yet.

            if (
                task is not None
                and not task.done()
                and not supervisor.running
            ):

                task.cancel()

            await supervisor.stop()

        except Exception:

            failed = True

        finally:

            if observer is not None:

                if not observer.done():

                    observer.cancel()

                await asyncio.gather(
                    observer,
                    return_exceptions=True
                )

            if task is not None:

                await asyncio.gather(
                    task,
                    return_exceptions=True
                )

            self._supervisor_observer = None

            self._supervisor_task = None

        if failed or supervisor.cleanup_required:

            # Retain ownership so a subsequent logout
            # or stop can retry incomplete cleanup.

            raise ClientEngineError(
                "WebSocket cleanup failed"
            )

        self._supervisor = None

        self._sync_failure_state = None

    async def _wait_for_session_expiry(self, session):
        """Wait for the access-token deadline."""

        tokens = session.tokens

        while not tokens.is_expired():

            remaining = max(
                0.0,
                tokens.expires_at - monotonic()
            )

            await asyncio.sleep(remaining)

    async def _monitor_session_expiry(
        self,
        auth,
        session,
        session_key: str
    ):
        """Invalidate an expired session and stop its active work."""

        await self._wait_for_session_expiry(
            session
        )

        async with self._lifecycle_lock:

            if (
                self._auth is not auth
                or auth.session is not session
                or self._session_key != session_key
                or self._status.stopping
                or self._status.state == ClientState.STOPPED
                or not session.tokens.is_expired()
            ):

                return

            self._session_key = None

            self._publish_status(
                state=ClientState.AUTH_REQUIRED
            )

            try:

                await self._stop_websocket()

            except Exception:

                # The existing cleanup mechanism retains
                # supervisor ownership when cleanup fails.
                # Explicit logout or stop can handle it.

                pass

    async def _stop_expiry_monitor(self):
        """Cancel and join the previous session timer."""

        task = self._expiry_task

        if task is None:

            return

        if task is asyncio.current_task():

            return

        if not task.done():

            task.cancel()

        await asyncio.gather(
            task,
            return_exceptions=True
        )

        self._expiry_task = None

    async def _revoke_session(self) -> bool:
        """Invalidate the engine binding before remote revocation."""

        self._session_key = None

        await self._stop_expiry_monitor()

        auth = self._auth

        try:

            await self._stop_websocket()

        finally:

            # Local authentication must be invalidated
            # even if WebSocket cleanup fails.

            result = (
                await auth.logout()
                if auth is not None
                else False
            )

        return result

    async def _logout_session(self):

        try:

            self._session_key = None

            self._publish_status(
                state=ClientState.DISCONNECTED
            )

            return await self._revoke_session()

        finally:

            self._session_key = None

            self._publish_status(
                state=ClientState.DISCONNECTED
            )

    async def logout(self) -> bool:
        """End authentication while keeping the engine started."""

        async with self._lifecycle_lock:

            self._require_started()

            return await self._finish_cleanup(
                self._logout_session()
            )

    async def _finish_cleanup(self, operation):
        """Complete cleanup before propagating cancellation."""

        task = asyncio.create_task(
            operation
        )

        cancelled = False

        # Retain the lifecycle lock until the cleanup
        # task finishes, even under repeated cancellation.

        while not task.done():

            try:

                await asyncio.shield(task)

            except asyncio.CancelledError:

                cancelled = True

            except Exception:

                # Retrieve and propagate the cleanup
                # failure through task.result() below.
                break

        result = task.result()

        if cancelled:

            raise asyncio.CancelledError

        return result

    async def _close_resources(self):
        """Close all owned resources and preserve failure information."""

        other_failed = False

        websocket_failed = False

        completed = False

        auth = self._auth

        rest = self._rest

        self._session_key = None

        try:

            try:

                await self._stop_expiry_monitor()

            except Exception:

                other_failed = True

            try:

                await self._stop_websocket()

            except Exception:

                websocket_failed = True

            try:

                if auth is not None:

                    await auth.logout()

            except Exception:

                other_failed = True

            try:

                if rest is not None:

                    await rest.aclose()

            except Exception:

                other_failed = True

            completed = True

        finally:

            # A failure without a retained supervisor
            # cannot be recovered by WebSocket cleanup.

            self._shutdown_other_failure = (
                other_failed
                or not completed
                or (
                    websocket_failed
                    and self._supervisor is None
                )
            )

            failed = (
                self._shutdown_other_failure
                or websocket_failed
                or self._supervisor is not None
            )

            self._session_key = None

            self._auth = None

            self._rest = None

            self._publish_status(
                state=ClientState.STOPPED,
                started=False,
                stopping=False,
                cleanup_failed=failed
            )

        if failed:

            raise ClientEngineError(
                "Client resource cleanup failed"
            )

    async def _retry_stopped_websocket(self):
        """Retry only an incomplete WebSocket cleanup.

        The engine remains terminally STOPPED.
        Authentication and REST resources are not reopened.
        """

        try:

            await self._stop_websocket()

        except Exception:

            self._publish_status(
                cleanup_failed=True
            )

            raise ClientEngineError(
                "Client resource cleanup failed"
            ) from None

        failed = (
            self._shutdown_other_failure
            or self._supervisor is not None
        )

        self._publish_status(
            cleanup_failed=failed
        )

        if failed:

            raise ClientEngineError(
                "Client resource cleanup failed"
            )

    async def stop(self):
        """Terminate the engine and release its resources.

        Cancellation of the caller does not interrupt
        resource cleanup after shutdown has started.
        """

        async with self._lifecycle_lock:

            if self.state == ClientState.STOPPED:

                if self.status.cleanup_failed:

                    if self._supervisor is not None:

                        await self._finish_cleanup(
                            self._retry_stopped_websocket()
                        )

                        return

                    raise ClientEngineError(
                        "Client resource cleanup failed"
                    )

                return

            self._publish_status(
                state=ClientState.DISCONNECTED,
                stopping=True
            )

            await self._finish_cleanup(
                self._close_resources()
            )
