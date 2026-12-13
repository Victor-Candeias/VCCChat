"""SEC-001 HTTP and concurrent history generation integration."""

import asyncio
import os
import sqlite3

from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest

from fastapi import HTTPException

from Server.database.connection import (
    AsyncSessionLocal,
    DATABASE_PATH,
    DEFAULT_DATABASE_PATH,
    engine,
)

from Server.security.sync_cursor import decode_sync_cursor
from Server.services.sync_feed import get_incremental_changes

from tests.test_realtime_messages import (
    client,
    accounts,
    private_chat,
    headers,
    send_message,
)

from tests.test_sync_checkpoint import checkpoint
from tests.test_sync_feed import changes, get_page


INVALID = "Invalid synchronization cursor"


@pytest.fixture(autouse=True)
def require_isolated_database():
    assert os.environ["VCCCHAT_TEST_URL"] == (
        "http://127.0.0.1:8001"
    )

    path = Path(os.environ["VCCCHAT_DATABASE_PATH"])

    assert path.is_absolute()
    assert not path.is_symlink()

    path = path.resolve(strict=True)

    assert path == DATABASE_PATH
    assert path != DEFAULT_DATABASE_PATH.resolve()
    assert path.is_relative_to(Path("/tmp"))
    assert path.name == "vccchat_test.db"
    assert path.stat().st_nlink == 1

    assert path.parent.name.startswith((
        "vccchat-sec001-http-",
        "vccchat-tests.",
    ))

    assert path.parent.stat().st_uid == os.getuid()
    assert path.parent.stat().st_mode & 0o077 == 0


def connect_database(mode="ro"):
    return sqlite3.connect(
        DATABASE_PATH.as_uri() + "?mode=" + mode,
        uri=True,
        timeout=5
    )


def read_state():
    with closing(connect_database()) as db:
        rows = db.execute(
            """
            SELECT last_sequence_id,
                   min_valid_sequence_id,
                   generation_id
            FROM sync_state
            WHERE id = 1
            """
        ).fetchall()

        assert len(rows) == 1

        return rows[0]


def history():
    with closing(connect_database()) as db:
        return db.execute(
            "SELECT * FROM sync_changes ORDER BY sequence_id"
        ).fetchall()


def change_test_generation(expected):
    """Simulate generation rotation on synthetic data only."""

    replacement = str(uuid4())

    assert replacement != expected

    with closing(connect_database("rw")) as db:
        db.execute("BEGIN IMMEDIATE")

        result = db.execute(
            """
            UPDATE sync_state
            SET generation_id = ?
            WHERE id = 1 AND generation_id = ?
            """,
            (replacement, expected)
        )

        assert result.rowcount == 1

        db.commit()

    assert read_state()[2] == replacement

    return replacement


def assert_rejected(response):
    assert response.status_code == 400
    assert response.json() == {"detail": INVALID}


def test_http_history_generation_rotation(
    client, accounts, private_chat
):
    alice = accounts["alice"]
    bob = accounts["bob"]
    charlie = accounts["charlie"]

    original = read_state()
    generation_a = original[2]

    alice_old = checkpoint(client, alice)
    bob_old = checkpoint(client, bob)

    assert decode_sync_cursor(
        bob_old,
        bob["user_id"],
        generation_id=generation_a
    ) == original[0]

    assert get_page(client, bob, bob_old)["items"] == []

    original_history = history()

    generation_b = change_test_generation(generation_a)

    assert read_state() == (*original[:2], generation_b)
    assert history() == original_history

    assert_rejected(changes(client, alice, alice_old))
    assert_rejected(changes(client, bob, bob_old))

    print("Old generation HTTP cursors: REJECTED")

    bob_new = checkpoint(client, bob)
    alice_new = checkpoint(client, alice)
    charlie_new = checkpoint(client, charlie)

    assert decode_sync_cursor(
        bob_new,
        bob["user_id"],
        generation_id=generation_b
    ) == original[0]

    assert get_page(client, bob, bob_new)["items"] == []

    assert_rejected(changes(client, bob, alice_new))

    unauthorized = client.get(
        "/api/v1/sync/changes",
        params={"cursor": bob_new}
    )

    assert unauthorized.status_code == 401

    print("Existing authenticated sessions: ACCEPTED")
    print("Cross-user cursor: REJECTED")
    print("Unauthenticated request: REJECTED")

    message = send_message(
        client, alice, private_chat
    )

    page = get_page(client, bob, bob_new)

    assert len(page["items"]) == 1

    item = page["items"][0]

    assert item["event_type"] == "message.created"
    assert item["message_id"] == message["id"]
    assert item["conversation_id"] == private_chat["id"]

    assert "content" not in item
    assert "sequence_id" not in item
    assert "user_id" not in item

    assert page["has_more"] is False

    assert get_page(
        client, bob, page["next_cursor"]
    )["items"] == []

    outsider = get_page(
        client, charlie, charlie_new
    )

    assert not any(
        item.get("message_id") == message["id"]
        for item in outsider["items"]
    )

    assert_rejected(changes(client, bob, bob_old))

    assert decode_sync_cursor(
        page["next_cursor"],
        bob["user_id"],
        generation_id=generation_b
    ) == read_state()[0]

    print("New generation incremental feed: PASSED")
    print("New event delivered: PASSED")
    print("Unauthorized event isolation: PASSED")
    print("Old cursor remains rejected: PASSED")


