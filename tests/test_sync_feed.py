from tests.sync_cursor_helpers import read_test_generation

import asyncio

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from fastapi import HTTPException

from Server.security.sync_cursor import (
    encode_sync_cursor,
    decode_sync_cursor
)

from Server.services.sync_feed import (
    get_incremental_changes
)

from tests.test_realtime_messages import (
    client,
    accounts,
    private_chat,
    group_chat,
    headers,
    send_message
)

from tests.test_sync_checkpoint import (
    checkpoint,
    read_sync_state
)


URL = "/api/v1/sync/changes"


def changes(client, user, cursor, **params):

    return client.get(
        URL,
        headers=headers(user),
        params={
            "cursor": cursor,
            **params
        }
    )


def get_page(client, user, cursor, **params):

    response = changes(
        client,
        user,
        cursor,
        **params
    )

    assert response.status_code == 200, response.text

    assert response.headers["Cache-Control"] == "no-store"

    data = response.json()

    assert set(data) == {
        "items",
        "next_cursor",
        "has_more"
    }

    assert len(data['next_cursor']) == 71

    return data


def remove_member(client, accounts, conversation):

    response = client.delete(
        f"/api/v1/conversations/{conversation['id']}"
        f"/members/{accounts['charlie']['user_id']}",

        headers=headers(accounts["alice"])
    )

    assert response.status_code in (200, 204), response.text


def add_member(client, accounts, conversation):

    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/members",

        headers=headers(accounts["alice"]),

        json={
            "user_id": accounts["charlie"]["user_id"]
        }
    )

    assert response.status_code == 201, response.text


def test_feed_requires_authentication(client):

    response = client.get(
        URL,
        params={"cursor": "invalid"}
    )

    assert response.status_code == 401


def test_feed_invalid_token(client):

    response = client.get(
        URL,

        headers={
            "Authorization": "Bearer invalid-token"
        },

        params={"cursor": "invalid"}
    )

    assert response.status_code == 401


def test_feed_requires_cursor(client, accounts):

    response = client.get(
        URL,
        headers=headers(accounts["alice"])
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "invalid",
        "!" * 71
    ]
)
def test_feed_rejects_invalid_cursor(
    client,
    accounts,
    cursor
):

    response = changes(
        client,
        accounts["alice"],
        cursor
    )

    assert response.status_code == 400


def test_feed_rejects_tampered_cursor(
    client,
    accounts
):

    user = accounts["alice"]

    cursor = checkpoint(client, user)

    replacement = (
        "B" if cursor[0] == "A" else "A"
    )

    tampered = replacement + cursor[1:]

    response = changes(
        client,
        user,
        tampered
    )

    assert response.status_code == 400


def test_feed_rejects_other_user_cursor(
    client,
    accounts
):

    cursor = checkpoint(
        client,
        accounts["alice"]
    )

    response = changes(
        client,
        accounts["bob"],
        cursor
    )

    assert response.status_code == 400


def test_feed_rejects_future_cursor(
    client,
    accounts
):

    user = accounts["alice"]

    sequence, _ = read_sync_state()

    cursor = encode_sync_cursor(user['user_id'], sequence + 1, generation_id=read_test_generation())

    response = changes(
        client,
        user,
        cursor
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    "limit",
    [0, 101]
)
def test_feed_rejects_invalid_limit(
    client,
    accounts,
    limit
):

    user = accounts["alice"]

    cursor = checkpoint(client, user)

    response = changes(
        client,
        user,
        cursor,
        limit=limit
    )

    assert response.status_code == 422


def test_feed_empty_page(client, accounts):

    user = accounts["alice"]

    cursor = checkpoint(client, user)

    page = get_page(
        client,
        user,
        cursor
    )

    assert page["items"] == []

    assert decode_sync_cursor(page['next_cursor'], user['user_id'], generation_id=read_test_generation()) == decode_sync_cursor(cursor, user['user_id'], generation_id=read_test_generation())

    assert page["has_more"] is False


