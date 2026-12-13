import asyncio
import json

import httpx
import pytest

from Client.auth import (
    AuthClient,
    AuthStateError
)

from Client.config import ClientConfig

from Client.rest import (
    RestClient,
    RestHTTPError,
    RestProtocolError
)


ACCESS_TOKEN = "test-access-token"

REFRESH_TOKEN = "r" * 64

USER_ID = "550e8400-e29b-41d4-a716-446655440000"


@pytest.fixture
def config(tmp_path):

    return ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "client.db",
        test_mode=True
    )


def token_response():

    return httpx.Response(
        200,
        json={
            "access_token": ACCESS_TOKEN,
            "refresh_token": REFRESH_TOKEN,
            "token_type": "bearer",
            "expires_in": 900
        }
    )


def user_response(username="test-user"):

    return httpx.Response(
        200,
        json={
            "id": USER_ID,
            "username": username,
            "email": "test@example.com",
            "display_name": "Test User",
            "is_active": True,
            "created_at": "2026-12-09T12:00:00"
        }
    )


def logout_response():

    return httpx.Response(
        200,
        json={
            "status": "logged_out"
        }
    )


def create_rest(config, handler):

    return RestClient(
        config,
        transport=httpx.MockTransport(handler)
    )


def test_login_logout_lifecycle(config):

    calls = []

    def handler(request):

        path = request.url.path

        calls.append(path)

        assert request.url.port == 8001

        if path == "/api/v1/auth/login":

            assert request.method == "POST"

            assert "Authorization" not in request.headers

            assert json.loads(request.content) == {
                "username": "Test-User",
                "password": "test-password"
            }

            return token_response()

        assert request.headers["Authorization"] == \
            f"Bearer {ACCESS_TOKEN}"

        if path == "/api/v1/users/me":

            assert request.method == "GET"

            return user_response()

        if path == "/api/v1/auth/logout":

            assert request.method == "POST"

            assert json.loads(request.content) == {}

            return logout_response()

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            assert auth.session is None

            assert not auth.is_authenticated

            session = await auth.login(
                "Test-User",
                "test-password"
            )

            assert session is auth.session

            assert auth.is_authenticated

            assert session.user.id == USER_ID

            assert session.server_url == config.base_url

            assert session.tokens.access_token == \
                ACCESS_TOKEN

            assert session.tokens.refresh_token == \
                REFRESH_TOKEN

            assert await auth.logout() is True

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


@pytest.mark.parametrize(
    ("username", "password"),
    [
        ("", "password"),
        ("test-user", ""),
        ("u" * 51, "password"),
        ("test-user", "p" * 129)
    ]
)
def test_invalid_credentials(
    config,
    username,
    password
):

    def handler(request):

        pytest.fail(
            "Invalid credentials reached HTTP transport"
        )

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(ValueError):

                await auth.login(
                    username,
                    password
                )

            assert auth.session is None

    asyncio.run(run())


def test_login_rejected(config):

    calls = []

    def handler(request):

        calls.append(request.url.path)

        return httpx.Response(
            401,
            json={
                "detail": "Invalid credentials"
            }
        )

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await auth.login(
                    "test-user",
                    "wrong-password"
                )

            assert error.value.status_code == 401

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login"
        ]

    asyncio.run(run())


def test_identity_request_failure(config):

    calls = []

    def handler(request):

        path = request.url.path

        calls.append(path)

        if path.endswith("/auth/login"):

            return token_response()

        if path.endswith("/users/me"):

            return httpx.Response(403)

        if path.endswith("/auth/logout"):

            return logout_response()

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await auth.login(
                    "test-user",
                    "test-password"
                )

            assert error.value.status_code == 403

            assert auth.session is None

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_identity_mismatch(config):

    calls = []

    def handler(request):

        path = request.url.path

        calls.append(path)

        if path.endswith("/auth/login"):

            return token_response()

        if path.endswith("/users/me"):

            return user_response(
                username="another-user"
            )

        if path.endswith("/auth/logout"):

            return logout_response()

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(
                RestProtocolError,
                match="Authenticated identity mismatch"
            ):

                await auth.login(
                    "test-user",
                    "test-password"
                )

            assert auth.session is None

        assert calls[-1] == \
            "/api/v1/auth/logout"

    asyncio.run(run())


