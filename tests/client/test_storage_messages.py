import asyncio

from copy import deepcopy
from uuid import uuid4

import pytest

from Client.config import ClientConfig
from Client.storage import LocalStorage, StorageError


TIMESTAMP = "2026-12-09T20:00:00Z"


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


def conversation():
    return {
        "id": str(uuid4()),
        "type": "group",
        "name": "Test conversation",
        "created_by": str(uuid4()),
        "created_at": TIMESTAMP
    }


def message_item(conversation_id, content="Hello"):
    return {
        "message": {
            "id": str(uuid4()),
            "conversation_id": conversation_id,
            "sender_id": str(uuid4()),
            "client_message_id": str(uuid4()),
            "content": content,
            "message_type": "text",
            "created_at": TIMESTAMP,
            "deleted_at": None
        },
        "statuses": []
    }


def message_status(message_id):
    return {
        "id": str(uuid4()),
        "message_id": message_id,
        "user_id": str(uuid4()),
        "delivered_at": TIMESTAMP,
        "read_at": None,
        "status": "delivered"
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

            item = conversation()

            await storage.upsert_conversation(
                account, item
            )

            await scenario(
                storage, account, item["id"]
            )

        asyncio.run(run())

    return execute


async def status_count(storage, account):

    async with storage.connection() as db:

        async with db.execute(
            """
            SELECT COUNT(*)
            FROM local_message_status
            WHERE account_id = ?
            """,
            (account,)
        ) as cursor:

            row = await cursor.fetchone()

    return row[0]


def test_insert_and_read(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)
        mid = item["message"]["id"]

        item["statuses"] = [message_status(mid)]

        await storage.upsert_message(account, item)

        assert await storage.get_message(
            account, mid
        ) == item

        assert await storage.list_messages(
            account, cid
        ) == [item]

    run_case(scenario)


def test_update_and_replace_statuses(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)
        mid = item["message"]["id"]

        first = message_status(mid)
        second = message_status(mid)

        item["statuses"] = [first, second]

        await storage.upsert_message(account, item)

        first["status"] = "read"
        first["read_at"] = TIMESTAMP

        item["statuses"] = [first]

        await storage.upsert_message(account, item)
        await storage.upsert_message(account, item)

        assert await storage.get_message(
            account, mid
        ) == item

        assert await status_count(
            storage, account
        ) == 1

        assert len(
            await storage.list_messages(account, cid)
        ) == 1

        item["statuses"] = []

        await storage.upsert_message(account, item)

        assert await status_count(
            storage, account
        ) == 0

    run_case(scenario)


def test_deleted_message_tombstone(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)
        mid = item["message"]["id"]

        await storage.upsert_message(account, item)

        item["message"]["deleted_at"] = TIMESTAMP

        await storage.upsert_message(account, item)

        result = await storage.get_message(
            account, mid
        )

        assert result["message"]["content"] is None

        assert result["message"]["deleted_at"] == \
            TIMESTAMP

        assert result["message"]["id"] == mid

        assert len(
            await storage.list_messages(account, cid)
        ) == 1

    run_case(scenario)


def test_account_isolation(run_case):

    async def scenario(storage, account, cid):

        other_account = (
            await storage.get_or_create_account(
                str(uuid4())
            )
        )

        conv = await storage.get_conversation(
            account, cid
        )

        await storage.upsert_conversation(
            other_account, conv
        )

        first = message_item(cid, "Account A")
        mid = first["message"]["id"]

        first["statuses"] = [message_status(mid)]

        second = deepcopy(first)

        second["message"]["content"] = "Account B"

        await storage.upsert_message(
            account, first
        )

        await storage.upsert_message(
            other_account, second
        )

        assert await storage.get_message(
            account, mid
        ) == first

        assert await storage.get_message(
            other_account, mid
        ) == second

        await storage.delete_message(account, mid)

        assert await storage.get_message(
            account, mid
        ) is None

        assert await storage.get_message(
            other_account, mid
        ) == second

        assert await status_count(
            storage, other_account
        ) == 1

    run_case(scenario)


def test_cross_server_account_rejected(
    tmp_path, run_case
):

    async def scenario(storage, account, cid):

        other = create_storage(
            tmp_path,
            "https://server-b.example.com"
        )

        item = message_item(cid)
        mid = item["message"]["id"]

        await storage.upsert_message(account, item)

        operations = (
            lambda: other.upsert_message(account, item),
            lambda: other.get_message(account, mid),
            lambda: other.list_messages(account, cid),
            lambda: other.delete_message(account, mid),
            lambda: other.reconcile_messages(account, cid, [])
        )

        for operation in operations:

            with pytest.raises(StorageError):

                await operation()

        assert await storage.get_message(
            account, mid
        ) == item

    run_case(scenario)


def test_unknown_conversation(run_case):

    async def scenario(storage, account, cid):

        unknown = str(uuid4())

        with pytest.raises(
            StorageError,
            match="Unknown local conversation"
        ):
            await storage.upsert_message(
                account, message_item(unknown)
            )

        with pytest.raises(StorageError):

            await storage.reconcile_messages(
                account, unknown, []
            )

    run_case(scenario)


def test_message_cannot_move_conversation(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)
        mid = item["message"]["id"]

        await storage.upsert_message(account, item)

        second = conversation()

        await storage.upsert_conversation(
            account, second
        )

        moved = deepcopy(item)

        moved["message"]["conversation_id"] = second["id"]

        with pytest.raises(
            StorageError,
            match="Message conversation mismatch"
        ):
            await storage.upsert_message(
                account, moved
            )

        assert await storage.get_message(
            account, mid
        ) == item

    run_case(scenario)


def test_reconcile_complete_snapshot(run_case):

    async def scenario(storage, account, cid):

        keep = message_item(cid, "Keep")
        remove = message_item(cid, "Remove")
        added = message_item(cid, "Added")

        for item in (keep, remove):

            mid = item["message"]["id"]

            item["statuses"] = [message_status(mid)]

            await storage.upsert_message(
                account, item
            )

        keep["message"]["content"] = "Updated"

        removed = await storage.reconcile_messages(
            account, cid, [keep, added]
        )

        assert removed == 1

        assert await storage.get_message(
            account, remove["message"]["id"]
        ) is None

        expected = sorted(
            [keep, added],
            key=lambda item: item["message"]["id"]
        )

        assert await storage.list_messages(
            account, cid
        ) == expected

        assert await status_count(
            storage, account
        ) == 1

    run_case(scenario)


def test_reconcile_empty_snapshot(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)

        item["statuses"] = [
            message_status(item["message"]["id"])
        ]

        await storage.upsert_message(account, item)

        second = conversation()

        await storage.upsert_conversation(
            account, second
        )

        other_item = message_item(second["id"])

        await storage.upsert_message(
            account, other_item
        )

        assert await storage.reconcile_messages(
            account, cid, []
        ) == 1

        assert await storage.list_messages(
            account, cid
        ) == []

        assert await status_count(
            storage, account
        ) == 0

        assert await storage.list_messages(
            account, second["id"]
        ) == [other_item]

    run_case(scenario)


def test_duplicate_message_rejected(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)

        with pytest.raises(
            ValueError,
            match="Duplicate message ID"
        ):
            await storage.reconcile_messages(
                account, cid, [item, item]
            )

        assert await storage.list_messages(
            account, cid
        ) == []

    run_case(scenario)


def test_snapshot_conversation_mismatch(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)

        await storage.upsert_message(account, item)

        with pytest.raises(ValueError):

            await storage.reconcile_messages(
                account,
                cid,
                [message_item(str(uuid4()))]
            )

        assert await storage.list_messages(
            account, cid
        ) == [item]

    run_case(scenario)


def test_reconcile_transaction_rollback(
    run_case, monkeypatch
):

    async def scenario(storage, account, cid):

        original = message_item(cid, "Original")
        mid = original["message"]["id"]

        original["statuses"] = [message_status(mid)]

        await storage.upsert_message(
            account, original
        )

        updated = deepcopy(original)

        updated["message"]["content"] = "Updated"
        updated["statuses"] = []

        original_method = (
            storage._upsert_message_on_connection
        )

        calls = 0

        async def failing_upsert(*args):

            nonlocal calls
            calls += 1

            if calls == 2:
                raise RuntimeError("Simulated failure")

            await original_method(*args)

        monkeypatch.setattr(
            storage,
            "_upsert_message_on_connection",
            failing_upsert
        )

        with pytest.raises(
            RuntimeError,
            match="Simulated failure"
        ):
            await storage.reconcile_messages(
                account,
                cid,
                [updated, message_item(cid)]
            )

        assert calls == 2

        assert await storage.get_message(
            account, mid
        ) == original

        assert await status_count(
            storage, account
        ) == 1

    run_case(scenario)


def test_message_persists_after_reopen(
    tmp_path, run_case
):

    async def scenario(storage, account, cid):

        item = message_item(cid)
        mid = item["message"]["id"]

        item["statuses"] = [message_status(mid)]

        await storage.upsert_message(account, item)

        reopened = create_storage(tmp_path)

        await reopened.initialize()

        assert await reopened.get_message(
            account, mid
        ) == item

    run_case(scenario)


def test_delete_message_cascade(run_case):

    async def scenario(storage, account, cid):

        item = message_item(cid)
        mid = item["message"]["id"]

        item["statuses"] = [message_status(mid)]

        await storage.upsert_message(account, item)

        assert await storage.delete_message(
            account, mid
        ) is True

        assert await storage.delete_message(
            account, mid
        ) is False

        assert await storage.get_message(
            account, mid
        ) is None

        assert await status_count(
            storage, account
        ) == 0

        assert await storage.get_conversation(
            account, cid
        ) is not None

    run_case(scenario)


@pytest.mark.parametrize(
    "invalid_case",
    [
        "message_id",
        "status_message_id",
        "duplicate_status",
        "status_user_id",
        "status_list",
        "invalid_json"
    ]
)
def test_invalid_message_payload(
    run_case, invalid_case
):

    async def scenario(storage, account, cid):

        original = message_item(cid)
        mid = original["message"]["id"]

        original["statuses"] = [message_status(mid)]

        await storage.upsert_message(
            account, original
        )

        item = deepcopy(original)

        if invalid_case == "message_id":

            item["message"]["id"] = "invalid"

        elif invalid_case == "status_message_id":

            item["statuses"][0]["message_id"] = str(uuid4())

        elif invalid_case == "duplicate_status":

            item["statuses"].append(
                deepcopy(item["statuses"][0])
            )

        elif invalid_case == "status_user_id":

            item["statuses"][0]["user_id"] = None

        elif invalid_case == "status_list":

            item["statuses"] = None

        elif invalid_case == "invalid_json":

            item["message"]["content"] = float("nan")

        with pytest.raises(ValueError):

            await storage.upsert_message(
                account, item
            )

        assert await storage.get_message(
            account, mid
        ) == original

    run_case(scenario)
