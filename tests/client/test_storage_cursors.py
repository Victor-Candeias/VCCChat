import asyncio

from uuid import uuid4

import pytest

from Client.config import ClientConfig

from Client.storage import (
    LocalStorage,
    StorageError,
    CursorConflictError
)


def create_storage(
    tmp_path,
    server_url="https://server-a.example.com"
):

    return LocalStorage(
        ClientConfig(
            base_url=server_url,
            database_path=tmp_path / "client.db"
        )
    )


@pytest.fixture
def run_case(tmp_path):

    def execute(scenario):

        async def run():

            storage = create_storage(tmp_path)

            await storage.initialize()

            account = await storage.get_or_create_account(
                str(uuid4())
            )

            await scenario(storage, account)

        asyncio.run(run())

    return execute


async def advance_cursor(
    storage,
    account,
    expected,
    next_cursor
):
    """Test helper for the internal transactional CAS."""

    async with storage._account_connection(
        account,
        write=True
    ) as db:

        await storage._compare_and_set_cursor_on_connection(
            db,
            account,
            expected,
            next_cursor
        )


async def populate_cache(storage, account):

    cid = str(uuid4())
    mid = str(uuid4())
    uid = str(uuid4())

    timestamp = "2026-12-09T20:00:00Z"

    conversation = {
        "id": cid,
        "type": "group",
        "name": "Cursor test",
        "created_by": uid,
        "created_at": timestamp
    }

    item = {
        "message": {
            "id": mid,
            "conversation_id": cid,
            "sender_id": uid,
            "client_message_id": str(uuid4()),
            "content": "Test message",
            "message_type": "text",
            "created_at": timestamp,
            "deleted_at": None
        },
        "statuses": [
            {
                "id": str(uuid4()),
                "message_id": mid,
                "user_id": str(uuid4()),
                "delivered_at": timestamp,
                "read_at": None,
                "status": "delivered"
            }
        ]
    }

    await storage.upsert_conversation(
        account, conversation
    )

    await storage.upsert_message(
        account, item
    )

    return cid, mid


async def cache_counts(storage, account):

    result = []

    async with storage.connection() as db:

        for table in (
            "local_conversations",
            "local_messages",
            "local_message_status"
        ):

            async with db.execute(
                f"""
                SELECT COUNT(*)
                FROM {table}
                WHERE account_id = ?
                """,
                (account,)
            ) as cursor:

                row = await cursor.fetchone()

            result.append(row[0])

    return tuple(result)


def test_initial_cursor(run_case):

    async def scenario(storage, account):

        assert await storage.get_cursor(
            account
        ) is None

    run_case(scenario)


def test_exact_opaque_replacement(run_case):

    async def scenario(storage, account):

        first = "zZ_9-opaque-token"
        second = "aB_1-other-token"

        await advance_cursor(
            storage, account, None, first
        )

        assert await storage.get_cursor(
            account
        ) == first

        await advance_cursor(
            storage, account, first, second
        )

        assert await storage.get_cursor(
            account
        ) == second

    run_case(scenario)


def test_cursor_persists_after_reopen(
    tmp_path,
    run_case
):

    async def scenario(storage, account):

        token = "persisted-opaque-cursor"

        await advance_cursor(
            storage, account, None, token
        )

        reopened = create_storage(tmp_path)

        await reopened.initialize()

        assert await reopened.get_cursor(
            account
        ) == token

    run_case(scenario)


def test_stale_cursor_rejected(run_case):

    async def scenario(storage, account):

        await advance_cursor(
            storage, account, None, "cursor-a"
        )

        await advance_cursor(
            storage, account, "cursor-a", "cursor-b"
        )

        with pytest.raises(CursorConflictError):

            await advance_cursor(
                storage,
                account,
                "cursor-a",
                "cursor-c"
            )

        assert await storage.get_cursor(
            account
        ) == "cursor-b"

    run_case(scenario)


def test_concurrent_cursor_update(
    tmp_path,
    run_case
):

    async def scenario(storage, account):

        await advance_cursor(
            storage, account, None, "original"
        )

        results = await asyncio.gather(
            advance_cursor(
                create_storage(tmp_path),
                account,
                "original",
                "candidate-a"
            ),
            advance_cursor(
                create_storage(tmp_path),
                account,
                "original",
                "candidate-b"
            ),
            return_exceptions=True
        )

        assert sum(
            result is None
            for result in results
        ) == 1

        assert sum(
            isinstance(result, CursorConflictError)
            for result in results
        ) == 1

        expected = (
            "candidate-a"
            if results[0] is None
            else "candidate-b"
        )

        assert await storage.get_cursor(
            account
        ) == expected

    run_case(scenario)


