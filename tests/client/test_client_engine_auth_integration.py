"""Real-server authentication lifecycle tests.

Requires the isolated server started by scripts/run_tests.sh.
Credentials are generated exclusively for the test environment.
"""

import asyncio

from dataclasses import replace

import pytest

from Client.rest import RestClient, RestHTTPError
from Client.state import ClientState
from Client.storage import LocalStorage
from Client.sync_models import parse_checkpoint

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    assert_database_integrity
)

from tests.client.test_client_engine_integration import (
    assert_test_environment,
    running_engine,
    create_identity,
    login_identity,
    get_local_account,
    wait_engine_state
)


def session_tokens_for_test(engine):
    """Access private credentials only to verify server revocation."""

    assert engine._auth is not None

    session = engine._auth.session

    assert session is not None

    return session.tokens


async def assert_revoked(rest, tokens):

    with pytest.raises(RestHTTPError) as error:

        await rest.get(
            "/users/me",
            access_token=tokens.access_token
        )

    assert error.value.status_code == 401

    with pytest.raises(RestHTTPError) as error:

        await rest.post(
            "/auth/refresh",
            payload={
                "refresh_token": tokens.refresh_token
            }
        )

    assert error.value.status_code == 401


async def assert_logged_out(engine):

    assert engine.started

    assert engine.state == ClientState.DISCONNECTED

    assert not engine.is_authenticated

    assert not engine.is_connected

    assert not engine.is_online

    assert engine.user is None

    assert engine._session_key is None

    assert engine._expiry_task is None

    assert engine._coordinator is None

    assert engine._coordinator_task is None

    assert engine._supervisor is None

    assert engine._supervisor_task is None

    assert engine._supervisor_observer is None


def test_engine_real_login_recovery(config):

    async def scenario():

        identity = await create_identity(config)

        async with running_engine(config) as engine:

            with pytest.raises(RestHTTPError) as error:

                await engine.login(
                    identity["username"],
                    "incorrect-password"
                )

            assert error.value.status_code == 401

            assert engine.state == ClientState.AUTH_REQUIRED

            assert not engine.is_authenticated

            assert engine.user is None

            assert not config.database_path.exists()

            await login_identity(
                engine,
                identity
            )

            await engine.connect(
                synchronize=True
            )

            await wait_engine_state(
                engine,
                ClientState.ONLINE
            )

            assert engine.is_authenticated

            assert engine.is_connected

            assert engine.is_online

            storage, account_id = await get_local_account(
                engine,
                identity
            )

            checkpoint = await storage.get_checkpoint(
                account_id
            )

            assert checkpoint.cursor is not None

            assert checkpoint.revision >= 2

        assert_database_integrity(config)

    asyncio.run(scenario())


def test_engine_real_logout_revokes_tokens(config):

    config = replace(
        config,
        sync_interval=120.0
    )

    async def scenario():

        identity = await create_identity(config)

        async with running_engine(config) as engine:

            await login_identity(
                engine,
                identity
            )

            await engine.connect(
                synchronize=True
            )

            await wait_engine_state(
                engine,
                ClientState.ONLINE
            )

            tokens = session_tokens_for_test(engine)

            storage, account_id = await get_local_account(
                engine,
                identity
            )

            checkpoint = await storage.get_checkpoint(
                account_id
            )

            async with RestClient(config) as rest:

                profile = await rest.get(
                    "/users/me",
                    access_token=tokens.access_token
                )

                assert profile["id"] == identity["id"]

                assert await engine.logout() is True

                await assert_logged_out(engine)

                await assert_revoked(rest, tokens)

                assert await engine.logout() is False

            assert await storage.get_checkpoint(
                account_id
            ) == checkpoint

        assert_database_integrity(config)

    asyncio.run(scenario())


