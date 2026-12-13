from tests.sync_cursor_helpers import isolated_cursor_sequence

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from uuid import uuid4

import pytest

from tests.test_realtime_messages import (
    create_conversation,
    headers,
    send_message
)

from tests.test_sync_checkpoint import checkpoint

from tests.test_sync_feed import get_page

from tests.test_sync_atomicity import (
    connect_database,
    assert_integrity
)

from tests.test_sync_retention_integration import (
    isolated_server,
    create_accounts,
    read_state
)


WORKERS = 4

PREFIX = "/api/v1"


def concurrent_requests(requests):

    barrier = Barrier(len(requests))

    def execute(request):

        barrier.wait(timeout=15)

        return request()

    with ThreadPoolExecutor(
        max_workers=len(requests)
    ) as executor:

        futures = [
            executor.submit(execute, request)
            for request in requests
        ]

        return [
            future.result(timeout=60)
            for future in futures
        ]


def assert_responses(responses, allowed):

    for response in responses:

        assert response.status_code in allowed, (
            response.status_code,
            response.text
        )


def event_rows(
    database,
    after_sequence,
    event_type
):

    with closing(
        connect_database(database)
    ) as connection:

        return connection.execute(
            """
            SELECT
                sequence_id,
                user_id,
                conversation_id,
                message_id,
                subject_user_id
            FROM sync_changes
            WHERE sequence_id > ?
              AND event_type = ?
            ORDER BY sequence_id
            """,
            (
                after_sequence,
                event_type
            )
        ).fetchall()


def assert_event_recipients(
    rows,
    expected_users
):

    assert len(rows) == len(expected_users)

    assert {
        row[1]
        for row in rows
    } == set(expected_users)


def assert_sequence_consistency(database):

    last, minimum = read_state(database)

    with closing(
        connect_database(database)
    ) as connection:

        sequences = [
            row[0]
            for row in connection.execute(
                """
                SELECT sequence_id
                FROM sync_changes
                ORDER BY sequence_id
                """
            ).fetchall()
        ]

    assert minimum <= last

    assert len(sequences) == len(set(sequences))

    assert all(
        minimum < sequence <= last
        for sequence in sequences
    )

    if sequences:

        assert sequences[-1] == last

    assert_integrity(database)


def group_context(
    isolated_server,
    include_charlie=True
):

    client, database = isolated_server

    accounts = create_accounts(client)

    members = [accounts["bob"]]

    if include_charlie:

        members.append(accounts["charlie"])

    conversation = create_conversation(
        client,
        accounts["alice"],
        members,
        group=True
    )

    return client, database, accounts, conversation


def message_payload():

    return {
        "client_message_id": str(uuid4()),
        "message_type": "text",
        "content": "Concurrent test message"
    }


def post_message(
    client,
    user,
    conversation,
    payload
):

    return client.post(
        f"{PREFIX}/conversations/"
        f"{conversation['id']}/messages",

        headers=headers(user),

        json=payload
    )


def acknowledge(
    client,
    user,
    message,
    action
):

    return client.post(
        f"{PREFIX}/messages/"
        f"{message['id']}/{action}",

        headers=headers(user)
    )


