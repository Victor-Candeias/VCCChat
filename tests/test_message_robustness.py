import os
import sqlite3

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from tests.test_conversations import (
    client,
    users,
    private_conversation,
    group_conversation
)

from tests.test_messages import (
    message_payload,
    message_url,
    send_test_message,
    status_url,
    get_statuses
)


PREFIX = "/api/v1"

MAX_WORKERS = 4


def run_parallel(operation, count=4):

    if not 1 <= count <= MAX_WORKERS:
        raise ValueError("Invalid worker count")

    barrier = Barrier(count, timeout=30)

    def execute(index):
        barrier.wait()
        return operation(index)

    with ThreadPoolExecutor(
        max_workers=count
    ) as executor:

        return list(
            executor.map(
                execute,
                range(count)
            )
        )


def get_test_database():

    database = Path(
        os.environ["VCCCHAT_DATABASE_PATH"]
    ).resolve()

    production = (
        Path(__file__).resolve().parents[1]
        / "Server/data/vccchat.db"
    ).resolve()

    assert database != production
    assert database.is_file()
    assert database.name == "vccchat_test.db"
    assert database.parent.name.startswith(
        "vccchat-tests."
    )

    return database


def query_database(statement, parameters=()):

    database = get_test_database()

    with sqlite3.connect(
        database.as_uri() + "?mode=ro",
        uri=True
    ) as connection:

        return connection.execute(
            statement,
            parameters
        ).fetchall()


def test_m56_parallel_different_messages(
    client, users, group_conversation
):

    payloads = [
        message_payload(f"Parallel message {index}")
        for index in range(4)
    ]

    headers = users["alice"]["headers"]

    url = message_url(group_conversation)

    responses = run_parallel(
        lambda index: client.post(
            url,
            headers=headers,
            json=payloads[index]
        )
    )

    assert all(
        response.status_code == 201
        for response in responses
    ), [
        (r.status_code, r.text)
        for r in responses
    ]

    ids = {
        response.json()["id"]
        for response in responses
    }

    assert len(ids) == 4

    rows = query_database(
        """
        SELECT COUNT(*)
        FROM messages
        WHERE conversation_id = ?
        """,
        (group_conversation["id"],)
    )

    assert rows[0][0] == 4


def test_m57_parallel_duplicate_message(
    client, users, group_conversation
):

    payload = message_payload(
        "Concurrent duplicate message"
    )

    headers = users["alice"]["headers"]

    url = message_url(group_conversation)

    responses = run_parallel(
        lambda index: client.post(
            url,
            headers=headers,
            json=payload
        )
    )

    codes = sorted(
        response.status_code
        for response in responses
    )

    assert codes == [200, 200, 200, 201], [
        (r.status_code, r.text)
        for r in responses
    ]

    ids = {
        response.json()["id"]
        for response in responses
    }

    assert len(ids) == 1

    rows = query_database(
        """
        SELECT COUNT(*)
        FROM messages
        WHERE sender_id = ?
          AND client_message_id = ?
        """,
        (
            users["alice"]["id"],
            payload["client_message_id"]
        )
    )

    assert rows[0][0] == 1

    statuses = get_statuses(
        client,
        users["alice"],
        responses[0].json()
    )

    assert len(statuses) == 1


def test_m58_parallel_conflicting_messages(
    client, users, group_conversation
):

    payload = message_payload()

    headers = users["alice"]["headers"]

    url = message_url(group_conversation)

    payloads = [
        {
            **payload,
            "content": f"Different content {index}"
        }
        for index in range(4)
    ]

    responses = run_parallel(
        lambda index: client.post(
            url,
            headers=headers,
            json=payloads[index]
        )
    )

    codes = sorted(
        response.status_code
        for response in responses
    )

    assert codes == [201, 409, 409, 409], [
        (r.status_code, r.text)
        for r in responses
    ]

    rows = query_database(
        """
        SELECT COUNT(*)
        FROM messages
        WHERE sender_id = ?
          AND client_message_id = ?
        """,
        (
            users["alice"]["id"],
            payload["client_message_id"]
        )
    )

    assert rows[0][0] == 1


