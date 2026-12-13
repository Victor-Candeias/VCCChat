"""ClientEngine authentication and session ownership tests."""

import asyncio

import httpx
import pytest

from Client.auth import AuthenticatedUser
from Client.config import ClientConfig
from Client.engine import (
    ClientEngine,
    ClientEngineError,
    ClientEngineStateError
)
from Client.rest import RestHTTPError
from Client.state import ClientState
from Client.storage import LocalStorage

from tests.client.test_sync import (
    engine_transport,
    ENGINE_USERNAME,
    ENGINE_PASSWORD
)


LOGIN = "/api/v1/auth/login"
PROFILE = "/api/v1/users/me"
LOGOUT = "/api/v1/auth/logout"


async def wait(awaitable):

    return await asyncio.wait_for(
        awaitable,
        timeout=5.0
    )


class SessionTransport(httpx.MockTransport):

    def __init__(self):

        self.paths = []

        self.login_status = 200

        self.logout_status = 200

        self.profile_started = asyncio.Event()

        self.profile_gate = None

        self.logout_started = asyncio.Event()

        self.logout_gate = None

        self.close_calls = 0

        self.delegate = engine_transport(
            self.unexpected_request
        )

        super().__init__(self.handle_request)

    async def unexpected_request(self, request):

        raise AssertionError(
            f"Unexpected request: {request.url.path}"
        )

    async def handle_request(self, request):

        path = request.url.path

        self.paths.append(path)

        if path == LOGIN:

            if self.login_status != 200:

                return httpx.Response(
                    self.login_status,
                    json={"detail": "Login failed"}
                )

        elif path == PROFILE:

            self.profile_started.set()

            if self.profile_gate is not None:

                await self.profile_gate.wait()

        elif path == LOGOUT:

            self.logout_started.set()

            if self.logout_gate is not None:

                await self.logout_gate.wait()

            if self.logout_status != 200:

                return httpx.Response(
                    self.logout_status,
                    json={"detail": "Logout failed"}
                )

        return await self.delegate(request)

    async def aclose(self):

        self.close_calls += 1

        await super().aclose()


def make_engine(tmp_path):

    transport = SessionTransport()

    config = ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "engine-auth.db",
        test_mode=True
    )

    engine = ClientEngine(
        config,
        transport=transport
    )

    return engine, transport


async def login(engine):

    return await engine.login(
        ENGINE_USERNAME,
        ENGINE_PASSWORD
    )


def test_engine_login_logout_relogin(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        await engine.start()

        try:

            assert engine.user is None

            assert not engine.is_authenticated

            user = await login(engine)

            assert isinstance(
                user,
                AuthenticatedUser
            )

            assert user.username == ENGINE_USERNAME

            assert engine.user == user

            assert engine.is_authenticated

            assert engine.state == ClientState.CONNECTING

            assert not engine.is_online

            assert engine.config.database_path.exists()

            first_key = engine._session_key

            assert isinstance(first_key, str)

            assert first_key

            assert not hasattr(user, "access_token")

            assert not hasattr(user, "refresh_token")

            storage = LocalStorage(engine.config)

            first_account = await storage.get_account_id(
                user.id
            )

            assert first_account is not None

            with pytest.raises(ClientEngineStateError):

                await login(engine)

            assert transport.paths == [
                LOGIN,
                PROFILE
            ]

            assert await engine.logout() is True

            assert engine.user is None

            assert not engine.is_authenticated

            assert engine._session_key is None

            assert engine.state == ClientState.DISCONNECTED

            assert engine.started

            assert await engine.logout() is False

            assert transport.paths.count(LOGOUT) == 1

            assert engine.config.database_path.exists()

            second_user = await login(engine)

            assert second_user == user

            assert engine._session_key != first_key

            assert engine.is_authenticated

            assert await storage.get_account_id(
                user.id
            ) == first_account

            assert transport.paths.count(LOGIN) == 2

        finally:

            await engine.stop()

        assert transport.paths.count(LOGOUT) == 2

        assert engine.state == ClientState.STOPPED

        assert transport.close_calls == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "stopped",
    [False, True]
)
def test_engine_authentication_requires_started_engine(
    tmp_path,
    stopped
):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        if stopped:

            await engine.start()

            await engine.stop()

        with pytest.raises(ClientEngineStateError):

            await login(engine)

        with pytest.raises(ClientEngineStateError):

            await engine.logout()

        assert transport.paths == []

        assert engine.user is None

        assert not engine.is_authenticated

        await engine.stop()

    asyncio.run(scenario())


