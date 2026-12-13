"""Real-server integration tests for ClientEngine.

These tests require scripts/run_tests.sh and its isolated
loopback server, temporary database and JWT secret.

No simulated HTTP or WebSocket transport is used.
"""

import asyncio
import os

from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from Client.engine import ClientEngine
from Client.rest import RestClient, RestHTTPError
from Client.state import ClientState
from Client.storage import LocalStorage
from Client.sync_models import parse_checkpoint

from tests.client.test_auth_integration import (
    config,
    register_user,
    TEST_URL
)

from tests.client.test_sync_integration import (
    assert_database_integrity
)


TERMINAL_STATES = {
    ClientState.DISCONNECTED,
    ClientState.AUTH_REQUIRED,
    ClientState.RESYNC_REQUIRED,
    ClientState.STOPPED
}


def assert_test_environment(config):

    assert config.test_mode is True

    assert config.base_url == TEST_URL

    assert TEST_URL == "http://127.0.0.1:8001"

    assert config.websocket_url == (
        "ws://127.0.0.1:8001/api/v1/ws"
    )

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

    assert config.database_path.resolve() != server_db


async def wait_engine_state(
    engine,
    expected,
    *,
    timeout=60.0
):

    async with asyncio.timeout(timeout):

        status = engine.status

        while True:

            if status.state == expected:

                return status

            if status.state in TERMINAL_STATES:

                pytest.fail(
                    "Engine reached unexpected state: "
                    f"{status.state.name}; "
                    f"expected: {expected.name}"
                )

            status = await engine.wait_for_status(
                after_revision=status.revision
            )


@asynccontextmanager
async def running_engine(config):

    assert_test_environment(config)

    engine = ClientEngine(config)

    try:

        await engine.start()

        assert engine.started

        assert engine.state == ClientState.DISCONNECTED

        assert not engine.is_authenticated

        assert not engine.is_connected

        assert not engine.is_online

        yield engine

    finally:

        await engine.stop()

    assert engine.state == ClientState.STOPPED

    assert not engine.started

    assert not engine.is_authenticated

    assert not engine.is_connected

    assert not engine.is_online

    assert not engine.status.cleanup_failed

    assert engine.user is None


async def create_identity(config):

    assert_test_environment(config)

    async with RestClient(config) as rest:

        identity = await register_user(rest)

    return identity


async def login_identity(engine, identity):

    user = await engine.login(
        identity["username"],
        identity["password"]
    )

    assert user.id == identity["id"]

    assert user.username == identity["username"]

    assert user.email == identity["email"]

    assert user.is_active is True

    assert engine.is_authenticated

    assert engine.user == user

    assert not engine.is_connected

    assert not engine.is_online

    return user


async def get_local_account(engine, identity):

    storage = LocalStorage(engine.config)

    assert engine.config.database_path.is_file()

    account_id = await storage.get_account_id(
        identity["id"]
    )

    assert type(account_id) is int

    assert account_id > 0

    return storage, account_id


def test_engine_real_invalid_credentials(config):

    async def scenario():

        identity = await create_identity(config)

        async with running_engine(config) as engine:

            with pytest.raises(RestHTTPError) as error:

                await engine.login(
                    identity["username"],
                    "incorrect-password"
                )

            assert error.value.status_code == 401

            assert engine.state == (
                ClientState.AUTH_REQUIRED
            )

            assert not engine.is_authenticated

            assert not engine.is_connected

            assert not engine.is_online

            assert engine.user is None

            assert not config.database_path.exists()

    asyncio.run(scenario())


def test_engine_real_authenticated_websocket(config):

    async def scenario():

        identity = await create_identity(config)

        async with running_engine(config) as engine:

            await login_identity(
                engine,
                identity
            )

            storage, account_id = await get_local_account(
                engine,
                identity
            )

            before = await storage.get_checkpoint(
                account_id
            )

            assert before.cursor is None

            assert before.revision == 0

            await engine.connect(
                synchronize=False
            )

            status = await wait_engine_state(
                engine,
                ClientState.SYNCHRONIZING
            )

            assert status.started

            assert not status.stopping

            assert engine.is_authenticated

            assert engine.is_connected

            assert not engine.is_online

            assert engine.user.id == identity["id"]

            # Transport-only mode must not initialize
            # or advance the local synchronization cursor.

            assert await storage.get_checkpoint(
                account_id
            ) == before

            assert await storage.list_conversations(
                account_id
            ) == []

        assert_database_integrity(config)

    asyncio.run(scenario())


def test_engine_real_initial_sync_empty_account(config):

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

            storage, account_id = await get_local_account(
                engine,
                identity
            )

            previous = await storage.get_checkpoint(
                account_id
            )

            assert previous.cursor is None

            assert previous.revision == 0

            await engine.connect(
                synchronize=True
            )

            status = await wait_engine_state(
                engine,
                ClientState.ONLINE
            )

            assert status.state == ClientState.ONLINE

            assert status.started

            assert not status.stopping

            assert not status.cleanup_failed

            assert engine.is_authenticated

            assert engine.is_connected

            assert engine.is_online

            checkpoint = await storage.get_checkpoint(
                account_id
            )

            assert checkpoint.account_id == account_id

            assert checkpoint.cursor is not None

            # Initial snapshot and incremental recovery
            # must both have been committed.

            assert checkpoint.revision >= (
                previous.revision + 2
            )

            assert parse_checkpoint({
                "cursor": checkpoint.cursor
            }) == checkpoint.cursor

            assert await storage.list_conversations(
                account_id
            ) == []

        reopened = LocalStorage(config)

        assert await reopened.get_account_id(
            identity["id"]
        ) == account_id

        assert await reopened.get_checkpoint(
            account_id
        ) == checkpoint

        assert_database_integrity(config)

    asyncio.run(scenario())
