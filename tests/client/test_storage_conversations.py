import asyncio

from uuid import uuid4

import pytest

from Client.config import ClientConfig
from Client.storage import LocalStorage, StorageError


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


def conversation(name="Conversation"):

    return {
        "id": str(uuid4()),
        "type": "group",
        "name": name,
        "created_by": str(uuid4()),
        "created_at": "2026-12-09T12:00:00Z"
    }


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


async def insert_message(storage, account, conversation_id):

    message_id = str(uuid4())

    async with storage.connection() as db:

        await db.execute(
            """
            INSERT INTO local_messages
            VALUES (?, ?, ?, ?)
            """,
            (
                account,
                message_id,
                conversation_id,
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
                message_id,
                str(uuid4()),
                "{}"
            )
        )

    return message_id


async def dependent_counts(storage, account):

    results = []

    async with storage.connection() as db:

        for table in (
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

            results.append(row[0])

    return tuple(results)


def test_insert_and_read(run_case):

    async def scenario(storage, account):

        item = conversation("Conversas locais")

        await storage.upsert_conversation(
            account, item
        )

        assert await storage.get_conversation(
            account, item["id"]
        ) == item

        assert await storage.list_conversations(
            account
        ) == [item]

    run_case(scenario)


def test_update_preserves_messages(run_case):

    async def scenario(storage, account):

        item = conversation("Original")

        await storage.upsert_conversation(
            account, item
        )

        await insert_message(
            storage, account, item["id"]
        )

        updated = dict(item, name="Updated")

        await storage.upsert_conversation(
            account, updated
        )

        await storage.upsert_conversation(
            account, updated
        )

        assert await storage.get_conversation(
            account, item["id"]
        ) == updated

        assert await dependent_counts(
            storage, account
        ) == (1, 1)

        assert len(
            await storage.list_conversations(account)
        ) == 1

    run_case(scenario)


def test_list_ordering(run_case):

    async def scenario(storage, account):

        items = [conversation() for _ in range(5)]

        for item in reversed(items):

            await storage.upsert_conversation(
                account, item
            )

        assert await storage.list_conversations(
            account
        ) == sorted(
            items,
            key=lambda item: item["id"]
        )

    run_case(scenario)


def test_unknown_conversation(run_case):

    async def scenario(storage, account):

        unknown = str(uuid4())

        assert await storage.get_conversation(
            account, unknown
        ) is None

        assert await storage.delete_conversation(
            account, unknown
        ) is False

    run_case(scenario)


def test_account_isolation(run_case):

    async def scenario(storage, account):

        other_account = (
            await storage.get_or_create_account(
                str(uuid4())
            )
        )

        item = conversation("Account A")

        other_item = dict(item, name="Account B")

        await storage.upsert_conversation(
            account, item
        )

        await storage.upsert_conversation(
            other_account, other_item
        )

        assert await storage.get_conversation(
            account, item["id"]
        ) == item

        assert await storage.get_conversation(
            other_account, item["id"]
        ) == other_item

        await storage.delete_conversation(
            account, item["id"]
        )

        assert await storage.get_conversation(
            other_account, item["id"]
        ) == other_item

    run_case(scenario)


def test_cross_server_account_rejected(
    tmp_path,
    run_case
):

    async def scenario(storage, account):

        other_server = create_storage(
            tmp_path,
            "https://server-b.example.com"
        )

        item = conversation()

        await storage.upsert_conversation(
            account, item
        )

        operations = (
            lambda: other_server.upsert_conversation(
                account, item
            ),
            lambda: other_server.get_conversation(
                account, item["id"]
            ),
            lambda: other_server.list_conversations(
                account
            ),
            lambda: other_server.delete_conversation(
                account, item["id"]
            ),
            lambda: other_server.reconcile_conversations(
                account, []
            )
        )

        for operation in operations:

            with pytest.raises(
                StorageError,
                match="Unknown local account"
            ):

                await operation()

        assert await storage.get_conversation(
            account, item["id"]
        ) == item

    run_case(scenario)


def test_unknown_account(run_case):

    async def scenario(storage, account):

        with pytest.raises(StorageError):

            await storage.list_conversations(
                account + 99999
            )

    run_case(scenario)


@pytest.mark.parametrize(
    "invalid_account",
    [0, -1, True, "1"]
)
def test_invalid_account(
    run_case,
    invalid_account
):

    async def scenario(storage, account):

        with pytest.raises(
            ValueError,
            match="Invalid account ID"
        ):

            await storage.list_conversations(
                invalid_account
            )

    run_case(scenario)


@pytest.mark.parametrize(
    "invalid_payload",
    [
        None,
        {},
        {"id": "invalid"},
        {"id": 42},
        {
            "id": str(uuid4()),
            "name": float("nan")
        }
    ]
)
def test_invalid_conversation(
    run_case,
    invalid_payload
):

    async def scenario(storage, account):

        with pytest.raises(ValueError):

            await storage.upsert_conversation(
                account, invalid_payload
            )

        assert await storage.list_conversations(
            account
        ) == []

    run_case(scenario)


def test_delete_conversation_cascade(run_case):

    async def scenario(storage, account):

        item = conversation()

        await storage.upsert_conversation(
            account, item
        )

        await insert_message(
            storage, account, item["id"]
        )

        assert await dependent_counts(
            storage, account
        ) == (1, 1)

        assert await storage.delete_conversation(
            account, item["id"]
        )

        assert await dependent_counts(
            storage, account
        ) == (0, 0)

        assert await storage.list_conversations(
            account
        ) == []

    run_case(scenario)


def test_reconcile_complete_snapshot(run_case):

    async def scenario(storage, account):

        keep = conversation("Keep")

        remove = conversation("Remove")

        added = conversation("New")

        for item in (keep, remove):

            await storage.upsert_conversation(
                account, item
            )

            await insert_message(
                storage, account, item["id"]
            )

        updated = dict(keep, name="Updated")

        deleted = await storage.reconcile_conversations(
            account,
            [updated, added]
        )

        assert deleted == 1

        assert await storage.get_conversation(
            account, remove["id"]
        ) is None

        assert await storage.get_conversation(
            account, keep["id"]
        ) == updated

        assert await storage.get_conversation(
            account, added["id"]
        ) == added

        assert await dependent_counts(
            storage, account
        ) == (1, 1)

    run_case(scenario)


def test_reconcile_empty_snapshot(run_case):

    async def scenario(storage, account):

        item = conversation()

        await storage.upsert_conversation(
            account, item
        )

        await insert_message(
            storage, account, item["id"]
        )

        other_account = (
            await storage.get_or_create_account(
                str(uuid4())
            )
        )

        await storage.upsert_conversation(
            other_account, item
        )

        assert await storage.reconcile_conversations(
            account, []
        ) == 1

        assert await storage.list_conversations(
            account
        ) == []

        assert await dependent_counts(
            storage, account
        ) == (0, 0)

        assert await storage.get_conversation(
            other_account, item["id"]
        ) == item

    run_case(scenario)


def test_reconcile_duplicate_rejected(run_case):

    async def scenario(storage, account):

        item = conversation()

        with pytest.raises(
            ValueError,
            match="Duplicate conversation ID"
        ):

            await storage.reconcile_conversations(
                account,
                [item, item]
            )

        assert await storage.list_conversations(
            account
        ) == []

    run_case(scenario)


def test_invalid_snapshot_preserves_data(run_case):

    async def scenario(storage, account):

        item = conversation("Original")

        await storage.upsert_conversation(
            account, item
        )

        with pytest.raises(ValueError):

            await storage.reconcile_conversations(
                account,
                [
                    dict(item, name="Updated"),
                    {"id": "invalid"}
                ]
            )

        assert await storage.get_conversation(
            account, item["id"]
        ) == item

    run_case(scenario)


def test_conversation_persists_after_reopen(
    tmp_path,
    run_case
):

    async def scenario(storage, account):

        item = conversation()

        await storage.upsert_conversation(
            account, item
        )

        reopened = create_storage(tmp_path)

        await reopened.initialize()

        assert await reopened.get_conversation(
            account, item["id"]
        ) == item

    run_case(scenario)


def test_reconcile_transaction_rollback(
    run_case,
    monkeypatch
):

    async def scenario(storage, account):

        item = conversation("Original")

        await storage.upsert_conversation(
            account, item
        )

        original_method = (
            storage._upsert_conversation_on_connection
        )

        calls = 0

        async def failing_upsert(*args):

            nonlocal calls

            calls += 1

            if calls == 2:

                raise RuntimeError(
                    "Simulated write failure"
                )

            await original_method(*args)

        monkeypatch.setattr(
            storage,
            "_upsert_conversation_on_connection",
            failing_upsert
        )

        with pytest.raises(
            RuntimeError,
            match="Simulated write failure"
        ):

            await storage.reconcile_conversations(
                account,
                [
                    dict(item, name="Updated"),
                    conversation("New")
                ]
            )

        assert calls == 2

        assert await storage.list_conversations(
            account
        ) == [item]

    run_case(scenario)
