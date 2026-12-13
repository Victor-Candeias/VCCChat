from contextlib import closing

import pytest

from tests.test_websocket_auth import (
    create_identity
)

from tests.test_realtime_messages import (
    headers
)

from tests.test_sync_atomicity import (
    connect_database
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
    read_state
)


def add_member_request(
    client,
    actor,
    conversation,
    target
):

    return client.post(
        f"/api/v1/conversations/{conversation['id']}/members",
        headers=headers(actor),
        json={
            "user_id": target["user_id"]
        }
    )


def remove_member_request(
    client,
    actor,
    conversation,
    target
):

    return client.delete(
        f"/api/v1/conversations/{conversation['id']}"
        f"/members/{target['user_id']}",
        headers=headers(actor)
    )


def membership_ids(database, conversation):

    with closing(
        connect_database(database)
    ) as connection:

        rows = connection.execute(
            """
            SELECT user_id
            FROM conversation_members
            WHERE conversation_id = ?
            """,
            (conversation["id"],)
        ).fetchall()

    return {row[0] for row in rows}


def message_ids_for_payload(
    database,
    sender,
    payload
):

    with closing(
        connect_database(database)
    ) as connection:

        rows = connection.execute(
            """
            SELECT id
            FROM messages
            WHERE sender_id = ?
              AND client_message_id = ?
            """,
            (
                sender["user_id"],
                payload["client_message_id"]
            )
        ).fetchall()

    return [row[0] for row in rows]


def assert_message_status_recipients(
    database,
    message_id,
    expected
):

    with closing(
        connect_database(database)
    ) as connection:

        rows = connection.execute(
            """
            SELECT user_id
            FROM message_status
            WHERE message_id = ?
            """,
            (message_id,)
        ).fetchall()

    assert len(rows) == len(expected)

    assert {row[0] for row in rows} == set(expected)


def assert_order(first, second):

    assert first

    assert second

    assert max(row[0] for row in first) < min(
        row[0] for row in second
    )


def happens_before(first, second):

    assert first

    assert second

    if min(row[0] for row in first) < min(
        row[0] for row in second
    ):

        assert_order(first, second)

        return True

    assert_order(second, first)

    return False


@pytest.mark.parametrize(
    "operation",
    [
        "remove_sender",
        "remove_recipient",
        "add_recipient"
    ]
)
def test_send_while_membership_changes(
    isolated_server,
    operation
):

    client, database, accounts, conversation = (
        group_context(
            isolated_server,
            include_charlie=(
                operation != "add_recipient"
            )
        )
    )

    alice = accounts["alice"]
    bob = accounts["bob"]
    charlie = accounts["charlie"]

    sender = (
        bob
        if operation == "remove_sender"
        else alice
    )

    target = (
        bob
        if operation == "remove_sender"
        else charlie
    )

    original_members = membership_ids(
        database,
        conversation
    )

    target_id = target["user_id"]

    payload = message_payload()

    before, _ = read_state(database)

    def send():

        return post_message(
            client,
            sender,
            conversation,
            payload
        )

    def change_membership():

        if operation == "add_recipient":

            return add_member_request(
                client,
                alice,
                conversation,
                target
            )

        return remove_member_request(
            client,
            alice,
            conversation,
            target
        )

    send_response, membership_response = (
        concurrent_requests([
            send,
            change_membership
        ])
    )

    if operation == "add_recipient":

        assert membership_response.status_code == 201, (
            membership_response.text
        )

        expected_members = (
            original_members | {target_id}
        )

        membership_event = (
            "conversation.member_added"
        )

        membership_recipients = expected_members

    else:

        assert membership_response.status_code == 200, (
            membership_response.text
        )

        expected_members = (
            original_members - {target_id}
        )

        membership_event = (
            "conversation.member_removed"
        )

        membership_recipients = original_members

    membership_rows = event_rows(
        database,
        before,
        membership_event
    )

    assert_event_recipients(
        membership_rows,
        membership_recipients
    )

    assert all(
        row[4] == target_id
        for row in membership_rows
    )

    assert membership_ids(
        database,
        conversation
    ) == expected_members

    message_rows = event_rows(
        database,
        before,
        "message.created"
    )

    stored_ids = message_ids_for_payload(
        database,
        sender,
        payload
    )

    if send_response.status_code != 201:

        # Only removal of the sender may prevent
        # the message from being created.

        assert operation == "remove_sender"

        assert send_response.status_code == 404, (
            send_response.text
        )

        assert stored_ids == []

        assert message_rows == []

    else:

        message_id = send_response.json()["id"]

        assert stored_ids == [message_id]

        assert all(
            row[3] == message_id
            for row in message_rows
        )

        message_first = happens_before(
            message_rows,
            membership_rows
        )

        if operation == "remove_sender":

            # A removed sender must never create
            # a message after the removal event.

            assert message_first

        expected_recipients = (
            original_members
            if message_first
            else expected_members
        )

        assert_event_recipients(
            message_rows,
            expected_recipients
        )

        assert_message_status_recipients(
            database,
            message_id,
            expected_recipients
            - {sender["user_id"]}
        )

    assert_sequence_consistency(database)