def test_logout_failure_clears_session(config):

    def handler(request):

        path = request.url.path

        if path.endswith("/auth/login"):

            return token_response()

        if path.endswith("/users/me"):

            return user_response()

        if path.endswith("/auth/logout"):

            return httpx.Response(503)

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            await auth.login(
                "test-user",
                "test-password"
            )

            with pytest.raises(RestHTTPError) as error:

                await auth.logout()

            assert error.value.status_code == 503

            assert auth.session is None

            assert not auth.is_authenticated

    asyncio.run(run())


def test_logout_without_session(config):

    def handler(request):

        pytest.fail(
            "Unexpected HTTP request"
        )

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            assert await auth.logout() is False

            assert auth.session is None

            assert not auth.is_authenticated

    asyncio.run(run())


def test_concurrent_login(config):

    calls = []

    async def handler(request):

        path = request.url.path

        calls.append(path)

        await asyncio.sleep(0)

        if path.endswith("/auth/login"):

            return token_response()

        if path.endswith("/users/me"):

            return user_response()

        if path.endswith("/auth/logout"):

            return logout_response()

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            results = await asyncio.gather(
                auth.login(
                    "test-user",
                    "test-password"
                ),
                auth.login(
                    "test-user",
                    "test-password"
                ),
                return_exceptions=True
            )

            failures = [
                result for result in results
                if isinstance(
                    result,
                    AuthStateError
                )
            ]

            assert len(failures) == 1

            assert auth.session is not None

            assert auth.is_authenticated

            assert calls.count(
                "/api/v1/auth/login"
            ) == 1

            assert calls.count(
                "/api/v1/users/me"
            ) == 1

            await auth.logout()

    asyncio.run(run())


def test_cleanup_failure_preserves_login_error(config):

    def handler(request):

        path = request.url.path

        if path.endswith("/auth/login"):

            return token_response()

        if path.endswith("/users/me"):

            return httpx.Response(403)

        if path.endswith("/auth/logout"):

            return httpx.Response(503)

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await auth.login(
                    "test-user",
                    "test-password"
                )

            assert error.value.status_code == 403

            assert auth.session is None

    asyncio.run(run())


def test_invalid_logout_response(config):

    def handler(request):

        path = request.url.path

        if path.endswith("/auth/login"):

            return token_response()

        if path.endswith("/users/me"):

            return user_response()

        if path.endswith("/auth/logout"):

            return httpx.Response(
                200,
                json={"status": "unexpected"}
            )

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            await auth.login(
                "test-user",
                "test-password"
            )

            with pytest.raises(
                RestProtocolError,
                match="Invalid logout response"
            ):

                await auth.logout()

            assert auth.session is None

            assert not auth.is_authenticated

    asyncio.run(run())


SECOND_USER_ID = "550e8400-e29b-41d4-a716-446655440001"


@pytest.fixture
def local_account_transport():

    calls = []

    current_username = None

    def handler(request):

        nonlocal current_username

        assert request.url.host == "127.0.0.1"
        assert request.url.port == 8001

        path = request.url.path

        calls.append(path)

        if path.endswith("/auth/login"):

            payload = json.loads(request.content)

            current_username = (
                payload["username"].lower()
            )

            return token_response()

        assert request.headers["Authorization"] == \
            f"Bearer {ACCESS_TOKEN}"

        if path.endswith("/users/me"):

            payload = user_response(
                username=current_username
            ).json()

            if current_username == "second-user":

                payload["id"] = SECOND_USER_ID

                payload["email"] = (
                    "second@example.com"
                )

            return httpx.Response(
                200,
                json=payload
            )

        if path.endswith("/auth/logout"):

            return logout_response()

        pytest.fail("Unexpected HTTP request")

    return handler, calls


