import asyncio
import sqlite3

from copy import deepcopy
from uuid import uuid4

import pytest

from Client.config import ClientConfig
from Client.storage import (
    APPLICATION_ID,
    SCHEMA_STATEMENTS,
    LocalStorage,
    StorageError,
    SyncCheckpoint,
    CursorConflictError
)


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


def snapshot(name="Conversation"):

    cid = str(uuid4())
    mid = str(uuid4())
    uid = str(uuid4())

    return {
        "conversation": {
            "id": cid,
            "type": "group",
            "name": name,
            "created_by": uid,
            "created_at": TIMESTAMP
        },
        "messages": [
            {
                "message": {
                    "id": mid,
                    "conversation_id": cid,
                    "sender_id": uid,
                    "client_message_id": str(uuid4()),
                    "content": name,
                    "message_type": "text",
                    "created_at": TIMESTAMP,
                    "deleted_at": None
                },
                "statuses": [
                    {
                        "id": str(uuid4()),
                        "message_id": mid,
                        "user_id": str(uuid4()),
                        "delivered_at": TIMESTAMP,
                        "read_at": None,
                        "status": "delivered"
                    }
                ]
            }
        ]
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


async def full(storage, account, expected, items, token="initial"):

    return await storage.apply_full_snapshot(
        account,
        expected=expected,
        checkpoint_cursor=token,
        snapshots=items
    )


async def incremental(
    storage,
    account,
    expected,
    items,
    removed=None,
    token="next"
):

    return await storage.apply_incremental_page(
        account,
        expected=expected,
        next_cursor=token,
        snapshots=items,
        removed_conversation_ids=(
            [] if removed is None else removed
        )
    )


async def read_cache(storage, account):

    conversations = await storage.list_conversations(
        account
    )

    return [
        {
            "conversation": conversation,
            "messages": await storage.list_messages(
                account,
                conversation["id"]
            )
        }
        for conversation in conversations
    ]


def test_full_snapshot_replaces_cache(run_case):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        assert initial == SyncCheckpoint(account, None, 0)

        old = snapshot("Old")

        first = await full(
            storage, account, initial, [old]
        )

        assert first.revision == 1

        new = snapshot("New")

        result = await full(
            storage, account, first, [new], "replacement"
        )

        assert await read_cache(storage, account) == [new]

        assert result == SyncCheckpoint(
            account, "replacement", 2
        )

        assert await storage.get_checkpoint(account) == result

    run_case(scenario)


def test_incremental_selective_reconciliation(run_case):

    async def scenario(storage, account):

        keep = snapshot("Keep")
        remove = snapshot("Remove")
        untouched = snapshot("Untouched")

        initial = await storage.get_checkpoint(account)

        first = await full(
            storage,
            account,
            initial,
            [keep, remove, untouched]
        )

        updated = deepcopy(keep)

        updated["conversation"]["name"] = "Updated"

        updated["messages"][0]["message"]["content"] = None

        updated["messages"][0]["message"]["deleted_at"] = (
            TIMESTAMP
        )

        updated["messages"][0]["statuses"] = []

        result = await incremental(
            storage,
            account,
            first,
            [updated],
            [remove["conversation"]["id"]]
        )

        expected_cache = sorted(
            [updated, untouched],
            key=lambda item: item["conversation"]["id"]
        )

        assert await read_cache(
            storage, account
        ) == expected_cache

        assert result.cursor == "next"
        assert result.revision == 2

    run_case(scenario)


@pytest.mark.parametrize(
    "token",
    ["next", "initial"]
)
def test_empty_incremental_page(run_case, token):

    async def scenario(storage, account):

        item = snapshot()

        initial = await storage.get_checkpoint(account)

        first = await full(
            storage, account, initial, [item]
        )

        result = await incremental(
            storage,
            account,
            first,
            [],
            token=token
        )

        assert await read_cache(storage, account) == [item]

        assert result.cursor == token

        assert result.revision == first.revision + 1

    run_case(scenario)


def test_stale_checkpoint_rejected(run_case):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        first = await full(
            storage, account, initial, [snapshot()]
        )

        current = snapshot("Current")

        latest = await full(
            storage,
            account,
            first,
            [current],
            "current"
        )

        with pytest.raises(CursorConflictError):

            await incremental(
                storage,
                account,
                first,
                [snapshot("Stale")]
            )

        assert await read_cache(
            storage, account
        ) == [current]

        assert await storage.get_checkpoint(
            account
        ) == latest

    run_case(scenario)


def test_aba_checkpoint_rejected(run_case):

    async def scenario(storage, account):

        old = await storage.get_checkpoint(account)

        first = await full(
            storage, account, old, [snapshot()]
        )

        await storage.invalidate_cursor(
            account,
            expected_cursor=first.cursor,
            expected_revision=first.revision
        )

        current = await storage.get_checkpoint(account)

        assert current.cursor is None
        assert current.revision == 2

        with pytest.raises(CursorConflictError):

            await full(
                storage,
                account,
                old,
                [snapshot("Stale")]
            )

        with pytest.raises(CursorConflictError):

            await storage.invalidate_cursor(
                account,
                expected_cursor=old.cursor,
                expected_revision=old.revision
            )

        assert await storage.get_checkpoint(
            account
        ) == current

        assert await read_cache(storage, account) == []

    run_case(scenario)


def test_concurrent_full_snapshots(tmp_path, run_case):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        first = snapshot("A")
        second = snapshot("B")

        results = await asyncio.gather(
            full(
                create_storage(tmp_path),
                account,
                initial,
                [first],
                "cursor-a"
            ),
            full(
                create_storage(tmp_path),
                account,
                initial,
                [second],
                "cursor-b"
            ),
            return_exceptions=True
        )

        assert sum(
            isinstance(value, SyncCheckpoint)
            for value in results
        ) == 1

        assert sum(
            isinstance(value, CursorConflictError)
            for value in results
        ) == 1

        winner = (
            0 if isinstance(results[0], SyncCheckpoint)
            else 1
        )

        assert await read_cache(storage, account) == [
            [first, second][winner]
        ]

        assert await storage.get_checkpoint(
            account
        ) == results[winner]

    run_case(scenario)


def test_rollback_after_cursor_write(run_case, monkeypatch):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        original_method = (
            storage._compare_and_set_cursor_on_connection
        )

        async def fail_after_update(*args):

            await original_method(*args)

            raise RuntimeError("Failure after cursor update")

        monkeypatch.setattr(
            storage,
            "_compare_and_set_cursor_on_connection",
            fail_after_update
        )

        with pytest.raises(
            RuntimeError,
            match="Failure after cursor update"
        ):

            await incremental(
                storage,
                account,
                first,
                [snapshot("New")],
                [original["conversation"]["id"]]
            )

        assert await read_cache(
            storage, account
        ) == [original]

        assert await storage.get_checkpoint(
            account
        ) == first

    run_case(scenario)


def test_rollback_during_message_write(run_case, monkeypatch):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        original_method = (
            storage._upsert_message_on_connection
        )

        calls = 0

        async def fail_on_second_message(*args):

            nonlocal calls

            calls += 1

            if calls == 2:
                raise RuntimeError("Message write failure")

            await original_method(*args)

        monkeypatch.setattr(
            storage,
            "_upsert_message_on_connection",
            fail_on_second_message
        )

        with pytest.raises(
            RuntimeError,
            match="Message write failure"
        ):

            await full(
                storage,
                account,
                first,
                [snapshot("A"), snapshot("B")]
            )

        assert calls == 2

        assert await read_cache(
            storage, account
        ) == [original]

        assert await storage.get_checkpoint(
            account
        ) == first

    run_case(scenario)


@pytest.mark.parametrize(
    "invalid_case",
    [
        "duplicate_conversation",
        "duplicate_message",
        "conversation_mismatch",
        "update_remove_overlap",
        "missing_cursor"
    ]
)
def test_invalid_page_preserves_cache(run_case, invalid_case):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        item = snapshot("New")

        items = [item]
        removed = []
        token = "new"

        if invalid_case == "duplicate_conversation":

            items.append(deepcopy(item))

        elif invalid_case == "duplicate_message":

            item["messages"].append(
                deepcopy(item["messages"][0])
            )

        elif invalid_case == "conversation_mismatch":

            item["messages"][0]["message"]["conversation_id"] = (
                str(uuid4())
            )

        elif invalid_case == "update_remove_overlap":

            removed.append(item["conversation"]["id"])

        elif invalid_case == "missing_cursor":

            token = None

        with pytest.raises(ValueError):

            await incremental(
                storage,
                account,
                first,
                items,
                removed,
                token
            )

        assert await read_cache(
            storage, account
        ) == [original]

        assert await storage.get_checkpoint(
            account
        ) == first

    run_case(scenario)


def test_checkpoint_account_scope(tmp_path, run_case):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        other_account = await storage.get_or_create_account(
            str(uuid4())
        )

        with pytest.raises(
            ValueError,
            match="Checkpoint account mismatch"
        ):

            await full(
                storage,
                other_account,
                initial,
                [snapshot()]
            )

        other_server = create_storage(
            tmp_path,
            "https://server-b.example.com"
        )

        with pytest.raises(StorageError):

            await full(
                other_server,
                account,
                initial,
                [snapshot()]
            )

        assert await storage.get_checkpoint(
            account
        ) == initial

        assert await read_cache(
            storage, other_account
        ) == []

    run_case(scenario)


def test_atomic_checkpoint_persists(tmp_path, run_case):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        item = snapshot()

        result = await full(
            storage, account, initial, [item]
        )

        reopened = create_storage(tmp_path)

        await reopened.initialize()

        assert await reopened.get_checkpoint(
            account
        ) == result

        assert await read_cache(
            reopened, account
        ) == [item]

    run_case(scenario)


def test_empty_full_snapshot(run_case):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        first = await full(
            storage,
            account,
            initial,
            [snapshot()]
        )

        result = await full(
            storage,
            account,
            first,
            [],
            "empty"
        )

        assert await read_cache(storage, account) == []

        assert result.cursor == "empty"

        assert result.revision == 2

    run_case(scenario)


def test_schema_v1_rejected_without_writes(tmp_path):

    storage = create_storage(tmp_path)

    db = sqlite3.connect(storage.path)

    try:

        for statement in SCHEMA_STATEMENTS:

            statement = statement.replace(
                "        sync_revision INTEGER NOT NULL DEFAULT 0 "
                "CHECK (sync_revision >= 0),\n",
                ""
            )

            db.execute(statement)

        db.execute(
            f"PRAGMA application_id = {APPLICATION_ID}"
        )

        db.execute("PRAGMA user_version = 1")

        db.commit()

    finally:

        db.close()

    original = storage.path.read_bytes()

    with pytest.raises(
        StorageError,
        match="Unsupported client schema version"
    ):

        asyncio.run(storage.initialize())

    assert storage.path.read_bytes() == original