def promote_test_admin(
    database,
    conversation,
    user
):

    # Test setup only. Never used against production.

    with closing(
        connect_database(database)
    ) as connection:

        with connection:

            result = connection.execute(
                """
                UPDATE conversation_members
                SET role = 'admin'
                WHERE conversation_id = ?
                  AND user_id = ?
                  AND role = 'member'
                """,
                (
                    conversation["id"],
                    user["user_id"]
                )
            )

            assert result.rowcount == 1


@pytest.mark.parametrize(
    "action",
    [
        "add_member",
        "remove_member"
    ]
)
def test_removed_admin_cannot_manage_members(
    isolated_server,
    action
):

    client, database, accounts, conversation = (
        group_context(isolated_server)
    )

    owner = accounts["alice"]

    admin = accounts["bob"]

    promote_test_admin(
        database,
        conversation,
        admin
    )

    if action == "add_member":

        target = create_identity(client)

        event_type = "conversation.member_added"

        expected_status = 201

    else:

        target = accounts["charlie"]

        event_type = "conversation.member_removed"

        expected_status = 200

    admin_id = admin["user_id"]

    target_id = target["user_id"]

    original_members = membership_ids(
        database,
        conversation
    )

    before, _ = read_state(database)

    def remove_admin():

        return remove_member_request(
            client,
            owner,
            conversation,
            admin
        )

    def admin_action():

        if action == "add_member":

            return add_member_request(
                client,
                admin,
                conversation,
                target
            )

        return remove_member_request(
            client,
            admin,
            conversation,
            target
        )

    owner_response, admin_response = (
        concurrent_requests([
            remove_admin,
            admin_action
        ])
    )

    assert owner_response.status_code == 200, (
        owner_response.text
    )

    admin_removal_rows = [
        row
        for row in event_rows(
            database,
            before,
            "conversation.member_removed"
        )
        if row[4] == admin_id
    ]

    action_rows = [
        row
        for row in event_rows(
            database,
            before,
            event_type
        )
        if row[4] == target_id
    ]

    expected_members = (
        original_members - {admin_id}
    )

    if admin_response.status_code == expected_status:

        # Successful administration must occur
        # before the administrator is removed.

        assert_order(
            action_rows,
            admin_removal_rows
        )

        if action == "add_member":

            members_after_action = (
                original_members | {target_id}
            )

            assert_event_recipients(
                action_rows,
                members_after_action
            )

        else:

            members_after_action = (
                original_members - {target_id}
            )

            assert_event_recipients(
                action_rows,
                original_members
            )

        expected_members = (
            members_after_action - {admin_id}
        )

        assert_event_recipients(
            admin_removal_rows,
            members_after_action
        )

    else:

        assert admin_response.status_code == 404, (
            admin_response.text
        )

        assert action_rows == []

        assert_event_recipients(
            admin_removal_rows,
            original_members
        )

    assert membership_ids(
        database,
        conversation
    ) == expected_members

    # Once removal is committed, another request
    # by the removed administrator must fail.

    state_before_retry = read_state(database)

    retry = admin_action()

    assert retry.status_code == 404, retry.text

    assert read_state(database) == state_before_retry

    assert membership_ids(
        database,
        conversation
    ) == expected_members

    assert_sequence_consistency(database)
