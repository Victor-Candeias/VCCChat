from tests.sync_cursor_helpers import isolated_cursor_sequence

import time

from contextlib import closing, contextmanager

import pytest

from tests.test_realtime_messages import (
    send_message
)

from tests.test_sync_checkpoint import (
    checkpoint
)

from tests.test_sync_feed import (
    changes,
    get_page
)

from tests.test_sync_atomicity import (
    connect_database,
    snapshot_database,
    assert_integrity
)

from tests.test_sync_concurrency import (
    concurrent_requests,
    group_context,
    message_payload,
    post_message,
    event_rows,
    assert_event_recipients,
    assert_sequence_consistency
)

from tests.test_sync_retention_integration import (
    isolated_server,
    read_state,
    age_events,
    wait_for_cleanup,
    count_events
)


def assert_no_expired_events(
    database,
    boundary
):

    with closing(
        connect_database(database)
    ) as connection:

        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM sync_changes
            WHERE sequence_id <= ?
            """,
            (boundary,)
        ).fetchone()[0]

    assert count == 0


def test_retention_concurrent_message_creation(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    alice = accounts["alice"]

    bob = accounts["bob"]

    old_messages = []

    for _ in range(3):

        message = send_message(
            client,
            alice,
            conversation
        )

        old_messages.append(message["id"])

    cursor = checkpoint(
        client,
        bob
    )

    boundary, _ = read_state(database)

    def cleanup():

        age_events(
            database,
            boundary
        )

        return wait_for_cleanup(
            database,
            boundary
        )

    payloads = [
        message_payload()
        for _ in range(3)
    ]

    requests = [cleanup]

    requests.extend(
        lambda payload=payload: post_message(
            client,
            alice,
            conversation,
            payload
        )
        for payload in payloads
    )

    results = concurrent_requests(
        requests
    )

    _, minimum = results[0]

    assert minimum == boundary

    responses = results[1:]

    assert len(responses) == 3

    for response in responses:

        assert response.status_code == 201, (
            response.text
        )

    new_message_ids = {
        response.json()["id"]
        for response in responses
    }

    assert len(new_message_ids) == 3

    last, minimum = read_state(
        database
    )

    assert minimum == boundary

    assert last > boundary

    assert_no_expired_events(
        database,
        boundary
    )

    rows = event_rows(
        database,
        boundary,
        "message.created"
    )

    expected_users = [
        user["user_id"]
        for user in accounts.values()
    ]

    assert len(rows) == (
        len(new_message_ids)
        * len(expected_users)
    )

    assert count_events(database) == len(rows)

    for message_id in new_message_ids:

        assert_event_recipients(
            [
                row for row in rows
                if row[3] == message_id
            ],
            expected_users
        )

    page = get_page(
        client,
        bob,
        cursor
    )

    assert len(page["items"]) == 3

    expected_order = [
        row[3]
        for row in rows
        if row[1] == bob["user_id"]
    ]

    assert [
        item["message_id"]
        for item in page["items"]
    ] == expected_order

    assert {
        item["message_id"]
        for item in page["items"]
    } == new_message_ids

    assert not page["has_more"]

    assert isolated_cursor_sequence(client, bob, page['next_cursor']) == isolated_cursor_sequence(client, bob, checkpoint(client, bob))

    # Retention must not delete original messages.

    with closing(
        connect_database(database)
    ) as connection:

        stored_ids = {
            row[0]
            for row in connection.execute(
                """
                SELECT id
                FROM messages
                WHERE conversation_id = ?
                """,
                (conversation["id"],)
            ).fetchall()
        }

    assert stored_ids == (
        set(old_messages)
        | new_message_ids
    )

    assert_sequence_consistency(
        database
    )


def test_retention_concurrent_cursor_reads(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    alice = accounts["alice"]

    bob = accounts["bob"]

    old_cursor = checkpoint(
        client,
        bob
    )

    expected_ids = []

    for _ in range(3):

        message = send_message(
            client,
            alice,
            conversation
        )

        expected_ids.append(
            message["id"]
        )

    boundary, _ = read_state(database)

    boundary_cursor = checkpoint(
        client,
        bob
    )

    initial_page = get_page(
        client,
        bob,
        old_cursor,
        limit=100
    )

    assert [
        item["message_id"]
        for item in initial_page["items"]
    ] == expected_ids

    assert not initial_page["has_more"]

    assert isolated_cursor_sequence(client, bob, initial_page['next_cursor']) == isolated_cursor_sequence(client, bob, boundary_cursor)

    def cleanup():

        age_events(
            database,
            boundary
        )

        return wait_for_cleanup(
            database,
            boundary
        )

    def read_until_expired():

        deadline = time.monotonic() + 30

        while time.monotonic() < deadline:

            response = changes(
                client,
                bob,
                old_cursor,
                limit=100
            )

            if response.status_code == 410:

                return True

            assert response.status_code == 200, (
                response.text
            )

            page = response.json()

            assert [
                item["message_id"]
                for item in page["items"]
            ] == expected_ids

            assert all(
                item["event_type"]
                == "message.created"
                for item in page["items"]
            )

            assert not page["has_more"]

            assert isolated_cursor_sequence(client, bob, page['next_cursor']) == isolated_cursor_sequence(client, bob, boundary_cursor)

            time.sleep(0.1)

        pytest.fail(
            "Cursor did not expire after retention"
        )

    results = concurrent_requests(
        [
            cleanup,
            read_until_expired
        ]
    )

    assert results[1] is True

    assert read_state(database) == (
        boundary,
        boundary
    )

    assert count_events(database) == 0

    response = changes(
        client,
        bob,
        old_cursor
    )

    assert response.status_code == 410

    page = get_page(
        client,
        bob,
        boundary_cursor
    )

    assert page["items"] == []

    assert not page["has_more"]

    assert isolated_cursor_sequence(client, bob, page['next_cursor']) == isolated_cursor_sequence(client, bob, boundary_cursor)

    assert_sequence_consistency(
        database
    )


@contextmanager
def inject_retention_failure(database):

    trigger = "test_retention_boundary_failure"

    with closing(
        connect_database(database)
    ) as connection:

        with connection:

            connection.execute(
                f"""
                CREATE TRIGGER {trigger}
                BEFORE UPDATE OF min_valid_sequence_id
                ON sync_state
                WHEN NEW.min_valid_sequence_id
                     > OLD.min_valid_sequence_id
                BEGIN
                    SELECT RAISE(
                        ABORT,
                        'Injected retention boundary failure'
                    );
                END;
                """
            )

    try:

        yield

    finally:

        with closing(
            connect_database(database)
        ) as connection:

            with connection:

                connection.execute(
                    f"DROP TRIGGER IF EXISTS {trigger}"
                )


def wait_for_worker_failure(database):

    logfile = database.parent / "server.log"

    deadline = time.monotonic() + 30

    while time.monotonic() < deadline:

        if logfile.is_file():

            output = logfile.read_text(
                encoding="utf-8",
                errors="replace"
            )

            if (
                "Sync retention cleanup failed" in output
                and
                "Injected retention boundary failure"
                in output
            ):

                return

        time.sleep(0.1)

    pytest.fail(
        "Expected retention worker failure "
        "was not detected"
    )


def test_retention_worker_atomic_failure_recovery(
    isolated_server
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    alice = accounts["alice"]

    bob = accounts["bob"]

    cursor = checkpoint(
        client,
        bob
    )

    messages = []

    for _ in range(3):

        message = send_message(
            client,
            alice,
            conversation
        )

        messages.append(message["id"])

    boundary, previous_min = read_state(
        database
    )

    boundary_cursor = checkpoint(
        client,
        bob
    )

    with inject_retention_failure(database):

        age_events(
            database,
            boundary
        )

        before = snapshot_database(
            database
        )

        wait_for_worker_failure(
            database
        )

        after = snapshot_database(
            database
        )

        # Both event deletion and state update
        # must have been rolled back.

        assert after == before

        assert read_state(database) == (
            boundary,
            previous_min
        )

        page = get_page(
            client,
            bob,
            cursor
        )

        assert [
            item["message_id"]
            for item in page["items"]
        ] == messages

        assert not page["has_more"]

        response = client.get(
            "/api/v1/health/database"
        )

        assert response.status_code == 200

        assert_integrity(database)

    # Removing the trigger must allow the next
    # automatic cleanup cycle to succeed.

    wait_for_cleanup(
        database,
        boundary
    )

    assert read_state(database) == (
        boundary,
        boundary
    )

    assert count_events(database) == 0

    response = changes(
        client,
        bob,
        cursor
    )

    assert response.status_code == 410

    latest = send_message(
        client,
        alice,
        conversation
    )

    page = get_page(
        client,
        bob,
        boundary_cursor
    )

    assert len(page["items"]) == 1

    assert page["items"][0]["message_id"] == (
        latest["id"]
    )

    assert not page["has_more"]

    assert_sequence_consistency(
        database
    )