def test_engine_real_relogin_preserves_checkpoint(config):

    config = replace(
        config,
        sync_interval=120.0
    )

    async def scenario():

        identity = await create_identity(config)

        async with running_engine(config) as engine:

            await login_identity(
                engine,
                identity
            )

            first_tokens = session_tokens_for_test(engine)

            first_key = engine._session_key

            await engine.connect(
                synchronize=True
            )

            await wait_engine_state(
                engine,
                ClientState.ONLINE
            )

            storage, account_id = await get_local_account(
                engine,
                identity
            )

            checkpoint = await storage.get_checkpoint(
                account_id
            )

            assert checkpoint.cursor is not None

            assert await engine.logout() is True

            await assert_logged_out(engine)

            assert await storage.get_checkpoint(
                account_id
            ) == checkpoint

            await login_identity(
                engine,
                identity
            )

            second_tokens = session_tokens_for_test(engine)

            assert engine._session_key != first_key

            if (
                second_tokens.access_token
                == first_tokens.access_token
            ):

                pytest.fail(
                    "Access token was reused",
                    pytrace=False
                )

            if (
                second_tokens.refresh_token
                == first_tokens.refresh_token
            ):

                pytest.fail(
                    "Refresh token was reused",
                    pytrace=False
                )

            assert await storage.get_account_id(
                identity["id"]
            ) == account_id

            assert await storage.get_checkpoint(
                account_id
            ) == checkpoint

            await engine.connect(
                synchronize=True
            )

            await wait_engine_state(
                engine,
                ClientState.ONLINE
            )

            recovered = await storage.get_checkpoint(
                account_id
            )

            assert recovered.account_id == account_id

            # With an empty account and no periodic sync
            # during the test, only incremental recovery
            # should advance the checkpoint.

            assert recovered.revision == (
                checkpoint.revision + 1
            )

            assert parse_checkpoint({
                "cursor": recovered.cursor
            }) == recovered.cursor

            assert await storage.list_conversations(
                account_id
            ) == []

            async with RestClient(config) as rest:

                await assert_revoked(
                    rest,
                    first_tokens
                )

                profile = await rest.get(
                    "/users/me",
                    access_token=second_tokens.access_token
                )

                assert profile["id"] == identity["id"]

        assert_database_integrity(config)

    asyncio.run(scenario())


def test_engine_real_independent_sessions(config):

    second_config = replace(
        config,
        database_path=(
            config.database_path.parent
            / "client-second-session.db"
        )
    )

    async def scenario():

        identity = await create_identity(config)

        assert_test_environment(second_config)

        assert config.database_path.resolve() != (
            second_config.database_path.resolve()
        )

        assert not second_config.database_path.exists()

        async with running_engine(config) as first:

            async with running_engine(
                second_config
            ) as second:

                await login_identity(
                    first,
                    identity
                )

                await login_identity(
                    second,
                    identity
                )

                first_tokens = session_tokens_for_test(
                    first
                )

                second_tokens = session_tokens_for_test(
                    second
                )

                if (
                    first_tokens.access_token
                    == second_tokens.access_token
                ):

                    pytest.fail(
                        "Independent sessions share access token",
                        pytrace=False
                    )

                if (
                    first_tokens.refresh_token
                    == second_tokens.refresh_token
                ):

                    pytest.fail(
                        "Independent sessions share refresh token",
                        pytrace=False
                    )

                await asyncio.gather(
                    first.connect(synchronize=False),
                    second.connect(synchronize=False)
                )

                await asyncio.gather(
                    wait_engine_state(
                        first,
                        ClientState.SYNCHRONIZING
                    ),
                    wait_engine_state(
                        second,
                        ClientState.SYNCHRONIZING
                    )
                )

                assert first.is_connected

                assert second.is_connected

                assert await first.logout() is True

                await assert_logged_out(first)

                async with RestClient(config) as rest:

                    await assert_revoked(
                        rest,
                        first_tokens
                    )

                    profile = await rest.get(
                        "/users/me",
                        access_token=second_tokens.access_token
                    )

                    assert profile["id"] == identity["id"]

                assert second.is_authenticated

                assert second.is_connected

                assert second.user.id == identity["id"]

                assert await second.logout() is True

                await assert_logged_out(second)

                async with RestClient(config) as rest:

                    await assert_revoked(
                        rest,
                        second_tokens
                    )

        assert_database_integrity(config)

        assert_database_integrity(second_config)

    asyncio.run(scenario())


def test_engine_real_credentials_not_persisted(config):

    config = replace(
        config,
        sync_interval=120.0
    )

    async def scenario():

        identity = await create_identity(config)

        async with running_engine(config) as engine:

            await login_identity(
                engine,
                identity
            )

            await engine.connect(
                synchronize=True
            )

            await wait_engine_state(
                engine,
                ClientState.ONLINE
            )

            tokens = session_tokens_for_test(engine)

            credentials = (
                identity["password"].encode("utf-8"),
                tokens.access_token.encode("utf-8"),
                tokens.refresh_token.encode("utf-8")
            )

            storage, account_id = await get_local_account(
                engine,
                identity
            )

            checkpoint = await storage.get_checkpoint(
                account_id
            )

            assert checkpoint.cursor is not None

            assert await engine.logout() is True

            await assert_logged_out(engine)

        reopened = LocalStorage(config)

        assert await reopened.get_account_id(
            identity["id"]
        ) == account_id

        assert await reopened.get_checkpoint(
            account_id
        ) == checkpoint

        assert_database_integrity(config)

        # Include SQLite WAL and journal files if present.

        for path in config.database_path.parent.glob(
            config.database_path.name + "*"
        ):

            if not path.is_file():

                continue

            content = path.read_bytes()

            if any(
                credential in content
                for credential in credentials
            ):

                pytest.fail(
                    "Unexpected credential in local database",
                    pytrace=False
                )

    asyncio.run(scenario())
