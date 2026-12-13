from tests.sync_cursor_helpers import read_test_generation

from Server.security.sync_cursor import decode_sync_cursor

import asyncio
import os
import sqlite3

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from fastapi import HTTPException, Response

from Server.api.sync import get_sync_checkpoint

from Server.models.sync_state import SyncState

from Server.security.sync_cursor import (
    encode_sync_cursor
)

from tests.test_realtime_messages import (
    client,
    accounts,
    private_chat,
    headers,
    send_message
)


URL = "/api/v1/sync/checkpoint"


def read_sync_state():

    database = Path(
        os.environ["VCCCHAT_DATABASE_PATH"]
    ).resolve()

    connection = sqlite3.connect(
        database.as_uri() + "?mode=ro",
        uri=True
    )

    try:

        row = connection.execute(
            """
            SELECT
                last_sequence_id,
                min_valid_sequence_id
            FROM sync_state
            WHERE id = 1
            """
        ).fetchone()

        assert row is not None

        return row

    finally:

        connection.close()


def checkpoint(client, user):

    response = client.get(
        URL,
        headers=headers(user)
    )

    assert response.status_code == 200, response.text

    data = response.json()

    assert set(data) == {"cursor"}

    assert len(data['cursor']) == 71

    assert response.headers["Cache-Control"] == "no-store"

    return data["cursor"]


def test_checkpoint_requires_authentication(client):

    response = client.get(URL)

    assert response.status_code == 401


def test_checkpoint_rejects_invalid_token(client):

    response = client.get(
        URL,
        headers={
            "Authorization": "Bearer invalid-token"
        }
    )

    assert response.status_code == 401


def test_checkpoint_matches_persistent_sequence(
    client,
    accounts
):

    user = accounts["alice"]

    sequence, _ = read_sync_state()

    cursor = checkpoint(
        client,
        user
    )

    assert decode_sync_cursor(cursor, user['user_id'], generation_id=read_test_generation()) == sequence


def test_checkpoint_is_read_only(
    client,
    accounts
):

    before = read_sync_state()

    first = checkpoint(
        client,
        accounts["alice"]
    )

    second = checkpoint(
        client,
        accounts["alice"]
    )

    after = read_sync_state()

    assert before == after

    assert decode_sync_cursor(first, accounts['alice']['user_id'], generation_id=read_test_generation()) == decode_sync_cursor(second, accounts['alice']['user_id'], generation_id=read_test_generation())


def test_checkpoint_is_user_specific(
    client,
    accounts
):

    sequence, _ = read_sync_state()

    alice = checkpoint(
        client,
        accounts["alice"]
    )

    bob = checkpoint(
        client,
        accounts["bob"]
    )

    assert alice != bob

    assert decode_sync_cursor(alice, accounts['alice']['user_id'], generation_id=read_test_generation()) == sequence

    assert decode_sync_cursor(bob, accounts['bob']['user_id'], generation_id=read_test_generation()) == sequence


def test_checkpoint_advances_after_message(
    client,
    accounts,
    private_chat
):

    user = accounts["alice"]

    before_sequence, _ = read_sync_state()

    before_cursor = checkpoint(
        client,
        user
    )

    send_message(
        client,
        user,
        private_chat
    )

    after_sequence, _ = read_sync_state()

    after_cursor = checkpoint(
        client,
        user
    )

    assert after_sequence > before_sequence

    assert decode_sync_cursor(before_cursor, user['user_id'], generation_id=read_test_generation()) < decode_sync_cursor(after_cursor, user['user_id'], generation_id=read_test_generation())

    assert decode_sync_cursor(after_cursor, user['user_id'], generation_id=read_test_generation()) == after_sequence


def test_checkpoint_supports_zero_sequence():

    async def run():

        user = SimpleNamespace(
            id=str(uuid4())
        )

        db = AsyncMock()

        db.get.return_value = SimpleNamespace(last_sequence_id=0, min_valid_sequence_id=0, generation_id=TEST_GENERATION)

        response = Response()

        result = await get_sync_checkpoint(
            response=response,
            current_user=user,
            db=db
        )

        assert decode_sync_cursor(result.cursor, user.id, generation_id=TEST_GENERATION) == 0

        assert len(result.cursor) == 71

        db.get.assert_awaited_once_with(
            SyncState,
            1
        )

        db.commit.assert_not_called()

        db.flush.assert_not_called()

        db.add.assert_not_called()

    asyncio.run(run())


def test_checkpoint_missing_state_returns_500():

    async def run():

        user = SimpleNamespace(
            id=str(uuid4())
        )

        db = AsyncMock()

        db.get.return_value = None

        with pytest.raises(HTTPException) as error:

            await get_sync_checkpoint(
                response=Response(),
                current_user=user,
                db=db
            )

        assert error.value.status_code == 500

        db.commit.assert_not_called()

        db.flush.assert_not_called()

        db.add.assert_not_called()

    asyncio.run(run())


TEST_GENERATION = 'e0d473ea-67f7-4bc6-a8a7-bcd9d032a273'