def test_feed_message_created(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    page = get_page(
        client,
        user,
        cursor
    )

    assert len(page["items"]) == 1

    item = page["items"][0]

    assert item["event_type"] == "message.created"

    assert item["message_id"] == message["id"]

    assert item["conversation_id"] == private_chat["id"]

    assert "sequence_id" not in item

    assert "user_id" not in item

    assert "content" not in item

    assert page["has_more"] is False


def test_feed_pagination(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    expected = []

    for _ in range(5):

        message = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        expected.append(message["id"])

    recovered = []

    for size, more in (
        (2, True),
        (2, True),
        (1, False)
    ):

        page = get_page(
            client,
            user,
            cursor,
            limit=2
        )

        assert len(page["items"]) == size

        assert page["has_more"] is more

        recovered.extend(
            item["message_id"]
            for item in page["items"]
        )

        previous = decode_sync_cursor(cursor, user['user_id'], generation_id=read_test_generation())

        current = decode_sync_cursor(page['next_cursor'], user['user_id'], generation_id=read_test_generation())

        assert current > previous

        cursor = page["next_cursor"]

    assert recovered == expected

    page = get_page(
        client,
        user,
        cursor
    )

    assert page["items"] == []

    assert not page["has_more"]


def test_feed_exact_limit(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    for _ in range(2):

        send_message(
            client,
            accounts["alice"],
            private_chat
        )

    page = get_page(
        client,
        user,
        cursor,
        limit=2
    )

    assert len(page["items"]) == 2

    assert page["has_more"] is False


def test_feed_other_user_isolation(
    client,
    accounts,
    private_chat
):

    user = accounts["charlie"]

    cursor = checkpoint(client, user)

    send_message(
        client,
        accounts["alice"],
        private_chat
    )

    page = get_page(
        client,
        user,
        cursor
    )

    assert page["items"] == []

    assert page["has_more"] is False

    sequence, _ = read_sync_state()

    assert decode_sync_cursor(page['next_cursor'], user['user_id'], generation_id=read_test_generation()) == sequence


def test_feed_removed_member(
    client,
    accounts,
    group_chat
):

    user = accounts["charlie"]

    cursor = checkpoint(client, user)

    send_message(
        client,
        accounts["alice"],
        group_chat
    )

    remove_member(
        client,
        accounts,
        group_chat
    )

    send_message(
        client,
        accounts["alice"],
        group_chat
    )

    page = get_page(
        client,
        user,
        cursor
    )

    assert len(page["items"]) == 1

    item = page["items"][0]

    assert item["event_type"] == (
        "conversation.member_removed"
    )

    assert item["subject_user_id"] == user["user_id"]

    assert item["conversation_id"] == group_chat["id"]

    following = get_page(
        client,
        user,
        page["next_cursor"]
    )

    assert following["items"] == []


def test_feed_readmitted_member(
    client,
    accounts,
    group_chat
):

    user = accounts["charlie"]

    cursor = checkpoint(client, user)

    send_message(
        client,
        accounts["alice"],
        group_chat
    )

    remove_member(
        client,
        accounts,
        group_chat
    )

    send_message(
        client,
        accounts["alice"],
        group_chat
    )

    add_member(
        client,
        accounts,
        group_chat
    )

    latest = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    page = get_page(
        client,
        user,
        cursor
    )

    assert [
        item["event_type"]
        for item in page["items"]
    ] == [
        "conversation.member_removed",
        "conversation.member_added",
        "message.created"
    ]

    assert page["items"][-1]["message_id"] == latest["id"]


def test_feed_expired_cursor():

    async def run():

        user_id = str(uuid4())

        cursor = encode_sync_cursor(user_id, 4, generation_id=TEST_GENERATION)

        db = AsyncMock()

        _configure_mock_feed(db)

        with pytest.raises(HTTPException) as error:

            await get_incremental_changes(
                db,
                user_id,
                cursor,
                50
            )

        assert error.value.status_code == 410

    asyncio.run(run())


def test_feed_minimum_valid_cursor():

    async def run():

        user_id = str(uuid4())

        cursor = encode_sync_cursor(user_id, 5, generation_id=TEST_GENERATION)

        db = AsyncMock()

        _configure_mock_feed(db)

        page = await get_incremental_changes(
            db,
            user_id,
            cursor,
            50
        )

        assert page.items == []

        assert not page.has_more

        assert decode_sync_cursor(page.next_cursor, user_id, generation_id=TEST_GENERATION) == 10

        assert db.execute.await_count + db.scalar.await_count == 2

        db.commit.assert_not_called()

        db.flush.assert_not_called()

    asyncio.run(run())


TEST_GENERATION = 'e0d473ea-67f7-4bc6-a8a7-bcd9d032a273'


def _configure_mock_feed(db):

    from sqlalchemy.engine.result import (
        IteratorResult,
        SimpleResultMetaData,
    )

    queries = []

    def result(statement):

        names = [
            description["name"]
            for description in statement.column_descriptions
        ]

        queries.append(names)

        if len(queries) == 1:

            assert names == ["generation_id"]

            values = (TEST_GENERATION,)

        else:

            assert len(queries) == 2

            expected = {
                "last_sequence_id": 10,
                "min_valid_sequence_id": 5,
                "SyncChange": None,
                "generation_id": TEST_GENERATION,
            }

            assert len(names) == len(expected)
            assert set(names) == set(expected)

            values = tuple(expected[name] for name in names)

        return IteratorResult(
            SimpleResultMetaData(names),
            iter([values])
        )

    db.execute.side_effect = result

    db.scalar.side_effect = (
        lambda statement: result(statement).scalar_one_or_none()
    )
