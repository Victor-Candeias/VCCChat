import asyncio
import os
import sqlite3

from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from Client.auth import AuthClient
from Client.config import ClientConfig
from Client.rest import RestClient, RestHTTPError
from Client.storage import LocalStorage


TEST_URL = "http://127.0.0.1:8001"


@pytest.fixture
def config(tmp_path):

    # Fail closed: integration tests must never use
    # the production server or database.

    assert os.environ.get(
        "VCCCHAT_TEST_URL"
    ) == TEST_URL

    assert os.environ.get(
        "VCCCHAT_TEST_PORT"
    ) == "8001"

    database_path = os.environ.get(
        "VCCCHAT_DATABASE_PATH"
    )

    assert database_path

    server_db = Path(database_path).resolve()

    assert server_db.name == "vccchat_test.db"

    assert server_db.parent.parent == Path("/tmp")

    assert server_db.parent.name.startswith(
        "vccchat-tests."
    )

    assert server_db.is_file()

    assert os.environ.get(
        "VCCCHAT_MIGRATION_DATABASE_URL"
    ) == f"sqlite:///{server_db}"

    client_db = (
        tmp_path / "client_auth_integration.db"
    ).resolve()

    assert client_db != server_db

    assert not client_db.exists()

    return ClientConfig(
        base_url=TEST_URL,
        database_path=client_db,
        http_timeout=30.0,
        connect_timeout=10.0,
        test_mode=True
    )


async def register_user(rest):

    username = f"auth_{uuid4().hex[:16]}"

    password = f"Test!{uuid4().hex}"

    email = f"{username}@example.com"

    display_name = "Auth Integration Test"

    response = await rest.post(
        "/auth/register",
        payload={
            "username": username,
            "password": password,
            "email": email,
            "display_name": display_name
        }
    )

    user_id = str(UUID(response["id"]))

    assert response["username"] == username

    assert response["email"] == email

    assert response["is_active"] is True

    return {
        "id": user_id,
        "username": username,
        "password": password,
        "email": email,
        "display_name": display_name
    }


@asynccontextmanager
async def authenticated(
    rest,
    *,
    persist=False
):

    identity = await register_user(rest)

    auth = AuthClient(
        rest,
        persist_local_account=persist
    )

    session = await auth.login(
        identity["username"],
        identity["password"]
    )

    try:

        yield auth, session, identity

    finally:

        if auth.session is not None:

            await auth.logout()


