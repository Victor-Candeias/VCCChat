"""Coordinate incremental REST synchronization and WebSocket signals."""

import asyncio

from Client.auth import AuthClient, AuthStateError
from Client.rest import RestClient
from Client.sync import SyncEngine, SyncStateError

from Client.websocket import (
    WebSocketTransportStateError
)

from Client.websocket_supervisor import (
    SupervisorCredentials,
    SupervisorState,
    WebSocketSupervisor
)


class SynchronizationCoordinator:
    """Coordinate synchronization for one authenticated session.

    The controller must start the WebSocket supervisor first.

    One coordinator belongs to one authenticated session.
    The controller owns the run task and must cancel and await
    it during logout or session replacement.

    REST remains the source of truth. This component never
    writes SQLite data or advances cursors directly.
    """

    def __init__(
        self,
        rest: RestClient,
        auth: AuthClient,
        supervisor: WebSocketSupervisor,
        *,
        session_key: str,
        initialize_if_missing: bool = False
    ):

        if type(initialize_if_missing) is not bool:

            raise ValueError(
                "Invalid automatic initialization option"
            )

        session = auth.session

        if (
            session is None
            or session.tokens.is_expired()
            or session.account_id is None
            or session.server_url != rest.config.base_url
        ):

            raise AuthStateError(
                "Valid local authentication session required"
            )

        self._auth = auth

        self._session = session

        self._supervisor = supervisor

        self._credentials = SupervisorCredentials(
            session_key=session_key,
            user_id=session.user.id,
            access_token=session.tokens.access_token
        )

        self._engine = SyncEngine(
            rest,
            auth
        )

        self._sync_interval = float(
            rest.config.sync_interval
        )

        self._initialize_if_missing = initialize_if_missing

        self._initialization_checked = False

        self._running = False

        self._synchronizing = False

        self._resync_required = False

    @property
    def running(self) -> bool:

        return self._running

    @property
    def synchronizing(self) -> bool:

        return self._synchronizing

    def _validate_session(self):

        if (
            self._auth.session is not self._session
            or self._session.tokens.is_expired()
        ):

            raise AuthStateError(
                "Synchronization session is no longer valid"
            )

    def _validate_generation(self, generation: int):

        self._validate_session()

        if not self._supervisor.matches_credentials(
            generation,
            self._credentials
        ):

            raise AuthStateError(
                "WebSocket and REST sessions do not match"
            )

    def _mark_resync_required(self, generation: int):
        """Mark account recovery as incomplete."""

        self._resync_required = True
        self._supervisor._invalidate_recovery(generation)

    async def _synchronize(self, generation: int):

        self._synchronizing = True

        try:

            if (
                self._initialize_if_missing
                and not self._initialization_checked
            ):

                await self._engine.initialize_if_missing()

                self._validate_session()

                self._initialization_checked = True

                # A completed full snapshot remains valid,
                # but an obsolete generation cannot start
                # another synchronization operation.

                if not self._supervisor.is_current_generation(
                    generation
                ):

                    return

                self._validate_generation(generation)

            self._engine._on_cursor_rejected = (
                lambda: self._mark_resync_required(generation)
            )

            try:
                await self._engine.incremental_sync()
            finally:
                self._engine._on_cursor_rejected = None

        finally:

            self._synchronizing = False

    async def _wait_for_trigger(
        self,
        generation: int
    ):
        """Wait for notification or periodic synchronization."""

        timer = asyncio.timeout(
            self._sync_interval
        )

        try:

            async with timer:

                await self._supervisor.wait_for_sync(
                    generation
                )

        except TimeoutError:

            if not timer.expired():

                raise

    async def _run_generation(
        self,
        generation: int
    ):
        """Run serial synchronization for one connection."""

        supervisor = self._supervisor

        while supervisor.is_current_generation(generation):

            self._validate_generation(generation)

            # Consume existing signals before the REST request.
            # Later notifications remain pending.
            supervisor.take_pending_sync(generation)

            await self._synchronize(generation)

            self._validate_session()

            # An old generation must never confirm recovery
            # or consume notifications from a new connection.
            if not supervisor.is_current_generation(generation):

                return

            self._validate_generation(generation)

            if supervisor.pending_sync(generation):

                await asyncio.sleep(0)

                continue

            if not supervisor.confirm_recovery(generation):

                return

            self._resync_required = False

            try:

                await self._wait_for_trigger(generation)

            except WebSocketTransportStateError:

                if supervisor.is_current_generation(generation):

                    raise

                return

    async def run(self):
        """Run until cancelled, stopped or a failure occurs."""

        if self._running:

            raise SyncStateError(
                "Synchronization coordinator is already running"
            )

        self._running = True

        self._initialization_checked = False

        generation = 0

        try:

            while True:

                self._validate_session()

                try:

                    generation = (
                        await self._supervisor.wait_for_connection(
                            after_generation=generation
                        )
                    )

                except WebSocketTransportStateError:

                    if (
                        self._supervisor.state
                        == SupervisorState.STOPPED
                    ):

                        return

                    if (
                        self._supervisor.state
                        == SupervisorState.AUTH_REQUIRED
                    ):

                        raise AuthStateError(
                            "WebSocket authentication required"
                        ) from None

                    raise

                # Every authenticated generation requires
                # at least one incremental synchronization.
                await self._run_generation(generation)

        finally:

            self._running = False

            self._synchronizing = False