def test_cursor_account_isolation(run_case):

    async def scenario(storage, account):

        other_account = (
            await storage.get_or_create_account(
                str(uuid4())
            )
        )

        await advance_cursor(
            storage, account, None, "cursor-a"
        )

        await advance_cursor(
            storage, other_account, None, "cursor-b"
        )

        assert await storage.get_cursor(
            account
        ) == "cursor-a"

        assert await storage.get_cursor(
            other_account
        ) == "cursor-b"

    run_case(scenario)


def test_cross_server_cursor_rejected(
    tmp_path,
    run_case
):

    async def scenario(storage, account):

        other = create_storage(
            tmp_path,
            "https://server-b.example.com"
        )

        await advance_cursor(
            storage, account, None, "original"
        )

        with pytest.raises(StorageError):

            await other.get_cursor(account)

        with pytest.raises(StorageError):

            await other.invalidate_cursor(
                account,
                expected_cursor="original"
            )

        with pytest.raises(StorageError):

            await advance_cursor(
                other,
                account,
                "original",
                "unexpected"
            )

        assert await storage.get_cursor(
            account
        ) == "original"

    run_case(scenario)


def test_invalidation_purges_only_account(run_case):

    async def scenario(storage, account):

        other = await storage.get_or_create_account(
            str(uuid4())
        )

        await populate_cache(storage, account)
        await populate_cache(storage, other)

        await advance_cursor(
            storage, account, None, "cursor-a"
        )

        await advance_cursor(
            storage, other, None, "cursor-b"
        )

        assert await cache_counts(
            storage, account
        ) == (1, 1, 1)

        await storage.invalidate_cursor(
            account,
            expected_cursor="cursor-a"
        )

        assert await storage.get_cursor(
            account
        ) is None

        assert await cache_counts(
            storage, account
        ) == (0, 0, 0)

        assert await storage.get_cursor(
            other
        ) == "cursor-b"

        assert await cache_counts(
            storage, other
        ) == (1, 1, 1)

        # Repeated invalidation is safe when already empty.
        await storage.invalidate_cursor(
            account,
            expected_cursor=None
        )

        assert await storage.get_cursor(
            account
        ) is None

    run_case(scenario)


def test_stale_invalidation_preserves_cache(run_case):

    async def scenario(storage, account):

        await populate_cache(storage, account)

        await advance_cursor(
            storage, account, None, "current"
        )

        with pytest.raises(CursorConflictError):

            await storage.invalidate_cursor(
                account,
                expected_cursor="outdated"
            )

        assert await storage.get_cursor(
            account
        ) == "current"

        assert await cache_counts(
            storage, account
        ) == (1, 1, 1)

    run_case(scenario)


def test_missing_sync_state_rejected(run_case):

    async def scenario(storage, account):

        async with storage.connection() as db:

            await db.execute(
                """
                DELETE FROM local_sync_state
                WHERE account_id = ?
                """,
                (account,)
            )

        with pytest.raises(
            StorageError,
            match="Missing local synchronization state"
        ):

            await storage.get_cursor(account)

        with pytest.raises(StorageError):

            await advance_cursor(
                storage, account, None, "new"
            )

        with pytest.raises(StorageError):

            await storage.invalidate_cursor(
                account,
                expected_cursor=None
            )

    run_case(scenario)


def test_unknown_account_rejected(run_case):

    async def scenario(storage, account):

        with pytest.raises(StorageError):

            await storage.get_cursor(
                account + 99999
            )

    run_case(scenario)


@pytest.mark.parametrize(
    "invalid_cursor",
    ["", " ", 42, True, b"bytes"]
)
def test_invalid_cursor_rejected(
    run_case,
    invalid_cursor
):

    async def scenario(storage, account):

        await advance_cursor(
            storage, account, None, "valid-cursor"
        )

        with pytest.raises(ValueError):

            await advance_cursor(
                storage,
                account,
                "valid-cursor",
                invalid_cursor
            )

        with pytest.raises(ValueError):

            await advance_cursor(
                storage,
                account,
                invalid_cursor,
                "other-cursor"
            )

        with pytest.raises(ValueError):

            await storage.invalidate_cursor(
                account,
                expected_cursor=invalid_cursor
            )

        assert await storage.get_cursor(
            account
        ) == "valid-cursor"

    run_case(scenario)