def test_real_registration_and_login(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(rest) as data:

                auth, session, identity = data

                assert auth.is_authenticated

                assert auth.session is session

                assert session.user.id == identity["id"]

                assert session.tokens.access_token

                assert session.tokens.refresh_token

                assert session.tokens.token_type == "bearer"

                assert session.tokens.expires_in > 0

                assert not session.tokens.is_expired()

                assert session.server_url == TEST_URL

                assert session.account_id is None

                assert not config.database_path.exists()

            assert auth.session is None

            assert not auth.is_authenticated

    asyncio.run(run())


def test_real_wrong_password(config):

    async def run():

        async with RestClient(config) as rest:

            identity = await register_user(rest)

            auth = AuthClient(rest)

            with pytest.raises(RestHTTPError) as error:

                await auth.login(
                    identity["username"],
                    "incorrect-password"
                )

            assert error.value.status_code == 401

            assert auth.session is None

            assert not auth.is_authenticated

            assert not config.database_path.exists()

    asyncio.run(run())


def test_real_authenticated_identity(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(rest) as data:

                auth, session, identity = data

                response = await rest.get(
                    "/users/me",
                    access_token=session.tokens.access_token
                )

                assert response["id"] == session.user.id

                assert session.user.id == identity["id"]

                assert session.user.username == identity["username"]

                assert session.user.email == identity["email"]

                assert session.user.display_name == \
                    identity["display_name"]

                assert session.user.is_active is True

                assert response["is_active"] is True

                assert session.user.created_at is not None

    asyncio.run(run())


def test_real_local_account_creation(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(
                rest,
                persist=True
            ) as data:

                auth, session, identity = data

                assert type(session.account_id) is int

                assert session.account_id > 0

                assert config.database_path.is_file()

                storage = LocalStorage(config)

                await storage.initialize()

                account_id = await storage.get_account_id(
                    identity["id"]
                )

                assert account_id == session.account_id

                checkpoint = await storage.get_checkpoint(
                    account_id
                )

                assert checkpoint.cursor is None

            assert auth.session is None

            assert await storage.get_account_id(
                identity["id"]
            ) == account_id

    asyncio.run(run())


def test_real_relogin_preserves_checkpoint(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(
                rest,
                persist=True
            ) as data:

                auth, session, identity = data

                account_id = session.account_id

                storage = LocalStorage(config)

                await storage.initialize()

                initial = await storage.get_checkpoint(
                    account_id
                )

                saved = await storage.apply_full_snapshot(
                    account_id,
                    expected=initial,
                    checkpoint_cursor="integration-test-cursor",
                    snapshots=[]
                )

            second_auth = AuthClient(
                rest,
                persist_local_account=True
            )

            try:

                second = await second_auth.login(
                    identity["username"].upper(),
                    identity["password"]
                )

                assert second.user.id == identity["id"]

                assert second.account_id == account_id

                reopened = LocalStorage(config)

                await reopened.initialize()

                current = await reopened.get_checkpoint(
                    account_id
                )

                assert current == saved

            finally:

                if second_auth.session is not None:

                    await second_auth.logout()

    asyncio.run(run())


def test_real_logout_revokes_access_token(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(rest) as data:

                auth, session, identity = data

                access_token = session.tokens.access_token

                response = await rest.get(
                    "/users/me",
                    access_token=access_token
                )

                assert response["id"] == identity["id"]

                assert await auth.logout() is True

                assert auth.session is None

                assert not auth.is_authenticated

                with pytest.raises(RestHTTPError) as error:

                    await rest.get(
                        "/users/me",
                        access_token=access_token
                    )

                assert error.value.status_code == 401

                assert await auth.logout() is False

    asyncio.run(run())


def test_real_logout_revokes_refresh_token(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(rest) as data:

                auth, session, identity = data

                refresh_token = session.tokens.refresh_token

                assert await auth.logout() is True

                with pytest.raises(RestHTTPError) as error:

                    await rest.post(
                        "/auth/refresh",
                        payload={
                            "refresh_token": refresh_token
                        }
                    )

                assert error.value.status_code == 401

                assert auth.session is None

                assert not auth.is_authenticated

    asyncio.run(run())


def test_real_local_account_isolation(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(
                rest,
                persist=True
            ) as first_data:

                first_auth, first, first_identity = first_data

                async with authenticated(
                    rest,
                    persist=True
                ) as second_data:

                    second_auth, second, second_identity = second_data

                    assert first.user.id != second.user.id

                    assert first.account_id != second.account_id

                    storage = LocalStorage(config)

                    await storage.initialize()

                    assert await storage.get_account_id(
                        first_identity["id"]
                    ) == first.account_id

                    assert await storage.get_account_id(
                        second_identity["id"]
                    ) == second.account_id

                    initial = await storage.get_checkpoint(
                        first.account_id
                    )

                    await storage.apply_full_snapshot(
                        first.account_id,
                        expected=initial,
                        checkpoint_cursor="first-account-cursor",
                        snapshots=[]
                    )

                    second_checkpoint = await storage.get_checkpoint(
                        second.account_id
                    )

                    assert second_checkpoint.cursor is None

                    assert first_auth.is_authenticated

                    assert second_auth.is_authenticated

    asyncio.run(run())


def test_real_independent_server_sessions(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(rest) as data:

                first_auth, first, identity = data

                second_auth = AuthClient(rest)

                try:

                    second = await second_auth.login(
                        identity["username"],
                        identity["password"]
                    )

                    assert first.user.id == second.user.id

                    assert first.tokens.access_token != \
                        second.tokens.access_token

                    assert first.tokens.refresh_token != \
                        second.tokens.refresh_token

                    assert await first_auth.logout() is True

                    with pytest.raises(RestHTTPError) as error:

                        await rest.get(
                            "/users/me",
                            access_token=first.tokens.access_token
                        )

                    assert error.value.status_code == 401

                    response = await rest.get(
                        "/users/me",
                        access_token=second.tokens.access_token
                    )

                    assert response["id"] == identity["id"]

                    assert second_auth.is_authenticated

                finally:

                    if second_auth.session is not None:

                        await second_auth.logout()

    asyncio.run(run())


def test_real_credentials_not_persisted(config):

    async def run():

        async with RestClient(config) as rest:

            async with authenticated(
                rest,
                persist=True
            ) as data:

                auth, session, identity = data

                secrets = (
                    identity["password"].encode("utf-8"),
                    session.tokens.access_token.encode("utf-8"),
                    session.tokens.refresh_token.encode("utf-8")
                )

                assert config.database_path.is_file()

                assert await auth.logout() is True

                assert auth.session is None

                for path in config.database_path.parent.glob(
                    config.database_path.name + "*"
                ):

                    if not path.is_file():

                        continue

                    content = path.read_bytes()

                    if any(
                        secret in content
                        for secret in secrets
                    ):

                        pytest.fail(
                            "Unexpected credential in local cache",
                            pytrace=False
                        )

        with sqlite3.connect(
            f"{config.database_path.as_uri()}?mode=ro",
            uri=True
        ) as connection:

            result = connection.execute(
                "PRAGMA integrity_check"
            ).fetchall()

            assert result == [("ok",)]

    asyncio.run(run())