def test_login_without_local_persistence(
    config,
    local_account_transport
):

    handler, calls = local_account_transport

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            session = await auth.login(
                "test-user",
                "test-password"
            )

            assert session.account_id is None

            assert not config.database_path.exists()

            await auth.logout()

            assert auth.session is None

        assert not config.database_path.exists()

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_local_account_creation(
    config,
    local_account_transport
):

    from Client.storage import LocalStorage

    handler, _ = local_account_transport

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            session = await auth.login(
                "test-user",
                "test-password"
            )

            assert type(session.account_id) is int

            assert session.account_id > 0

            assert config.database_path.is_file()

            storage = LocalStorage(config)

            await storage.initialize()

            assert await storage.get_account_id(
                USER_ID
            ) == session.account_id

            checkpoint = await storage.get_checkpoint(
                session.account_id
            )

            assert checkpoint.cursor is None

            await auth.logout()

            assert auth.session is None

            assert await storage.get_account_id(
                USER_ID
            ) == session.account_id

    asyncio.run(run())


def test_relogin_preserves_local_checkpoint(
    config,
    local_account_transport
):

    from Client.storage import LocalStorage

    handler, _ = local_account_transport

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            first_session = await auth.login(
                "test-user",
                "test-password"
            )

            account_id = first_session.account_id

            storage = LocalStorage(config)

            await storage.initialize()

            initial = await storage.get_checkpoint(
                account_id
            )

            saved = await storage.apply_full_snapshot(
                account_id,
                expected=initial,
                checkpoint_cursor="saved-opaque-cursor",
                snapshots=[]
            )

            assert saved.cursor == \
                "saved-opaque-cursor"

            await auth.logout()

            assert auth.session is None

            second_auth = AuthClient(
                rest,
                persist_local_account=True
            )

            second_session = await second_auth.login(
                "Test-User",
                "test-password"
            )

            assert second_session.account_id == \
                account_id

            reopened = LocalStorage(config)

            await reopened.initialize()

            current = await reopened.get_checkpoint(
                account_id
            )

            assert current == saved

            await second_auth.logout()

    asyncio.run(run())


def test_local_accounts_are_isolated(
    config,
    local_account_transport
):

    from Client.storage import LocalStorage

    handler, _ = local_account_transport

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            first = await auth.login(
                "test-user",
                "test-password"
            )

            await auth.logout()

            second = await auth.login(
                "second-user",
                "test-password"
            )

            assert first.user.id == USER_ID

            assert second.user.id == SECOND_USER_ID

            assert first.account_id != \
                second.account_id

            storage = LocalStorage(config)

            await storage.initialize()

            assert await storage.get_account_id(
                USER_ID
            ) == first.account_id

            assert await storage.get_account_id(
                SECOND_USER_ID
            ) == second.account_id

            await auth.logout()

    asyncio.run(run())