def test_engine_concurrent_login(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        await engine.start()

        try:

            results = await asyncio.gather(
                login(engine),
                login(engine),
                return_exceptions=True
            )

            assert sum(
                isinstance(
                    item,
                    AuthenticatedUser
                )
                for item in results
            ) == 1

            assert sum(
                isinstance(
                    item,
                    ClientEngineStateError
                )
                for item in results
            ) == 1

            assert transport.paths == [
                LOGIN,
                PROFILE
            ]

            assert engine.is_authenticated

        finally:

            await engine.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("status_code", "expected_state"),
    [
        (401, ClientState.AUTH_REQUIRED),
        (503, ClientState.DISCONNECTED)
    ]
)
def test_engine_login_failure(
    tmp_path,
    status_code,
    expected_state
):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        await engine.start()

        try:

            transport.login_status = status_code

            with pytest.raises(RestHTTPError) as captured:

                await login(engine)

            assert captured.value.status_code == status_code

            assert engine.state == expected_state

            assert engine.started

            assert engine.user is None

            assert engine._session_key is None

            assert not engine.is_authenticated

            assert not engine.is_online

            assert transport.paths == [LOGIN]

            transport.login_status = 200

            await login(engine)

            assert engine.is_authenticated

            assert engine.state == ClientState.CONNECTING

        finally:

            await engine.stop()

    asyncio.run(scenario())


def test_engine_cancelled_login_revokes_session(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        transport.profile_gate = asyncio.Event()

        await engine.start()

        previous = engine.status

        task = asyncio.create_task(
            login(engine)
        )

        try:

            await wait(
                transport.profile_started.wait()
            )

            authenticating = await wait(
                engine.wait_for_status(
                    after_revision=previous.revision
                )
            )

            assert authenticating.state == (
                ClientState.AUTHENTICATING
            )

            assert engine.user is None

            assert not engine.is_authenticated

            task.cancel()

            with pytest.raises(asyncio.CancelledError):

                await wait(task)

            assert engine.state == ClientState.DISCONNECTED

            assert engine.user is None

            assert engine._session_key is None

            assert not engine.is_authenticated

            assert transport.paths == [
                LOGIN,
                PROFILE,
                LOGOUT
            ]

        finally:

            transport.profile_gate.set()

            if not task.done():

                task.cancel()

            await asyncio.gather(
                task,
                return_exceptions=True
            )

            await engine.stop()

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_engine_logout_failure_clears_session(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        await engine.start()

        try:

            await login(engine)

            transport.logout_status = 503

            with pytest.raises(RestHTTPError) as captured:

                await engine.logout()

            assert captured.value.status_code == 503

            assert engine.user is None

            assert engine._session_key is None

            assert not engine.is_authenticated

            assert engine.started

            assert engine.state == ClientState.DISCONNECTED

            assert await engine.logout() is False

            assert transport.paths.count(LOGOUT) == 1

            transport.logout_status = 200

            await login(engine)

            assert engine.is_authenticated

        finally:

            transport.logout_status = 200

            await engine.stop()

    asyncio.run(scenario())


def test_engine_cancelled_logout_finishes_revocation(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        transport.logout_gate = asyncio.Event()

        await engine.start()

        await login(engine)

        task = asyncio.create_task(
            engine.logout()
        )

        try:

            await wait(
                transport.logout_started.wait()
            )

            assert engine.user is None

            assert not engine.is_authenticated

            assert engine._session_key is None

            assert engine.state == ClientState.DISCONNECTED

            task.cancel()

            await asyncio.sleep(0)

            assert not task.done()

            task.cancel()

            await asyncio.sleep(0)

            assert not task.done()

            transport.logout_gate.set()

            with pytest.raises(asyncio.CancelledError):

                await wait(task)

            assert not engine.is_authenticated

            assert engine.user is None

            assert engine.started

            assert transport.paths.count(LOGOUT) == 1

            assert await engine.logout() is False

        finally:

            transport.logout_gate.set()

            await asyncio.gather(
                task,
                return_exceptions=True
            )

            await engine.stop()

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_engine_stop_revokes_authenticated_session(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        await engine.start()

        await login(engine)

        await engine.stop()

        assert transport.paths == [
            LOGIN,
            PROFILE,
            LOGOUT
        ]

        assert transport.close_calls == 1

        assert engine.state == ClientState.STOPPED

        assert engine.user is None

        assert engine._session_key is None

        assert not engine.started

        assert not engine.is_authenticated

        assert not engine.is_online

        assert not engine.status.cleanup_failed

        await engine.stop()

        assert transport.paths.count(LOGOUT) == 1

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_engine_stop_closes_rest_after_revocation_failure(
    tmp_path
):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        await engine.start()

        await login(engine)

        transport.logout_status = 503

        with pytest.raises(ClientEngineError) as captured:

            await engine.stop()

        assert str(captured.value) == (
            "Client resource cleanup failed"
        )

        assert transport.paths.count(LOGOUT) == 1

        assert transport.close_calls == 1

        assert engine.state == ClientState.STOPPED

        assert engine.status.cleanup_failed

        assert engine.user is None

        assert engine._session_key is None

        assert not engine.is_authenticated

        assert not engine.is_online

        with pytest.raises(ClientEngineError):

            await engine.stop()

        assert transport.close_calls == 1

    asyncio.run(scenario())
