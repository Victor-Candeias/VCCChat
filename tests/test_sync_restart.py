from tests.sync_cursor_helpers import isolated_cursor_sequence

import secrets

from contextlib import contextmanager
from uuid import uuid4

import pytest

from tests.test_realtime_messages import (
    create_conversation,
    headers,
    send_message
)

from tests.test_sync_checkpoint import checkpoint

from tests.test_sync_feed import (
    changes,
    get_page,
    remove_member
)

from tests.test_sync_atomicity import (
    snapshot_database,
    assert_integrity
)

from tests.test_sync_concurrency import (
    event_rows,
    assert_event_recipients,
    assert_sequence_consistency,
    message_payload,
    post_message
)

from tests.test_sync_retention_integration import (
    create_isolated_environment,
    prepare_isolated_database,
    start_isolated_server,
    create_accounts,
    create_private_chat,
    read_state,
    age_events,
    wait_for_cleanup,
    count_events
)


@pytest.fixture
def restartable_server(tmp_path):

    database = tmp_path / "retention_integration.db"

    environment = create_isolated_environment(
        database
    )

    prepare_isolated_database(
        database,
        environment
    )

    generation = 0

    @contextmanager
    def start():

        nonlocal generation

        generation += 1

        logfile = (
            tmp_path
            / f"server-{generation}.log"
        )

        with start_isolated_server(
            database,
            environment,
            logfile
        ) as instance:

            yield instance

        output = logfile.read_text(
            encoding="utf-8",
            errors="replace"
        )

        assert "Application shutdown complete." in output

        assert "Finished server process" in output

    return start, database, environment


def recover_pages(
    client,
    user,
    cursor,
    limit=1
):

    recovered = []

    for _ in range(100):

        page = get_page(
            client,
            user,
            cursor,
            limit=limit
        )

        assert len(page["items"]) <= limit

        recovered.extend(
            page["items"]
        )

        next_cursor = page["next_cursor"]

        if not page["has_more"]:

            return recovered, next_cursor

        assert isolated_cursor_sequence(client, user, next_cursor) > isolated_cursor_sequence(client, user, cursor)

        assert len(page["items"]) == limit

        cursor = next_cursor

    pytest.fail(
        "Pagination did not terminate"
    )


def test_restart_recovers_pending_events(
    restartable_server
):

    start, database, _ = restartable_server

    with start() as (client, _):

        accounts = create_accounts(client)

        conversation = create_private_chat(
            client,
            accounts
        )

        user = accounts["bob"]

        cursor = checkpoint(
            client,
            user
        )

        expected_ids = []

        for _ in range(4):

            message = send_message(
                client,
                accounts["alice"],
                conversation
            )

            expected_ids.append(
                message["id"]
            )

        first = get_page(
            client,
            user,
            cursor,
            limit=1
        )

        assert first["has_more"]

        assert first["items"][0]["message_id"] == (
            expected_ids[0]
        )

        saved_cursor = first["next_cursor"]

        before = snapshot_database(database)

    # First Uvicorn process has stopped.

    with start() as (client, _):

        assert snapshot_database(database) == before

        remaining, final_cursor = recover_pages(
            client,
            user,
            saved_cursor,
            limit=1
        )

        recovered = (
            first["items"] + remaining
        )

        assert [
            item["message_id"]
            for item in recovered
        ] == expected_ids

        assert isolated_cursor_sequence(client, user, final_cursor) == isolated_cursor_sequence(client, user, checkpoint(client, user))

        page = get_page(
            client,
            user,
            final_cursor
        )

        assert page["items"] == []

        assert not page["has_more"]

        assert isolated_cursor_sequence(client, user, page['next_cursor']) == isolated_cursor_sequence(client, user, final_cursor)

        assert_sequence_consistency(database)


def test_restart_preserves_token_and_cursor(
    restartable_server
):

    start, database, _ = restartable_server

    with start() as (client, _):

        accounts = create_accounts(client)

        conversation = create_private_chat(
            client,
            accounts
        )

        user = accounts["bob"]

        cursor = checkpoint(
            client,
            user
        )

        before = read_state(database)

    with start() as (client, _):

        # Reuse the original token without logging in.

        assert isolated_cursor_sequence(client, user, checkpoint(client, user)) == isolated_cursor_sequence(client, user, cursor)

        assert read_state(database) == before

        page = get_page(
            client,
            user,
            cursor
        )

        assert page["items"] == []

        assert isolated_cursor_sequence(client, user, page['next_cursor']) == isolated_cursor_sequence(client, user, cursor)

        message = send_message(
            client,
            accounts["alice"],
            conversation
        )

        page = get_page(
            client,
            user,
            cursor
        )

        assert len(page["items"]) == 1

        assert page["items"][0]["message_id"] == (
            message["id"]
        )

        assert not page["has_more"]

        assert_integrity(database)


def test_restart_sequence_and_idempotency(
    restartable_server
):

    start, database, _ = restartable_server

    with start() as (client, _):

        accounts = create_accounts(client)

        conversation = create_private_chat(
            client,
            accounts
        )

        alice = accounts["alice"]

        bob = accounts["bob"]

        payload = message_payload()

        response = post_message(
            client,
            alice,
            conversation,
            payload
        )

        assert response.status_code == 201

        original_id = response.json()["id"]

        cursor = checkpoint(
            client,
            bob
        )

        previous_last, previous_min = read_state(
            database
        )

        before = snapshot_database(database)

    with start() as (client, _):

        # Retrying the same message must not generate
        # another message or incremental event.

        response = post_message(
            client,
            alice,
            conversation,
            payload
        )

        assert response.status_code in (200, 201)

        assert response.json()["id"] == original_id

        assert snapshot_database(database) == before

        assert read_state(database) == (
            previous_last,
            previous_min
        )

        latest = send_message(
            client,
            alice,
            conversation
        )

        last, minimum = read_state(database)

        assert last > previous_last

        assert minimum == previous_min

        rows = event_rows(
            database,
            previous_last,
            "message.created"
        )

        assert_event_recipients(
            rows,
            [
                alice["user_id"],
                bob["user_id"]
            ]
        )

        assert all(
            row[0] > previous_last
            and row[3] == latest["id"]
            for row in rows
        )

        page = get_page(
            client,
            bob,
            cursor
        )

        assert len(page["items"]) == 1

        assert page["items"][0]["message_id"] == (
            latest["id"]
        )

        assert_sequence_consistency(database)