def test_local_account_binding_failure(
    config,
    local_account_transport,
    monkeypatch
):

    from Client.storage import LocalStorage, StorageError

    handler, calls = local_account_transport

    async def fail_binding(self, user_id):

        raise StorageError(
            "Simulated local account failure"
        )

    monkeypatch.setattr(
        LocalStorage,
        "get_or_create_account",
        fail_binding
    )

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            with pytest.raises(
                StorageError,
                match="Simulated local account failure"
            ):

                await auth.login(
                    "test-user",
                    "test-password"
                )

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_cancelled_local_account_binding(
    config,
    local_account_transport,
    monkeypatch
):

    from Client.storage import LocalStorage

    handler, calls = local_account_transport

    async def run():

        started = asyncio.Event()

        async def blocked_binding(self, user_id):

            started.set()

            await asyncio.Event().wait()

        monkeypatch.setattr(
            LocalStorage,
            "get_or_create_account",
            blocked_binding
        )

        async with create_rest(config, handler) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            task = asyncio.create_task(
                auth.login(
                    "test-user",
                    "test-password"
                )
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

                task.cancel()

                with pytest.raises(
                    asyncio.CancelledError
                ):

                    await task

            finally:

                if not task.done():

                    task.cancel()

                    await asyncio.gather(
                        task,
                        return_exceptions=True
                    )

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_invalid_local_persistence_option(
    config,
    local_account_transport
):

    handler, calls = local_account_transport

    async def run():

        async with create_rest(config, handler) as rest:

            with pytest.raises(
                ValueError,
                match="Invalid local account persistence option"
            ):

                AuthClient(
                    rest,
                    persist_local_account="true"
                )

        assert calls == []

        assert not config.database_path.exists()

    asyncio.run(run())


@pytest.mark.parametrize(
    "cleanup_status",
    [200, 503]
)
def test_malformed_login_response_cleanup(
    config,
    cleanup_status
):

    calls = []

    def handler(request):

        path = request.url.path

        calls.append(path)

        if path.endswith("/auth/login"):

            payload = token_response().json()

            payload["expires_in"] = True

            return httpx.Response(
                200,
                json=payload
            )

        if path.endswith("/auth/logout"):

            assert request.headers["Authorization"] == \
                f"Bearer {ACCESS_TOKEN}"

            if cleanup_status == 200:

                return logout_response()

            return httpx.Response(cleanup_status)

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(
                RestProtocolError,
                match="Invalid token expiration"
            ):

                await auth.login(
                    "test-user",
                    "test-password"
                )

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_invalid_login_access_token_no_cleanup(config):

    calls = []

    def handler(request):

        calls.append(request.url.path)

        assert request.url.path == \
            "/api/v1/auth/login"

        payload = token_response().json()

        payload["access_token"] = "invalid token"

        return httpx.Response(
            200,
            json=payload
        )

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(
                RestProtocolError,
                match="Invalid access token response"
            ):

                await auth.login(
                    "test-user",
                    "test-password"
                )

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login"
        ]

    asyncio.run(run())


