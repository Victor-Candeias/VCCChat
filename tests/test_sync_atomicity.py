from tests.sync_cursor_helpers import isolated_cursor_sequence

import sqlite3

from contextlib import closing, contextmanager
from uuid import uuid4

import pytest

from tests.test_realtime_messages import (
    create_conversation,
    headers,
    send_message
)

from tests.test_sync_checkpoint import (
    checkpoint
)

from tests.test_sync_feed import (
    get_page
)

from tests.test_sync_retention_integration import (
    isolated_server,
    create_accounts,
    read_state
)


TABLES = (
    "conversations",
    "conversation_members",
    "messages",
    "message_status",
    "sync_changes",
    "sync_state",
    "sqlite_sequence"
)


OPERATIONS = {
    "conversation_created": "conversation.created",
    "member_added": "conversation.member_added",
    "member_removed": "conversation.member_removed",
    "message_created": "message.created",
    "message_delivered": "message.delivered",
    "message_read": "message.read",
    "message_deleted": "message.deleted"
}


def connect_database(database):

    assert database.name == "retention_integration.db"

    assert database.is_file()

    connection = sqlite3.connect(
        database.as_uri() + "?mode=rw",
        uri=True,
        timeout=10
    )

    connection.execute(
        "PRAGMA foreign_keys=ON"
    )

    return connection


def snapshot_database(database):

    with closing(
        connect_database(database)
    ) as connection:

        connection.execute("BEGIN")

        result = {}

        for table in TABLES:

            result[table] = connection.execute(
                f'SELECT * FROM "{table}" ORDER BY rowid'
            ).fetchall()

        connection.rollback()

        return result


@contextmanager
def inject_failure(
    database,
    event_type=None,
    fail_state=False
):

    trigger_name = "test_sync_injected_failure"

    if fail_state:

        statement = f"""
            CREATE TRIGGER {trigger_name}
            BEFORE UPDATE OF last_sequence_id
            ON sync_state
            WHEN NEW.last_sequence_id > OLD.last_sequence_id
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Injected sync state failure'
                );
            END;
        """

    else:

        assert event_type in OPERATIONS.values()

        statement = f"""
            CREATE TRIGGER {trigger_name}
            AFTER INSERT ON sync_changes
            WHEN NEW.event_type = '{event_type}'
            BEGIN
                SELECT RAISE(
                    ABORT,
                    'Injected sync event failure'
                );
            END;
        """

    with closing(
        connect_database(database)
    ) as connection:

        with connection:

            connection.execute(statement)

    try:

        yield

    finally:

        with closing(
            connect_database(database)
        ) as connection:

            with connection:

                connection.execute(
                    f"DROP TRIGGER IF EXISTS {trigger_name}"
                )


def prepare_operation(
    client,
    accounts,
    operation
):

    alice = accounts["alice"]

    bob = accounts["bob"]

    charlie = accounts["charlie"]

    prefix = "/api/v1"

    if operation == "conversation_created":

        payload = {
            "type": "group",
            "name": f"Atomicity {uuid4().hex[:8]}",
            "member_ids": [
                bob["user_id"],
                charlie["user_id"]
            ]
        }

        def request():

            return client.post(
                f"{prefix}/conversations",
                headers=headers(alice),
                json=payload
            )

        return request, 201

    members = [bob]

    if operation != "member_added":

        members.append(charlie)

    conversation = create_conversation(
        client,
        alice,
        members,
        group=True
    )

    conversation_id = conversation["id"]

    if operation == "member_added":

        def request():

            return client.post(
                f"{prefix}/conversations/"
                f"{conversation_id}/members",
                headers=headers(alice),
                json={
                    "user_id": charlie["user_id"]
                }
            )

        return request, 201

    if operation == "member_removed":

        def request():

            return client.delete(
                f"{prefix}/conversations/"
                f"{conversation_id}/members/"
                f"{charlie['user_id']}",
                headers=headers(alice)
            )

        return request, 200

    if operation == "message_created":

        payload = {
            "client_message_id": str(uuid4()),
            "message_type": "text",
            "content": "Atomicity test message"
        }

        def request():

            return client.post(
                f"{prefix}/conversations/"
                f"{conversation_id}/messages",
                headers=headers(alice),
                json=payload
            )

        return request, 201

    message = send_message(
        client,
        alice,
        conversation
    )

    message_id = message["id"]

    if operation == "message_read":

        response = client.post(
            f"{prefix}/messages/"
            f"{message_id}/delivered",
            headers=headers(bob)
        )

        assert response.status_code == 200

    if operation in (
        "message_delivered",
        "message_read"
    ):

        action = (
            "delivered"
            if operation == "message_delivered"
            else "read"
        )

        def request():

            return client.post(
                f"{prefix}/messages/"
                f"{message_id}/{action}",
                headers=headers(bob)
            )

        return request, 200

    if operation == "message_deleted":

        def request():

            return client.delete(
                f"{prefix}/messages/{message_id}",
                headers=headers(alice)
            )

        return request, 200

    raise AssertionError(
        f"Unsupported operation: {operation}"
    )


def assert_integrity(database):

    with closing(
        connect_database(database)
    ) as connection:

        assert connection.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

        assert connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall() == []


@pytest.mark.parametrize(
    "operation",
    list(OPERATIONS)
)
def test_sync_operation_rollback(
    isolated_server,
    operation
):

    client, database = isolated_server

    accounts = create_accounts(client)

    request, expected_status = prepare_operation(
        client,
        accounts,
        operation
    )

    user = accounts["alice"]

    cursor = checkpoint(
        client,
        user
    )

    before = snapshot_database(database)

    before_sequence, _ = read_state(
        database
    )

    with inject_failure(
        database,
        event_type=OPERATIONS[operation]
    ):

        response = request()

        assert response.status_code in (
            409,
            500
        ), response.text

        after = snapshot_database(database)

        assert after == before, (
            f"Partial transaction detected: "
            f"{operation}"
        )

        page = get_page(
            client,
            user,
            cursor
        )

        assert page["items"] == []

        assert isolated_cursor_sequence(client, user, page['next_cursor']) == isolated_cursor_sequence(client, user, cursor)

    response = request()

    assert response.status_code == (
        expected_status
    ), response.text

    after_sequence, _ = read_state(
        database
    )

    assert after_sequence > before_sequence

    page = get_page(
        client,
        user,
        cursor
    )

    assert any(
        item["event_type"] == OPERATIONS[operation]
        for item in page["items"]
    )

    assert_integrity(database)


def test_sync_state_update_failure_rolls_back(
    isolated_server
):

    client, database = isolated_server

    accounts = create_accounts(client)

    request, expected_status = prepare_operation(
        client,
        accounts,
        "message_created"
    )

    user = accounts["bob"]

    cursor = checkpoint(
        client,
        user
    )

    before = snapshot_database(database)

    before_state = read_state(database)

    with inject_failure(
        database,
        fail_state=True
    ):

        response = request()

        assert response.status_code in (
            409,
            500
        ), response.text

        assert snapshot_database(database) == before

        assert read_state(database) == before_state

        page = get_page(
            client,
            user,
            cursor
        )

        assert page["items"] == []

        assert isolated_cursor_sequence(client, user, page['next_cursor']) == isolated_cursor_sequence(client, user, cursor)

    response = request()

    assert response.status_code == (
        expected_status
    ), response.text

    message = response.json()

    page = get_page(
        client,
        user,
        cursor
    )

    assert len(page["items"]) == 1

    assert page["items"][0]["event_type"] == (
        "message.created"
    )

    assert page["items"][0]["message_id"] == (
        message["id"]
    )

    assert_integrity(database)