def test_restart_preserves_retention_boundary(
    restartable_server
):

    start, database, _ = restartable_server

    with start() as (client, _):

        accounts = create_accounts(client)

        conversation = create_private_chat(
            client,
            accounts
        )

        alice = accounts["alice"]

        bob = accounts["bob"]

        old_cursor = checkpoint(
            client,
            bob
        )

        send_message(
            client,
            alice,
            conversation
        )

        boundary_cursor = checkpoint(
            client,
            bob
        )

        boundary, _ = read_state(database)

        age_events(
            database,
            boundary
        )

        wait_for_cleanup(
            database,
            boundary
        )

        assert count_events(database) == 0

        response = changes(
            client,
            bob,
            old_cursor
        )

        assert response.status_code == 410

        recent = send_message(
            client,
            alice,
            conversation
        )

        before = snapshot_database(database)

        previous_state = read_state(database)

    with start() as (client, _):

        assert snapshot_database(database) == before

        assert read_state(database) == previous_state

        assert previous_state[1] == boundary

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

        assert len(page["items"]) == 1

        assert page["items"][0]["message_id"] == (
            recent["id"]
        )

        latest = send_message(
            client,
            alice,
            conversation
        )

        next_page = get_page(
            client,
            bob,
            page["next_cursor"]
        )

        assert len(next_page["items"]) == 1

        assert next_page["items"][0]["message_id"] == (
            latest["id"]
        )

        assert_sequence_consistency(database)


def test_restart_preserves_membership_permissions(
    restartable_server
):

    start, database, _ = restartable_server

    with start() as (client, _):

        accounts = create_accounts(client)

        conversation = create_conversation(
            client,
            accounts["alice"],
            [
                accounts["bob"],
                accounts["charlie"]
            ],
            group=True
        )

        user = accounts["charlie"]

        cursor = checkpoint(
            client,
            user
        )

        send_message(
            client,
            accounts["alice"],
            conversation
        )

        remove_member(
            client,
            accounts,
            conversation
        )

        send_message(
            client,
            accounts["alice"],
            conversation
        )

        before = snapshot_database(database)

    with start() as (client, _):

        assert snapshot_database(database) == before

        items, next_cursor = recover_pages(
            client,
            user,
            cursor
        )

        assert len(items) == 1

        assert items[0]["event_type"] == (
            "conversation.member_removed"
        )

        assert items[0]["subject_user_id"] == (
            user["user_id"]
        )

        response = client.get(
            "/api/v1/sync/conversations",
            headers=headers(user)
        )

        assert response.status_code == 200

        assert response.json()["items"] == []

        response = client.get(
            f"/api/v1/sync/conversations/"
            f"{conversation['id']}/messages",

            headers=headers(user)
        )

        assert response.status_code == 404

        send_message(
            client,
            accounts["alice"],
            conversation
        )

        page = get_page(
            client,
            user,
            next_cursor
        )

        assert page["items"] == []

        assert not page["has_more"]

        assert_sequence_consistency(database)


def test_restart_changed_signing_key(
    restartable_server
):

    start, database, environment = restartable_server

    username = f"restart_{uuid4().hex[:12]}"

    password = f"Test!{uuid4().hex}"

    credentials = {
        "username": username,
        "password": password
    }

    with start() as (client, _):

        response = client.post(
            "/api/v1/auth/register",

            json={
                **credentials,

                "email": f"{username}@example.com",

                "display_name": "Restart Test"
            }
        )

        assert response.status_code == 201

        user_id = response.json()["id"]

        response = client.post(
            "/api/v1/auth/login",
            json=credentials
        )

        assert response.status_code == 200

        user = {
            **response.json(),
            "user_id": user_id
        }

        old_cursor = checkpoint(
            client,
            user
        )

        before = read_state(database)

    previous_key = environment["JWT_SECRET_KEY"]

    environment["JWT_SECRET_KEY"] = (
        secrets.token_urlsafe(48)
    )

    assert environment["JWT_SECRET_KEY"] != previous_key

    with start() as (client, _):

        # The previous access token must be rejected.

        response = client.get(
            "/api/v1/sync/checkpoint",
            headers=headers(user)
        )

        assert response.status_code == 401

        # Authenticate the same user with the new key.

        response = client.post(
            "/api/v1/auth/login",
            json=credentials
        )

        assert response.status_code == 200

        user = {
            **response.json(),
            "user_id": user_id
        }

        # A valid new JWT must not make an old
        # cursor signed with another key valid.

        response = changes(
            client,
            user,
            old_cursor
        )

        assert response.status_code == 400

        new_cursor = checkpoint(
            client,
            user
        )

        assert isolated_cursor_sequence(client, user, new_cursor) == before[0]

        page = get_page(
            client,
            user,
            new_cursor
        )

        assert page["items"] == []

        assert not page["has_more"]

        assert isolated_cursor_sequence(client, user, page['next_cursor']) == isolated_cursor_sequence(client, user, new_cursor)

        assert read_state(database) == before

        assert_integrity(database)