def test_cancelled_identity_request(config):

    calls = []

    async def run():

        started = asyncio.Event()

        async def handler(request):

            path = request.url.path

            calls.append(path)

            if path.endswith("/auth/login"):

                return token_response()

            if path.endswith("/users/me"):

                started.set()

                await asyncio.Event().wait()

            if path.endswith("/auth/logout"):

                return logout_response()

            pytest.fail("Unexpected HTTP request")

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            task = asyncio.create_task(
                auth.login(
                    "test-user",
                    "test-password"
                )
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

                task.cancel()

                with pytest.raises(
                    asyncio.CancelledError
                ):

                    await asyncio.wait_for(
                        task,
                        timeout=5
                    )

            finally:

                if not task.done():

                    task.cancel()

                    await asyncio.gather(
                        task,
                        return_exceptions=True
                    )

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_cancelled_logout(config):

    calls = []

    async def run():

        started = asyncio.Event()

        async def handler(request):

            path = request.url.path

            calls.append(path)

            if path.endswith("/auth/login"):

                return token_response()

            if path.endswith("/users/me"):

                return user_response()

            if path.endswith("/auth/logout"):

                started.set()

                await asyncio.Event().wait()

            pytest.fail("Unexpected HTTP request")

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            await auth.login(
                "test-user",
                "test-password"
            )

            task = asyncio.create_task(
                auth.logout()
            )

            try:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

                assert auth.session is None

                assert not auth.is_authenticated

                task.cancel()

                with pytest.raises(
                    asyncio.CancelledError
                ):

                    await asyncio.wait_for(
                        task,
                        timeout=5
                    )

            finally:

                if not task.done():

                    task.cancel()

                    await asyncio.gather(
                        task,
                        return_exceptions=True
                    )

            assert auth.session is None

            assert not auth.is_authenticated

            assert await auth.logout() is False

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_token_expires_during_identity(
    config,
    monkeypatch
):

    from types import SimpleNamespace
    import Client.auth as auth_module

    clock = [100.0]

    monkeypatch.setattr(
        auth_module,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock[0]
        )
    )

    calls = []

    def handler(request):

        path = request.url.path

        calls.append(path)

        if path.endswith("/auth/login"):

            return token_response()

        if path.endswith("/users/me"):

            clock[0] = 1000.0

            return user_response()

        if path.endswith("/auth/logout"):

            return logout_response()

        pytest.fail("Unexpected HTTP request")

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            with pytest.raises(
                RestProtocolError,
                match="Access token expired during login"
            ):

                await auth.login(
                    "test-user",
                    "test-password"
                )

            assert auth.session is None

            assert not auth.is_authenticated

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_login_logout_serialized(config):

    calls = []

    async def run():

        identity_started = asyncio.Event()

        identity_release = asyncio.Event()

        logout_started = asyncio.Event()

        async def handler(request):

            path = request.url.path

            calls.append(path)

            if path.endswith("/auth/login"):

                return token_response()

            if path.endswith("/users/me"):

                identity_started.set()

                await identity_release.wait()

                return user_response()

            if path.endswith("/auth/logout"):

                return logout_response()

            pytest.fail("Unexpected HTTP request")

        async with create_rest(config, handler) as rest:

            auth = AuthClient(rest)

            async def request_logout():

                logout_started.set()

                return await auth.logout()

            login_task = asyncio.create_task(
                auth.login(
                    "test-user",
                    "test-password"
                )
            )

            logout_task = None

            try:

                await asyncio.wait_for(
                    identity_started.wait(),
                    timeout=5
                )

                logout_task = asyncio.create_task(
                    request_logout()
                )

                await asyncio.wait_for(
                    logout_started.wait(),
                    timeout=5
                )

                assert not logout_task.done()

                assert auth.session is None

                assert calls == [
                    "/api/v1/auth/login",
                    "/api/v1/users/me"
                ]

                identity_release.set()

                session = await asyncio.wait_for(
                    login_task,
                    timeout=5
                )

                assert session.user.id == USER_ID

                result = await asyncio.wait_for(
                    logout_task,
                    timeout=5
                )

                assert result is True

                assert auth.session is None

                assert not auth.is_authenticated

            finally:

                identity_release.set()

                tasks = [
                    task
                    for task in (
                        login_task,
                        logout_task
                    )
                    if task is not None
                ]

                for task in tasks:

                    if not task.done():

                        task.cancel()

                await asyncio.gather(
                    *tasks,
                    return_exceptions=True
                )

        assert calls == [
            "/api/v1/auth/login",
            "/api/v1/users/me",
            "/api/v1/auth/logout"
        ]

    asyncio.run(run())


def test_credentials_not_persisted_in_sqlite(
    config,
    local_account_transport
):

    handler, _ = local_account_transport

    password = "unique-test-password-60-2-5"

    async def run():

        async with create_rest(config, handler) as rest:

            auth = AuthClient(
                rest,
                persist_local_account=True
            )

            session = await auth.login(
                "test-user",
                password
            )

            assert session.account_id is not None

            assert config.database_path.is_file()

            await auth.logout()

            assert auth.session is None

    asyncio.run(run())

    secrets = (
        password.encode("utf-8"),
        ACCESS_TOKEN.encode("utf-8"),
        REFRESH_TOKEN.encode("utf-8")
    )

    files = sorted(
        config.database_path.parent.glob(
            config.database_path.name + "*"
        )
    )

    assert config.database_path in files

    for path in files:

        if not path.is_file():

            continue

        content = path.read_bytes()

        for secret in secrets:

            assert secret not in content, \
                "Unexpected credential in local database"


@pytest.mark.parametrize(
    "opened",
    [False, True],
    ids=["before-open", "after-open"]
)
def test_rest_configuration_read_only(
    config,
    opened
):

    replacement = ClientConfig(
        base_url="https://other.example.com",
        database_path=config.database_path
    )

    def handler(request):

        pytest.fail("Unexpected HTTP request")

    def verify(rest):

        assert rest.config is config

        with pytest.raises(AttributeError):

            rest.config = replacement

        assert rest.config is config

    async def run():

        rest = create_rest(config, handler)

        if opened:

            async with rest:

                verify(rest)

        else:

            verify(rest)

    asyncio.run(run())


