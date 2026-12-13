import asyncio
import sqlite3
import stat

import pytest

from Client.config import ClientConfig

from Client.storage import (
    LocalStorage,
    StorageError,
    APPLICATION_ID,
    SCHEMA_VERSION,
    EXPECTED_OBJECTS
)


def create_storage(tmp_path):

    return LocalStorage(
        ClientConfig(
            base_url="http://127.0.0.1:8001",
            database_path=tmp_path / "client.db",
            test_mode=True
        )
    )


async def scalar(db, statement):

    async with db.execute(statement) as cursor:

        row = await cursor.fetchone()

    return row[0]


async def insert_account(db, server_url, user_id):

    async with db.execute(
        """
        INSERT INTO local_accounts (
            server_url,
            user_id
        )
        VALUES (?, ?)
        """,
        (server_url, user_id)
    ) as cursor:

        return cursor.lastrowid


def test_storage_schema(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        async with storage.connection() as db:

            assert await scalar(
                db,
                "PRAGMA application_id"
            ) == APPLICATION_ID

            assert await scalar(
                db,
                "PRAGMA user_version"
            ) == SCHEMA_VERSION

            async with db.execute(
                """
                SELECT type, name
                FROM sqlite_schema
                WHERE name NOT GLOB 'sqlite_*'
                """
            ) as cursor:

                objects = set(
                    await cursor.fetchall()
                )

            assert objects == EXPECTED_OBJECTS

            assert await scalar(
                db,
                "PRAGMA integrity_check"
            ) == "ok"

    asyncio.run(run())


def test_initialization_is_idempotent(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        async with storage.connection() as db:

            await insert_account(
                db,
                "https://chat.example.com",
                "user-1"
            )

        reopened = create_storage(tmp_path)

        await reopened.initialize()

        async with reopened.connection() as db:

            assert await scalar(
                db,
                "SELECT COUNT(*) FROM local_accounts"
            ) == 1

    asyncio.run(run())


def test_unrelated_database_rejected(tmp_path):

    storage = create_storage(tmp_path)

    db = sqlite3.connect(storage.path)

    try:

        db.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY)"
        )

        db.execute(
            "INSERT INTO users VALUES ('original-user')"
        )

        db.commit()

    finally:

        db.close()

    original = storage.path.read_bytes()

    with pytest.raises(StorageError):

        asyncio.run(storage.initialize())

    assert storage.path.read_bytes() == original


def test_unsupported_schema_version(tmp_path):

    storage = create_storage(tmp_path)

    asyncio.run(storage.initialize())

    db = sqlite3.connect(storage.path)

    try:

        db.execute("PRAGMA user_version = 999")

        db.commit()

    finally:

        db.close()

    with pytest.raises(
        StorageError,
        match="Unsupported client schema version"
    ):

        asyncio.run(storage.initialize())


def test_connection_requires_initialized_db(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        with pytest.raises(StorageError):

            async with storage.connection():

                pytest.fail(
                    "Uninitialized database accepted"
                )

        assert not storage.path.exists()

    asyncio.run(run())


def test_foreign_keys_enabled(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        async with storage.connection() as db:

            assert await scalar(
                db,
                "PRAGMA foreign_keys"
            ) == 1

            with pytest.raises(sqlite3.IntegrityError):

                await db.execute(
                    """
                    INSERT INTO local_sync_state (
                        account_id,
                        cursor
                    )
                    VALUES (?, ?)
                    """,
                    (9999, "invalid-cursor")
                )

    asyncio.run(run())


def test_account_isolation_and_cascade(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        async with storage.connection() as db:

            account_a = await insert_account(
                db,
                "https://chat.example.com",
                "user-1"
            )

            account_b = await insert_account(
                db,
                "https://chat.example.com",
                "user-2"
            )

            assert account_a != account_b

            for account in (account_a, account_b):

                await db.execute(
                    """
                    INSERT INTO local_conversations
                    VALUES (?, ?, ?)
                    """,
                    (account, "conversation-1", "{}")
                )

                await db.execute(
                    """
                    INSERT INTO local_messages
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        account,
                        "message-1",
                        "conversation-1",
                        "{}"
                    )
                )

                await db.execute(
                    """
                    INSERT INTO local_message_status
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        account,
                        "message-1",
                        "recipient-1",
                        "{}"
                    )
                )

                await db.execute(
                    """
                    INSERT INTO local_sync_state
                    VALUES (?, ?)
                    """,
                    (account, "cursor")
                )

            await db.execute(
                """
                DELETE FROM local_accounts
                WHERE account_id = ?
                """,
                (account_a,)
            )

            for table in (
                "local_accounts",
                "local_sync_state",
                "local_conversations",
                "local_messages",
                "local_message_status"
            ):

                assert await scalar(
                    db,
                    f"SELECT COUNT(*) FROM {table}"
                ) == 1

                async with db.execute(
                    f"SELECT account_id FROM {table}"
                ) as cursor:

                    assert await cursor.fetchone() == (
                        account_b,
                    )

    asyncio.run(run())


def test_uncommitted_transaction_rolled_back(tmp_path):

    async def run():

        storage = create_storage(tmp_path)

        await storage.initialize()

        with pytest.raises(RuntimeError):

            async with storage.connection() as db:

                await db.execute("BEGIN IMMEDIATE")

                await insert_account(
                    db,
                    "https://chat.example.com",
                    "user-1"
                )

                raise RuntimeError(
                    "Simulated transaction failure"
                )

        async with storage.connection() as db:

            assert await scalar(
                db,
                "SELECT COUNT(*) FROM local_accounts"
            ) == 0

    asyncio.run(run())


def test_database_file_permissions(tmp_path):

    storage = create_storage(tmp_path)

    asyncio.run(storage.initialize())

    permissions = stat.S_IMODE(
        storage.path.stat().st_mode
    )

    assert permissions == 0o600
