import pytest

from tests.test_realtime_messages import (
    client,
    accounts,
    private_chat,
    group_chat,
    headers,
    send_message
)

from tests.test_sync_checkpoint import (
    checkpoint
)

from tests.test_sync_feed import (
    get_page,
    remove_member,
    add_member
)

from tests.test_sync_pagination import (
    collect_pages
)


def acknowledge(client, user, message, action):

    response = client.post(
        f"/api/v1/messages/{message['id']}/{action}",
        headers=headers(user)
    )

    assert response.status_code == 200, response.text

    return response.json()


def event_types(items):

    return [
        item["event_type"]
        for item in items
    ]


def user_cursors(client, accounts):

    return {
        name: checkpoint(client, user)
        for name, user in accounts.items()
    }


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_permissions_message_status_privacy(
    client,
    accounts,
    group_chat,
    action
):

    message = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    if action == "read":

        for name in ("bob", "charlie"):

            acknowledge(
                client,
                accounts[name],
                message,
                "delivered"
            )

    cursors = user_cursors(
        client,
        accounts
    )

    for name in ("bob", "charlie"):

        acknowledge(
            client,
            accounts[name],
            message,
            action
        )

    expected = {
        "alice": {
            accounts["bob"]["user_id"],
            accounts["charlie"]["user_id"]
        },
        "bob": {
            accounts["bob"]["user_id"]
        },
        "charlie": {
            accounts["charlie"]["user_id"]
        }
    }

    for name, user in accounts.items():

        items, _ = collect_pages(
            client,
            user,
            cursors[name],
            limit=1
        )

        assert len(items) == len(expected[name])

        assert {
            item["subject_user_id"]
            for item in items
        } == expected[name]

        assert all(
            item["event_type"] == f"message.{action}"
            for item in items
        )

        assert all(
            item["message_id"] == message["id"]
            for item in items
        )


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_permissions_removed_sender_status(
    client,
    accounts,
    group_chat,
    action
):

    message = send_message(
        client,
        accounts["charlie"],
        group_chat
    )

    if action == "read":

        acknowledge(
            client,
            accounts["bob"],
            message,
            "delivered"
        )

    cursors = user_cursors(
        client,
        accounts
    )

    remove_member(
        client,
        accounts,
        group_chat
    )

    acknowledge(
        client,
        accounts["bob"],
        message,
        action
    )

    for name, user in accounts.items():

        items, _ = collect_pages(
            client,
            user,
            cursors[name],
            limit=1
        )

        expected = [
            "conversation.member_removed"
        ]

        if name == "bob":

            expected.append(
                f"message.{action}"
            )

        assert event_types(items) == expected

        assert items[0]["subject_user_id"] == (
            accounts["charlie"]["user_id"]
        )

        if name == "bob":

            assert items[1]["message_id"] == message["id"]

            assert items[1]["subject_user_id"] == (
                accounts["bob"]["user_id"]
            )


def test_permissions_removed_during_pagination(
    client,
    accounts,
    group_chat
):

    user = accounts["charlie"]

    cursor = checkpoint(
        client,
        user
    )

    for _ in range(3):

        send_message(
            client,
            accounts["alice"],
            group_chat
        )

    first = get_page(
        client,
        user,
        cursor,
        limit=1
    )

    assert len(first["items"]) == 1

    assert first["has_more"]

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

    items, _ = collect_pages(
        client,
        user,
        first["next_cursor"],
        limit=1
    )

    assert event_types(items) == [
        "conversation.member_removed"
    ]

    assert items[0]["subject_user_id"] == user["user_id"]


def test_permissions_readmitted_during_pagination(
    client,
    accounts,
    group_chat
):

    user = accounts["charlie"]

    cursor = checkpoint(
        client,
        user
    )

    for _ in range(3):

        send_message(
            client,
            accounts["alice"],
            group_chat
        )

    first = get_page(
        client,
        user,
        cursor,
        limit=1
    )

    assert first["has_more"]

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

    items, _ = collect_pages(
        client,
        user,
        first["next_cursor"],
        limit=1
    )

    assert event_types(items) == [
        "conversation.member_removed",
        "conversation.member_added",
        "message.created"
    ]

    assert items[-1]["message_id"] == latest["id"]


def test_permissions_multiple_membership_cycles(
    client,
    accounts,
    group_chat
):

    user = accounts["charlie"]

    cursor = checkpoint(
        client,
        user
    )

    for _ in range(2):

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

    items, _ = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    assert event_types(items) == [
        "conversation.member_removed",
        "conversation.member_removed",
        "conversation.member_added",
        "message.created"
    ]

    assert items[-1]["message_id"] == latest["id"]

    for item in items[:-1]:

        assert item["subject_user_id"] == user["user_id"]


def test_permissions_remaining_members_unaffected(
    client,
    accounts,
    group_chat
):

    cursors = user_cursors(
        client,
        accounts
    )

    first = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    remove_member(
        client,
        accounts,
        group_chat
    )

    second = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    add_member(
        client,
        accounts,
        group_chat
    )

    third = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    for name in ("alice", "bob"):

        items, _ = collect_pages(
            client,
            accounts[name],
            cursors[name],
            limit=1
        )

        assert event_types(items) == [
            "message.created",
            "conversation.member_removed",
            "message.created",
            "conversation.member_added",
            "message.created"
        ]

        assert [
            item["message_id"]
            for item in items
            if item["event_type"] == "message.created"
        ] == [
            first["id"],
            second["id"],
            third["id"]
        ]


def test_permissions_old_cursor_after_removal(
    client,
    accounts,
    group_chat
):

    user = accounts["charlie"]

    cursor = checkpoint(
        client,
        user
    )

    for _ in range(3):

        send_message(
            client,
            accounts["alice"],
            group_chat
        )

    before, _ = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    assert event_types(before) == [
        "message.created",
        "message.created",
        "message.created"
    ]

    remove_member(
        client,
        accounts,
        group_chat
    )

    after, _ = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    assert event_types(after) == [
        "conversation.member_removed"
    ]

    assert after[0]["subject_user_id"] == user["user_id"]


def test_permissions_deleted_message_after_removal(
    client,
    accounts,
    group_chat
):

    message = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    cursors = user_cursors(
        client,
        accounts
    )

    remove_member(
        client,
        accounts,
        group_chat
    )

    response = client.delete(
        f"/api/v1/messages/{message['id']}",
        headers=headers(accounts["alice"])
    )

    assert response.status_code == 200, response.text

    for name, user in accounts.items():

        items, _ = collect_pages(
            client,
            user,
            cursors[name],
            limit=1
        )

        expected = [
            "conversation.member_removed"
        ]

        if name != "charlie":

            expected.append(
                "message.deleted"
            )

        assert event_types(items) == expected

        if name != "charlie":

            assert items[-1]["message_id"] == message["id"]
