import os
import sqlite3

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.test_conversations import (
    client,
    users,
    private_conversation,
    group_conversation
)


PREFIX = "/api/v1"


def get_changes(conversation_id, event_type=None):

    database_path = Path(
        os.environ["VCCCHAT_DATABASE_PATH"]
    ).resolve()

    assert database_path.is_file()

    assert database_path.is_relative_to("/tmp")

    assert database_path.parent.name.startswith(
        "vccchat-tests."
    )

    connection = sqlite3.connect(
        database_path.as_uri() + "?mode=ro",
        uri=True,
        timeout=10
    )

    connection.row_factory = sqlite3.Row

    try:

        sql = """
            SELECT *
            FROM sync_changes
            WHERE conversation_id = ?
        """

        parameters = [conversation_id]

        if event_type is not None:

            sql += " AND event_type = ?"

            parameters.append(event_type)

        sql += " ORDER BY sequence_id"

        rows = connection.execute(
            sql,
            parameters
        ).fetchall()

        return [dict(row) for row in rows]

    finally:

        connection.close()


def recipient_ids(changes):

    return {
        change["user_id"]
        for change in changes
    }


def add_member(client, users, cid, name="charlie"):

    return client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["alice"]["headers"],
        json={
            "user_id": users[name]["id"]
        }
    )


def remove_member(client, users, cid, name="bob"):

    uid = users[name]["id"]

    return client.delete(
        f"{PREFIX}/conversations/{cid}/members/{uid}",
        headers=users["alice"]["headers"]
    )


def test_sc01_private_creation(
    users,
    private_conversation
):

    changes = get_changes(
        private_conversation["id"],
        "conversation.created"
    )

    assert len(changes) == 2

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


def test_sc02_group_creation(
    users,
    group_conversation
):

    changes = get_changes(
        group_conversation["id"],
        "conversation.created"
    )

    assert len(changes) == 2

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


def test_sc03_creator_receives_event(
    users,
    group_conversation
):

    changes = get_changes(
        group_conversation["id"],
        "conversation.created"
    )

    creator_id = users["alice"]["id"]

    assert creator_id in recipient_ids(changes)

    assert all(
        change["subject_user_id"] == creator_id
        for change in changes
    )


def test_sc04_member_receives_event(
    users,
    group_conversation
):

    changes = get_changes(
        group_conversation["id"],
        "conversation.created"
    )

    assert users["bob"]["id"] in recipient_ids(
        changes
    )


def test_sc05_external_user_excluded(
    users,
    group_conversation
):

    changes = get_changes(
        group_conversation["id"]
    )

    assert users["charlie"]["id"] not in (
        recipient_ids(changes)
    )


def test_sc06_duplicate_private_no_changes(
    client,
    users,
    private_conversation
):

    cid = private_conversation["id"]

    before = get_changes(cid)

    response = client.post(
        f"{PREFIX}/conversations",
        headers=users["alice"]["headers"],
        json={
            "type": "private",
            "member_ids": [
                users["bob"]["id"]
            ]
        }
    )

    assert response.status_code == 201

    assert response.json()["id"] == cid

    assert get_changes(cid) == before


def test_sc07_member_added(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    response = add_member(client, users, cid)

    assert response.status_code == 201, response.text

    changes = get_changes(
        cid,
        "conversation.member_added"
    )

    assert len(changes) == 3

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"],
        users["charlie"]["id"]
    }


def test_sc08_new_member_receives_event(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    response = add_member(client, users, cid)

    assert response.status_code == 201

    uid = users["charlie"]["id"]

    changes = get_changes(
        cid,
        "conversation.member_added"
    )

    assert uid in recipient_ids(changes)

    assert all(
        change["subject_user_id"] == uid
        for change in changes
    )


def test_sc09_duplicate_member_no_changes(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    before = get_changes(cid)

    response = add_member(
        client,
        users,
        cid,
        "bob"
    )

    assert response.status_code == 409

    assert get_changes(cid) == before


def test_sc10_member_removed(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    response = remove_member(client, users, cid)

    assert response.status_code == 200

    changes = get_changes(
        cid,
        "conversation.member_removed"
    )

    assert len(changes) == 2

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


def test_sc11_removed_member_invalidation(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    response = remove_member(client, users, cid)

    assert response.status_code == 200

    uid = users["bob"]["id"]

    changes = get_changes(
        cid,
        "conversation.member_removed"
    )

    assert uid in recipient_ids(changes)

    assert all(
        change["subject_user_id"] == uid
        for change in changes
    )

    response = client.get(
        f"{PREFIX}/conversations/{cid}",
        headers=users["bob"]["headers"]
    )

    assert response.status_code == 404


def test_sc12_forbidden_operation_no_changes(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    before = get_changes(cid)

    response = client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["bob"]["headers"],
        json={
            "user_id": users["charlie"]["id"]
        }
    )

    assert response.status_code == 403

    assert get_changes(cid) == before


def test_sc13_remove_owner_no_changes(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    before = get_changes(cid)

    response = remove_member(
        client,
        users,
        cid,
        "alice"
    )

    assert response.status_code == 403

    assert get_changes(cid) == before


def test_sc14_repeated_removal_no_changes(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    first = remove_member(client, users, cid)

    assert first.status_code == 200

    before = get_changes(cid)

    second = remove_member(client, users, cid)

    assert second.status_code == 404

    assert get_changes(cid) == before


def test_sc15_removed_member_no_future_events(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    response = remove_member(client, users, cid)

    assert response.status_code == 200

    response = add_member(client, users, cid)

    assert response.status_code == 201

    changes = get_changes(
        cid,
        "conversation.member_added"
    )

    assert users["bob"]["id"] not in (
        recipient_ids(changes)
    )

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["charlie"]["id"]
    }


def test_sc16_concurrent_member_addition(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:

        futures = [
            pool.submit(
                add_member,
                client,
                users,
                cid
            )
            for _ in range(2)
        ]

        results = [
            future.result()
            for future in futures
        ]

    codes = sorted(
        response.status_code
        for response in results
    )

    assert codes == [201, 409]

    changes = get_changes(
        cid,
        "conversation.member_added"
    )

    assert len(changes) == 3

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"],
        users["charlie"]["id"]
    }


def test_sc17_concurrent_member_removal(
    client,
    users,
    group_conversation
):

    cid = group_conversation["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:

        futures = [
            pool.submit(
                remove_member,
                client,
                users,
                cid
            )
            for _ in range(2)
        ]

        results = [
            future.result()
            for future in futures
        ]

    codes = sorted(
        response.status_code
        for response in results
    )

    assert codes == [200, 404]

    changes = get_changes(
        cid,
        "conversation.member_removed"
    )

    assert len(changes) == 2

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


def test_sc18_event_metadata(
    users,
    group_conversation
):

    changes = get_changes(
        group_conversation["id"]
    )

    assert len(changes) == 2

    assert all(
        change["message_id"] is None
        for change in changes
    )

    assert all(
        change["created_at"] is not None
        for change in changes
    )

    sequences = [
        change["sequence_id"]
        for change in changes
    ]

    assert sequences == sorted(set(sequences))