def test_concurrent_distinct_messages(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    cursor = checkpoint(
        client,
        accounts["bob"]
    )

    before, _ = read_state(database)

    payloads = [
        message_payload()
        for _ in range(WORKERS)
    ]

    requests = [
        lambda payload=payload: post_message(
            client,
            accounts["alice"],
            conversation,
            payload
        )
        for payload in payloads
    ]

    responses = concurrent_requests(requests)

    assert_responses(
        responses,
        {201}
    )

    message_ids = {
        response.json()["id"]
        for response in responses
    }

    assert len(message_ids) == WORKERS

    rows = event_rows(
        database,
        before,
        "message.created"
    )

    expected_users = [
        user["user_id"]
        for user in accounts.values()
    ]

    assert len(rows) == WORKERS * len(expected_users)

    for message_id in message_ids:

        assert_event_recipients(
            [
                row for row in rows
                if row[3] == message_id
            ],
            expected_users
        )

    recovered = []

    for index in range(WORKERS):

        page = get_page(
            client,
            accounts["bob"],
            cursor,
            limit=1
        )

        assert len(page["items"]) == 1

        assert page["has_more"] is (
            index < WORKERS - 1
        )

        assert isolated_cursor_sequence(client, accounts['bob'], page['next_cursor']) > isolated_cursor_sequence(client, accounts['bob'], cursor)

        recovered.extend(
            page["items"]
        )

        cursor = page["next_cursor"]

    assert len(recovered) == WORKERS

    assert {
        item["message_id"]
        for item in recovered
    } == message_ids

    expected_order = [
        row[3]
        for row in rows
        if row[1] == accounts["bob"]["user_id"]
    ]

    assert [
        item["message_id"]
        for item in recovered
    ] == expected_order

    assert isolated_cursor_sequence(client, accounts['bob'], cursor) == isolated_cursor_sequence(client, accounts['bob'], checkpoint(client, accounts['bob']))

    final_page = get_page(
        client,
        accounts["bob"],
        cursor,
        limit=1
    )

    assert final_page["items"] == []

    assert final_page["has_more"] is False

    assert isolated_cursor_sequence(client, accounts['bob'], final_page['next_cursor']) == isolated_cursor_sequence(client, accounts['bob'], cursor)

    assert_sequence_consistency(database)


def test_concurrent_duplicate_message(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    before, _ = read_state(database)

    payload = message_payload()

    def request():

        return post_message(
            client,
            accounts["alice"],
            conversation,
            payload
        )

    responses = concurrent_requests(
        [request] * WORKERS
    )

    assert_responses(
        responses,
        {200, 201}
    )

    ids = {
        response.json()["id"]
        for response in responses
    }

    assert len(ids) == 1

    with closing(
        connect_database(database)
    ) as connection:

        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM messages
            WHERE sender_id = ?
              AND client_message_id = ?
            """,
            (
                accounts["alice"]["user_id"],
                payload["client_message_id"]
            )
        ).fetchone()[0]

    assert count == 1

    rows = event_rows(
        database,
        before,
        "message.created"
    )

    assert_event_recipients(
        rows,
        [
            user["user_id"]
            for user in accounts.values()
        ]
    )

    assert {row[3] for row in rows} == ids

    assert_sequence_consistency(database)


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_concurrent_duplicate_status(
    isolated_server,
    action
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    message = send_message(
        client,
        accounts["alice"],
        conversation
    )

    if action == "read":

        response = acknowledge(
            client,
            accounts["bob"],
            message,
            "delivered"
        )

        assert response.status_code == 200

    before, _ = read_state(database)

    def request():

        return acknowledge(
            client,
            accounts["bob"],
            message,
            action
        )

    responses = concurrent_requests(
        [request] * WORKERS
    )

    assert_responses(
        responses,
        {200}
    )

    statuses = [
        response.json()
        for response in responses
    ]

    assert len({
        status["id"]
        for status in statuses
    }) == 1

    assert len({
        status[f"{action}_at"]
        for status in statuses
    }) == 1

    assert statuses[0][f"{action}_at"] is not None

    rows = event_rows(
        database,
        before,
        f"message.{action}"
    )

    assert_event_recipients(
        rows,
        [
            accounts["alice"]["user_id"],
            accounts["bob"]["user_id"]
        ]
    )

    assert all(
        row[3] == message["id"]
        and row[4] == accounts["bob"]["user_id"]
        for row in rows
    )

    assert_sequence_consistency(database)


def test_concurrent_delivery_and_read(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    message = send_message(
        client,
        accounts["alice"],
        conversation
    )

    before, _ = read_state(database)

    requests = [
        lambda action=action: acknowledge(
            client,
            accounts["bob"],
            message,
            action
        )
        for action in (
            "delivered",
            "read",
            "delivered",
            "read"
        )
    ]

    responses = concurrent_requests(requests)

    assert_responses(
        responses,
        {200}
    )

    expected_users = [
        accounts["alice"]["user_id"],
        accounts["bob"]["user_id"]
    ]

    for action in ("delivered", "read"):

        rows = event_rows(
            database,
            before,
            f"message.{action}"
        )

        assert_event_recipients(
            rows,
            expected_users
        )

        assert all(
            row[3] == message["id"]
            and row[4] == accounts["bob"]["user_id"]
            for row in rows
        )

    with closing(
        connect_database(database)
    ) as connection:

        rows = connection.execute(
            """
            SELECT delivered_at, read_at
            FROM message_status
            WHERE message_id = ?
              AND user_id = ?
            """,
            (
                message["id"],
                accounts["bob"]["user_id"]
            )
        ).fetchall()

    assert len(rows) == 1

    assert rows[0][0] is not None

    assert rows[0][1] is not None

    assert_sequence_consistency(database)


def test_concurrent_duplicate_delete(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    message = send_message(
        client,
        accounts["alice"],
        conversation
    )

    before, _ = read_state(database)

    def request():

        return client.delete(
            f"{PREFIX}/messages/{message['id']}",

            headers=headers(accounts["alice"])
        )

    responses = concurrent_requests(
        [request] * WORKERS
    )

    assert_responses(
        responses,
        {200}
    )

    rows = event_rows(
        database,
        before,
        "message.deleted"
    )

    assert_event_recipients(
        rows,
        [
            user["user_id"]
            for user in accounts.values()
        ]
    )

    assert all(
        row[3] == message["id"]
        for row in rows
    )

    with closing(
        connect_database(database)
    ) as connection:

        deleted_at = connection.execute(
            """
            SELECT deleted_at
            FROM messages
            WHERE id = ?
            """,
            (message["id"],)
        ).fetchone()[0]

    assert deleted_at is not None

    assert_sequence_consistency(database)


def test_concurrent_add_member(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(
            isolated_server,
            include_charlie=False
        )
    )

    before, _ = read_state(database)

    def request():

        return client.post(
            f"{PREFIX}/conversations/"
            f"{conversation['id']}/members",

            headers=headers(accounts["alice"]),

            json={
                "user_id": accounts["charlie"]["user_id"]
            }
        )

    responses = concurrent_requests(
        [request] * WORKERS
    )

    assert_responses(
        responses,
        {201, 409}
    )

    assert sum(
        response.status_code == 201
        for response in responses
    ) == 1

    rows = event_rows(
        database,
        before,
        "conversation.member_added"
    )

    assert_event_recipients(
        rows,
        [
            user["user_id"]
            for user in accounts.values()
        ]
    )

    assert all(
        row[4] == accounts["charlie"]["user_id"]
        for row in rows
    )

    with closing(
        connect_database(database)
    ) as connection:

        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM conversation_members
            WHERE conversation_id = ?
              AND user_id = ?
            """,
            (
                conversation["id"],
                accounts["charlie"]["user_id"]
            )
        ).fetchone()[0]

    assert count == 1

    assert_sequence_consistency(database)


def test_concurrent_remove_member(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    before, _ = read_state(database)

    def request():

        return client.delete(
            f"{PREFIX}/conversations/"
            f"{conversation['id']}/members/"
            f"{accounts['charlie']['user_id']}",

            headers=headers(accounts["alice"])
        )

    responses = concurrent_requests(
        [request] * WORKERS
    )

    assert_responses(
        responses,
        {200, 404}
    )

    assert sum(
        response.status_code == 200
        for response in responses
    ) == 1

    rows = event_rows(
        database,
        before,
        "conversation.member_removed"
    )

    assert_event_recipients(
        rows,
        [
            user["user_id"]
            for user in accounts.values()
        ]
    )

    assert all(
        row[4] == accounts["charlie"]["user_id"]
        for row in rows
    )

    with closing(
        connect_database(database)
    ) as connection:

        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM conversation_members
            WHERE conversation_id = ?
              AND user_id = ?
            """,
            (
                conversation["id"],
                accounts["charlie"]["user_id"]
            )
        ).fetchone()[0]

    assert count == 0

    assert_sequence_consistency(database)
