import asyncio
import json
import subprocess
import sys

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest

from Client.storage import (
    StorageError,
    SyncCheckpoint,
    CursorConflictError
)

from .test_storage_atomic import (
    create_storage,
    snapshot,
    full,
    incremental,
    read_cache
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


async def assert_integrity(storage):

    async with storage.connection() as db:

        async with db.execute(
            "PRAGMA integrity_check"
        ) as cursor:

            assert await cursor.fetchall() == [("ok",)]

        async with db.execute(
            "PRAGMA foreign_key_check"
        ) as cursor:

            assert await cursor.fetchall() == []


def test_concurrent_incremental_same_cursor(
    tmp_path, run_case
):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        candidate_a = deepcopy(original)
        candidate_b = deepcopy(original)

        candidate_a["conversation"]["name"] = "A"
        candidate_b["conversation"]["name"] = "B"

        results = await asyncio.gather(
            incremental(
                create_storage(tmp_path),
                account,
                first,
                [candidate_a],
                token=first.cursor
            ),
            incremental(
                create_storage(tmp_path),
                account,
                first,
                [candidate_b],
                token=first.cursor
            ),
            return_exceptions=True
        )

        assert sum(
            isinstance(result, SyncCheckpoint)
            for result in results
        ) == 1

        assert sum(
            isinstance(result, CursorConflictError)
            for result in results
        ) == 1

        winner = (
            0 if isinstance(results[0], SyncCheckpoint)
            else 1
        )

        assert await read_cache(storage, account) == [
            [candidate_a, candidate_b][winner]
        ]

        current = await storage.get_checkpoint(account)

        assert current.cursor == first.cursor
        assert current.revision == first.revision + 1

        await assert_integrity(storage)

    run_case(scenario)


def test_incremental_invalidation_race(
    tmp_path, run_case
):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        updated = deepcopy(original)

        updated["conversation"]["name"] = "Updated"

        results = await asyncio.gather(
            incremental(
                create_storage(tmp_path),
                account,
                first,
                [updated],
                token="updated-cursor"
            ),
            create_storage(tmp_path).invalidate_cursor(
                account,
                expected_cursor=first.cursor,
                expected_revision=first.revision
            ),
            return_exceptions=True
        )

        current = await storage.get_checkpoint(account)

        assert current.revision == first.revision + 1

        if isinstance(results[0], SyncCheckpoint):

            assert isinstance(
                results[1],
                CursorConflictError
            )

            assert current.cursor == "updated-cursor"

            assert await read_cache(
                storage, account
            ) == [updated]

        else:

            assert isinstance(
                results[0],
                CursorConflictError
            )

            assert results[1] is None
            assert current.cursor is None

            assert await read_cache(
                storage, account
            ) == []

        await assert_integrity(storage)

    run_case(scenario)


def test_cancellation_after_cursor_write(
    run_case, monkeypatch
):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        reached = asyncio.Event()

        original_method = (
            storage._compare_and_set_cursor_on_connection
        )

        async def pause_after_write(*args):

            await original_method(*args)

            reached.set()

            await asyncio.Future()

        monkeypatch.setattr(
            storage,
            "_compare_and_set_cursor_on_connection",
            pause_after_write
        )

        task = asyncio.create_task(
            incremental(
                storage,
                account,
                first,
                [snapshot("Uncommitted")],
                [original["conversation"]["id"]]
            )
        )

        await asyncio.wait_for(
            reached.wait(),
            timeout=10
        )

        task.cancel()

        with pytest.raises(asyncio.CancelledError):

            await task

        assert await storage.get_checkpoint(
            account
        ) == first

        assert await read_cache(
            storage, account
        ) == [original]

        await assert_integrity(storage)

    run_case(scenario)


def test_invalidation_rollback(
    run_case, monkeypatch
):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        original_method = (
            storage._compare_and_set_cursor_on_connection
        )

        async def fail_after_write(*args):

            await original_method(*args)

            raise RuntimeError(
                "Invalidation interrupted"
            )

        monkeypatch.setattr(
            storage,
            "_compare_and_set_cursor_on_connection",
            fail_after_write
        )

        with pytest.raises(
            RuntimeError,
            match="Invalidation interrupted"
        ):

            await storage.invalidate_cursor(
                account,
                expected_cursor=first.cursor,
                expected_revision=first.revision
            )

        assert await storage.get_checkpoint(
            account
        ) == first

        assert await read_cache(
            storage, account
        ) == [original]

        await assert_integrity(storage)

    run_case(scenario)


def test_deleted_account_checkpoint_rejected(run_case):

    async def scenario(storage, unused_account):

        user_id = str(uuid4())

        account = await storage.get_or_create_account(
            user_id
        )

        initial = await storage.get_checkpoint(account)

        old = await full(
            storage,
            account,
            initial,
            [snapshot("Old account")]
        )

        assert await storage.delete_account(user_id)

        recreated = await storage.get_or_create_account(
            user_id
        )

        assert recreated != account

        current = await storage.get_checkpoint(recreated)

        assert current.cursor is None
        assert current.revision == 0

        with pytest.raises(StorageError):

            await full(
                storage,
                account,
                old,
                [snapshot("Stale")]
            )

        with pytest.raises(
            ValueError,
            match="Checkpoint account mismatch"
        ):

            await full(
                storage,
                recreated,
                old,
                [snapshot("Stale")]
            )

        assert await read_cache(
            storage, recreated
        ) == []

        assert await storage.get_checkpoint(
            recreated
        ) == current

        await assert_integrity(storage)

    run_case(scenario)


CRASH_PROCESS = """
import asyncio
import json
import os
import sys

from pathlib import Path

from Client.config import ClientConfig
from Client.storage import LocalStorage


async def main():

    path, server_url, account, mode = sys.argv[1:]

    account = int(account)

    item = json.load(sys.stdin)

    storage = LocalStorage(
        ClientConfig(
            base_url=server_url,
            database_path=Path(path)
        )
    )

    await storage.initialize()

    expected = await storage.get_checkpoint(account)

    if mode == "before_commit":

        original_method = (
            storage._compare_and_set_cursor_on_connection
        )

        async def terminate_after_write(*args):

            await original_method(*args)

            os._exit(73)

        storage._compare_and_set_cursor_on_connection = (
            terminate_after_write
        )

    await storage.apply_full_snapshot(
        account,
        expected=expected,
        checkpoint_cursor="replacement",
        snapshots=[item]
    )

    if mode == "after_commit":

        os._exit(74)

    raise RuntimeError("Crash point was not reached")


asyncio.run(main())
"""


@pytest.mark.parametrize(
    "mode",
    ["before_commit", "after_commit"]
)
def test_abrupt_process_termination(
    tmp_path, run_case, mode
):

    async def scenario(storage, account):

        initial = await storage.get_checkpoint(account)

        original = snapshot("Original")

        first = await full(
            storage, account, initial, [original]
        )

        replacement = snapshot("Replacement")

        root = Path(__file__).resolve().parents[2]

        result = await asyncio.to_thread(
            subprocess.run,
            [
                sys.executable,
                "-c",
                CRASH_PROCESS,
                str(storage.path),
                storage.server_url,
                str(account),
                mode
            ],
            input=json.dumps(replacement),
            text=True,
            capture_output=True,
            timeout=30,
            cwd=root
        )

        expected_exit = (
            73 if mode == "before_commit" else 74
        )

        assert result.returncode == expected_exit, (
            result.stdout,
            result.stderr
        )

        reopened = create_storage(tmp_path)

        await reopened.initialize()

        current = await reopened.get_checkpoint(account)

        if mode == "before_commit":

            assert current == first

            assert await read_cache(
                reopened, account
            ) == [original]

        else:

            assert current.cursor == "replacement"

            assert current.revision == first.revision + 1

            assert await read_cache(
                reopened, account
            ) == [replacement]

        await assert_integrity(reopened)

    run_case(scenario)


def test_atomic_multi_account_isolation(
    tmp_path, run_case
):

    async def scenario(storage, account):

        second_account = (
            await storage.get_or_create_account(
                str(uuid4())
            )
        )

        second_server = create_storage(
            tmp_path,
            "https://server-b.example.com"
        )

        third_account = (
            await second_server.get_or_create_account(
                str(uuid4())
            )
        )

        item_a = snapshot("Account A")

        item_b = deepcopy(item_a)
        item_c = deepcopy(item_a)

        item_b["conversation"]["name"] = "Account B"
        item_c["conversation"]["name"] = "Server B"

        first = await full(
            storage,
            account,
            await storage.get_checkpoint(account),
            [item_a],
            "cursor-a"
        )

        second = await full(
            storage,
            second_account,
            await storage.get_checkpoint(second_account),
            [item_b],
            "cursor-b"
        )

        third = await full(
            second_server,
            third_account,
            await second_server.get_checkpoint(third_account),
            [item_c],
            "cursor-c"
        )

        await incremental(
            storage,
            account,
            first,
            [],
            [item_a["conversation"]["id"]],
            "cursor-a-updated"
        )

        assert await read_cache(
            storage, account
        ) == []

        assert await read_cache(
            storage, second_account
        ) == [item_b]

        assert await read_cache(
            second_server, third_account
        ) == [item_c]

        assert await storage.get_checkpoint(
            second_account
        ) == second

        assert await second_server.get_checkpoint(
            third_account
        ) == third

        current = await storage.get_checkpoint(account)

        assert current.cursor == "cursor-a-updated"

        assert current.revision == first.revision + 1

        await assert_integrity(storage)

    run_case(scenario)