def test_authentication_across_servers(tmp_path):

    from Client.storage import (
        LocalStorage,
        StorageError
    )

    database_path = tmp_path / "shared-client.db"

    config_a = ClientConfig(
        base_url="https://server-a.example.com",
        database_path=database_path
    )

    config_b = ClientConfig(
        base_url="https://server-b.example.com",
        database_path=database_path
    )

    def make_handler(host, token, refresh):

        def handler(request):

            assert request.url.host == host

            assert request.url.scheme == "https"

            path = request.url.path

            if path == "/api/v1/auth/login":

                payload = token_response().json()

                payload["access_token"] = token

                payload["refresh_token"] = refresh

                return httpx.Response(
                    200,
                    json=payload
                )

            assert request.headers["Authorization"] == \
                f"Bearer {token}"

            if path == "/api/v1/users/me":

                return user_response()

            if path == "/api/v1/auth/logout":

                return logout_response()

            pytest.fail("Unexpected HTTP request")

        return handler

    async def run():

        handler_a = make_handler(
            "server-a.example.com",
            "access-server-a",
            "a" * 64
        )

        handler_b = make_handler(
            "server-b.example.com",
            "access-server-b",
            "b" * 64
        )

        async with (
            create_rest(config_a, handler_a) as rest_a,
            create_rest(config_b, handler_b) as rest_b
        ):

            auth_a = AuthClient(
                rest_a,
                persist_local_account=True
            )

            auth_b = AuthClient(
                rest_b,
                persist_local_account=True
            )

            try:

                session_a = await auth_a.login(
                    "test-user",
                    "test-password"
                )

                session_b = await auth_b.login(
                    "test-user",
                    "test-password"
                )

                # The same UUID may exist on different
                # servers without sharing local state.

                assert session_a.user.id == USER_ID
                assert session_b.user.id == USER_ID

                assert session_a.server_url == config_a.base_url
                assert session_b.server_url == config_b.base_url

                assert type(session_a.account_id) is int
                assert type(session_b.account_id) is int

                assert session_a.account_id != \
                    session_b.account_id

                storage_a = LocalStorage(config_a)

                storage_b = LocalStorage(config_b)

                await storage_a.initialize()

                await storage_b.initialize()

                assert await storage_a.get_account_id(
                    USER_ID
                ) == session_a.account_id

                assert await storage_b.get_account_id(
                    USER_ID
                ) == session_b.account_id

                initial_a = await storage_a.get_checkpoint(
                    session_a.account_id
                )

                saved_a = await storage_a.apply_full_snapshot(
                    session_a.account_id,
                    expected=initial_a,
                    checkpoint_cursor="server-a-cursor",
                    snapshots=[]
                )

                checkpoint_b = await storage_b.get_checkpoint(
                    session_b.account_id
                )

                assert saved_a.cursor == "server-a-cursor"

                assert checkpoint_b.cursor is None

                # Reject account identifiers belonging
                # to a different server.

                with pytest.raises(
                    StorageError,
                    match="Unknown local account"
                ):

                    await storage_a.get_checkpoint(
                        session_b.account_id
                    )

                with pytest.raises(
                    StorageError,
                    match="Unknown local account"
                ):

                    await storage_b.get_checkpoint(
                        session_a.account_id
                    )

                assert await auth_a.logout() is True

                assert auth_a.session is None

                assert auth_b.is_authenticated

                assert await storage_a.get_checkpoint(
                    session_a.account_id
                ) == saved_a

                assert await storage_b.get_checkpoint(
                    session_b.account_id
                ) == checkpoint_b

            finally:

                if auth_a.session is not None:

                    await auth_a.logout()

                if auth_b.session is not None:

                    await auth_b.logout()

    asyncio.run(run())