class InterleavedReader:
    """Expose actual SQL results at a controlled boundary."""

    def __init__(
        self, session, boundary, committed, fresh_view
    ):
        self.session = session
        self.boundary = boundary
        self.committed = committed
        self.fresh_view = fresh_view
        self.calls = 0
        self.observed_generation = None

    async def execute(self, statement, *args, **kwargs):
        self.calls += 1

        if self.calls == 1:
            return await self.session.execute(
                statement, *args, **kwargs
            )

        assert self.calls == 2

        if self.fresh_view:
            await self.session.rollback()

        self.boundary.set()

        await asyncio.wait_for(
            self.committed.wait(), timeout=10
        )

        result = await self.session.execute(
            statement, *args, **kwargs
        )

        frozen = result.freeze()
        rows = frozen().all()

        assert rows

        self.observed_generation = rows[0][3]

        return frozen()

    async def scalar(self, statement, *args, **kwargs):
        result = await self.execute(
            statement, *args, **kwargs
        )

        return result.scalar_one_or_none()

    def __getattr__(self, name):
        return getattr(self.session, name)


@pytest.mark.parametrize(
    "fresh_view",
    [False, True],
    ids=["same-session", "fresh-database-view"]
)
def test_concurrent_history_generation(
    client, accounts, private_chat, fresh_view
):
    alice = accounts["alice"]
    bob = accounts["bob"]

    original = read_state()
    generation_a = original[2]

    cursor = checkpoint(client, bob)

    message = send_message(
        client, alice, private_chat
    )

    expected_history = history()
    expected_sequence = read_state()[0]

    async def scenario():
        boundary = asyncio.Event()
        committed = asyncio.Event()

        async def writer():
            await asyncio.wait_for(
                boundary.wait(), timeout=10
            )

            try:
                return await asyncio.to_thread(
                    change_test_generation,
                    generation_a
                )
            finally:
                committed.set()

        writer_task = asyncio.create_task(writer())

        try:
            async with AsyncSessionLocal() as session:
                reader = InterleavedReader(
                    session,
                    boundary,
                    committed,
                    fresh_view
                )

                response = None
                rejection = None

                try:
                    response = await asyncio.wait_for(
                        get_incremental_changes(
                            reader,
                            bob["user_id"],
                            cursor,
                            50
                        ),
                        timeout=15
                    )

                except HTTPException as error:
                    rejection = error

                generation_b = await writer_task

                assert reader.calls == 2

                observed = reader.observed_generation

                assert observed in (
                    generation_a, generation_b
                )

                if fresh_view:
                    assert observed == generation_b

                if observed == generation_b:
                    assert response is None
                    assert rejection is not None
                    assert rejection.status_code == 400
                    assert rejection.detail == INVALID

                    print("Mixed-generation read: REJECTED")

                else:
                    assert not fresh_view
                    assert rejection is None
                    assert response is not None

                    assert decode_sync_cursor(
                        response.next_cursor,
                        bob["user_id"],
                        generation_id=generation_a
                    ) == expected_sequence

                    assert any(
                        item.message_id == message["id"]
                        for item in response.items
                    )

                    with pytest.raises(HTTPException) as error:
                        decode_sync_cursor(
                            response.next_cursor,
                            bob["user_id"],
                            generation_id=generation_b
                        )

                    assert error.value.status_code == 400

                    print("Consistent older snapshot: PRESERVED")

                assert read_state()[2] == generation_b

                return generation_b

        finally:
            boundary.set()

            if not writer_task.done():
                writer_task.cancel()

            await asyncio.gather(
                writer_task,
                return_exceptions=True
            )

            await engine.dispose()

    generation_b = asyncio.run(scenario())

    assert read_state()[0] == expected_sequence
    assert history() == expected_history

    assert_rejected(changes(client, bob, cursor))

    fresh_cursor = checkpoint(client, bob)

    assert decode_sync_cursor(
        fresh_cursor,
        bob["user_id"],
        generation_id=generation_b
    ) == expected_sequence

    assert get_page(
        client, bob, fresh_cursor
    )["items"] == []

    print("Concurrent generation change: CONFIRMED")
    print("History and sequence state: PRESERVED")
    print("Old cursor after concurrent change: REJECTED")
    print("Fresh HTTP checkpoint: ACCEPTED")