def test_m59_parallel_delivery(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    responses = run_parallel(
        lambda index: client.post(
            status_url(message, "delivered"),
            headers=users["bob"]["headers"]
        )
    )

    assert all(
        response.status_code == 200
        for response in responses
    ), [
        (r.status_code, r.text)
        for r in responses
    ]

    data = [
        response.json()
        for response in responses
    ]

    assert all(
        item["status"] == "delivered"
        for item in data
    )

    assert all(
        item["delivered_at"] is not None
        for item in data
    )

    assert len({
        item["delivered_at"]
        for item in data
    }) == 1

    stored = get_statuses(
        client,
        users["alice"],
        message
    )

    assert stored[0] == data[0]


def test_m60_parallel_read(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    responses = run_parallel(
        lambda index: client.post(
            status_url(message, "read"),
            headers=users["bob"]["headers"]
        )
    )

    assert all(
        response.status_code == 200
        for response in responses
    ), [
        (r.status_code, r.text)
        for r in responses
    ]

    data = [
        response.json()
        for response in responses
    ]

    assert all(
        item["status"] == "read"
        for item in data
    )

    assert all(
        item["read_at"] is not None
        for item in data
    )

    assert len({
        item["read_at"]
        for item in data
    }) == 1

    assert len({
        item["delivered_at"]
        for item in data
    }) == 1

    stored = get_statuses(
        client,
        users["alice"],
        message
    )

    assert stored[0] == data[0]


def test_m61_parallel_delivery_and_read(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    actions = [
        "delivered",
        "read",
        "delivered",
        "read"
    ]

    responses = run_parallel(
        lambda index: client.post(
            status_url(
                message,
                actions[index]
            ),
            headers=users["bob"]["headers"]
        )
    )

    assert all(
        response.status_code == 200
        for response in responses
    ), [
        (r.status_code, r.text)
        for r in responses
    ]

    statuses = get_statuses(
        client,
        users["alice"],
        message
    )

    assert len(statuses) == 1

    status = statuses[0]

    assert status["status"] == "read"
    assert status["delivered_at"] is not None
    assert status["read_at"] is not None

    assert (
        status["delivered_at"]
        <= status["read_at"]
    )

    assert all(
        response.json()["delivered_at"]
        == status["delivered_at"]
        for response in responses
    )


def test_m62_parallel_delete(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    url = f"{PREFIX}/messages/{message['id']}"

    responses = run_parallel(
        lambda index: client.delete(
            url,
            headers=users["alice"]["headers"]
        )
    )

    assert all(
        response.status_code == 200
        for response in responses
    ), [
        (r.status_code, r.text)
        for r in responses
    ]

    data = [
        response.json()
        for response in responses
    ]

    assert all(
        item["content"] is None
        for item in data
    )

    assert all(
        item["deleted_at"] is not None
        for item in data
    )

    assert len({
        item["deleted_at"]
        for item in data
    }) == 1

    rows = query_database(
        """
        SELECT COUNT(*)
        FROM messages
        WHERE id = ?
          AND deleted_at IS NOT NULL
        """,
        (message["id"],)
    )

    assert rows[0][0] == 1


def test_m63_pagination_equal_timestamps(
    client, users, group_conversation
):

    messages = [
        send_test_message(
            client,
            users["alice"],
            group_conversation,
            f"Equal timestamp {index}"
        )
        for index in range(7)
    ]

    database = get_test_database()

    timestamp = "2026-01-01 12:00:00.000000"

    with sqlite3.connect(
        database,
        timeout=10
    ) as connection:

        connection.execute(
            """
            UPDATE messages
            SET created_at = ?
            WHERE conversation_id = ?
            """,
            (
                timestamp,
                group_conversation["id"]
            )
        )

        connection.commit()

    expected_ids = sorted(
        [message["id"] for message in messages],
        reverse=True
    )

    received_ids = []

    cursor = None

    for page in range(3):

        params = {"limit": 3}

        if cursor is not None:
            params["cursor"] = cursor

        response = client.get(
            message_url(group_conversation),
            headers=users["alice"]["headers"],
            params=params
        )

        assert response.status_code == 200, response.text

        data = response.json()

        received_ids.extend([
            item["id"]
            for item in data["items"]
        ])

        cursor = data["next_cursor"]

        if page < 2:
            assert data["has_more"] is True
            assert cursor is not None
        else:
            assert data["has_more"] is False
            assert cursor is None

    assert received_ids == expected_ids

    assert len(received_ids) == 7

    assert len(set(received_ids)) == 7


def test_m64_recipient_status_persistence(
    client, users, group_conversation
):

    response = client.post(
        f"{PREFIX}/conversations/"
        f"{group_conversation['id']}/members",
        headers=users["alice"]["headers"],
        json={
            "user_id": users["charlie"]["id"]
        }
    )

    assert response.status_code == 201, response.text

    payload = message_payload(
        "Recipient persistence"
    )

    responses = run_parallel(
        lambda index: client.post(
            message_url(group_conversation),
            headers=users["alice"]["headers"],
            json=payload
        )
    )

    assert sorted([
        response.status_code
        for response in responses
    ]) == [200, 200, 200, 201]

    message = responses[0].json()

    rows = query_database(
        """
        SELECT user_id,
               delivered_at,
               read_at
        FROM message_status
        WHERE message_id = ?
        """,
        (message["id"],)
    )

    assert len(rows) == 2

    assert {
        row[0] for row in rows
    } == {
        users["bob"]["id"],
        users["charlie"]["id"]
    }

    assert all(
        row[1] is None
        and row[2] is None
        for row in rows
    )


def test_m65_database_integrity():

    rows = query_database(
        "PRAGMA integrity_check;"
    )

    assert rows == [("ok",)]

    rows = query_database(
        "PRAGMA foreign_key_check;"
    )

    assert rows == []

    rows = query_database(
        """
        SELECT sender_id,
               client_message_id,
               COUNT(*)
        FROM messages
        GROUP BY sender_id, client_message_id
        HAVING COUNT(*) > 1
        """
    )

    assert rows == []

    rows = query_database(
        """
        SELECT message_id,
               user_id,
               COUNT(*)
        FROM message_status
        GROUP BY message_id, user_id
        HAVING COUNT(*) > 1
        """
    )

    assert rows == []
