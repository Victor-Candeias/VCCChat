from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.test_conversations import (
    client,
    users,
    private_conversation,
    group_conversation
)

from tests.test_sync_conversations import (
    get_changes,
    recipient_ids,
    add_member,
    remove_member
)


PREFIX = "/api/v1"


def send_message(
    client,
    users,
    conversation,
    sender="alice",
    client_message_id=None,
    content="Persistent sync test"
):

    return client.post(
        f"{PREFIX}/conversations/{conversation['id']}/messages",
        headers=users[sender]["headers"],
        json={
            "client_message_id": (
                client_message_id or str(uuid4())
            ),
            "content": content,
            "message_type": "text"
        }
    )


def create_message(client, users, conversation):

    response = send_message(
        client,
        users,
        conversation
    )

    assert response.status_code == 201, response.text

    return response.json()


def message_changes(
    conversation,
    message,
    event_type=None
):

    changes = get_changes(
        conversation["id"],
        event_type
    )

    return [
        change
        for change in changes
        if change["message_id"] == message["id"]
    ]


def acknowledge(
    client,
    users,
    message,
    action,
    user="bob"
):

    return client.post(
        f"{PREFIX}/messages/{message['id']}/{action}",
        headers=users[user]["headers"]
    )


def delete_message(
    client,
    users,
    message,
    user="alice"
):

    return client.delete(
        f"{PREFIX}/messages/{message['id']}",
        headers=users[user]["headers"]
    )


@pytest.fixture
def three_member_group(
    client,
    users,
    group_conversation
):

    response = add_member(
        client,
        users,
        group_conversation["id"]
    )

    assert response.status_code == 201

    return group_conversation


def test_sm01_private_message(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    changes = message_changes(
        private_conversation,
        message,
        "message.created"
    )

    assert len(changes) == 2

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


def test_sm02_group_message(
    client, users, three_member_group
):

    message = create_message(
        client, users, three_member_group
    )

    changes = message_changes(
        three_member_group,
        message,
        "message.created"
    )

    assert len(changes) == 3

    assert recipient_ids(changes) == {
        user["id"] for user in users.values()
    }


def test_sm03_duplicate_message(
    client, users, private_conversation
):

    client_id = str(uuid4())

    first = send_message(
        client,
        users,
        private_conversation,
        client_message_id=client_id
    )

    assert first.status_code == 201

    message = first.json()

    before = message_changes(
        private_conversation, message
    )

    second = send_message(
        client,
        users,
        private_conversation,
        client_message_id=client_id
    )

    assert second.status_code in (200, 201)

    assert second.json()["id"] == message["id"]

    assert message_changes(
        private_conversation, message
    ) == before


def test_sm04_conflicting_message(
    client, users, private_conversation
):

    client_id = str(uuid4())

    first = send_message(
        client,
        users,
        private_conversation,
        client_message_id=client_id
    )

    assert first.status_code == 201

    message = first.json()

    before = message_changes(
        private_conversation, message
    )

    second = send_message(
        client,
        users,
        private_conversation,
        client_message_id=client_id,
        content="Different content"
    )

    assert second.status_code == 409

    assert message_changes(
        private_conversation, message
    ) == before


def test_sm05_external_sender(
    client, users, private_conversation
):

    before = get_changes(
        private_conversation["id"]
    )

    response = send_message(
        client,
        users,
        private_conversation,
        sender="charlie"
    )

    assert response.status_code == 404

    assert get_changes(
        private_conversation["id"]
    ) == before


def test_sm06_message_deleted(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    response = delete_message(
        client, users, message
    )

    assert response.status_code == 200

    changes = message_changes(
        private_conversation,
        message,
        "message.deleted"
    )

    assert len(changes) == 2

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


def test_sm07_duplicate_deletion(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    assert delete_message(
        client, users, message
    ).status_code == 200

    before = message_changes(
        private_conversation, message
    )

    assert delete_message(
        client, users, message
    ).status_code == 200

    assert message_changes(
        private_conversation, message
    ) == before


def test_sm08_unauthorized_deletion(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    before = message_changes(
        private_conversation, message
    )

    response = delete_message(
        client,
        users,
        message,
        user="bob"
    )

    assert response.status_code == 403

    assert message_changes(
        private_conversation, message
    ) == before


def test_sm09_removed_member_excluded(
    client, users, three_member_group
):

    response = remove_member(
        client,
        users,
        three_member_group["id"],
        "charlie"
    )

    assert response.status_code == 200

    message = create_message(
        client, users, three_member_group
    )

    changes = message_changes(
        three_member_group,
        message,
        "message.created"
    )

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_sm10_acknowledgement_privacy(
    client, users, three_member_group, action
):

    message = create_message(
        client, users, three_member_group
    )

    response = acknowledge(
        client, users, message, action
    )

    assert response.status_code == 200

    changes = message_changes(
        three_member_group,
        message,
        f"message.{action}"
    )

    assert len(changes) == 2

    assert recipient_ids(changes) == {
        users["alice"]["id"],
        users["bob"]["id"]
    }

    assert all(
        change["subject_user_id"]
        == users["bob"]["id"]
        for change in changes
    )


def test_sm11_read_creates_delivery(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    response = acknowledge(
        client, users, message, "read"
    )

    assert response.status_code == 200

    delivered = message_changes(
        private_conversation,
        message,
        "message.delivered"
    )

    read = message_changes(
        private_conversation,
        message,
        "message.read"
    )

    assert len(delivered) == 2

    assert len(read) == 2

    assert max(
        row["sequence_id"] for row in delivered
    ) < min(
        row["sequence_id"] for row in read
    )


def test_sm12_delivery_then_read(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    for action in ("delivered", "read"):

        response = acknowledge(
            client, users, message, action
        )

        assert response.status_code == 200

    for event_type in (
        "message.delivered",
        "message.read"
    ):

        assert len(
            message_changes(
                private_conversation,
                message,
                event_type
            )
        ) == 2


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_sm13_duplicate_acknowledgement(
    client, users, private_conversation, action
):

    message = create_message(
        client, users, private_conversation
    )

    assert acknowledge(
        client, users, message, action
    ).status_code == 200

    before = message_changes(
        private_conversation, message
    )

    assert acknowledge(
        client, users, message, action
    ).status_code == 200

    assert message_changes(
        private_conversation, message
    ) == before


def test_sm14_delivery_after_read(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    assert acknowledge(
        client, users, message, "read"
    ).status_code == 200

    before = message_changes(
        private_conversation, message
    )

    assert acknowledge(
        client, users, message, "delivered"
    ).status_code == 200

    assert message_changes(
        private_conversation, message
    ) == before


@pytest.mark.parametrize(
    "user,expected",
    [
        ("alice", 403),
        ("charlie", 404)
    ]
)
def test_sm15_unauthorized_acknowledgement(
    client,
    users,
    private_conversation,
    user,
    expected
):

    message = create_message(
        client, users, private_conversation
    )

    before = message_changes(
        private_conversation, message
    )

    response = acknowledge(
        client,
        users,
        message,
        "read",
        user=user
    )

    assert response.status_code == expected

    assert message_changes(
        private_conversation, message
    ) == before


def test_sm16_deleted_message_acknowledgement(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    assert delete_message(
        client, users, message
    ).status_code == 200

    before = message_changes(
        private_conversation, message
    )

    response = acknowledge(
        client, users, message, "read"
    )

    assert response.status_code == 409

    assert message_changes(
        private_conversation, message
    ) == before


def test_sm17_concurrent_delivery_and_read(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    with ThreadPoolExecutor(max_workers=2) as pool:

        futures = [
            pool.submit(
                acknowledge,
                client,
                users,
                message,
                action
            )
            for action in ("delivered", "read")
        ]

        responses = [
            future.result()
            for future in futures
        ]

    assert all(
        response.status_code == 200
        for response in responses
    )

    for event_type in (
        "message.delivered",
        "message.read"
    ):

        changes = message_changes(
            private_conversation,
            message,
            event_type
        )

        assert len(changes) == 2

        assert recipient_ids(changes) == {
            users["alice"]["id"],
            users["bob"]["id"]
        }


def test_sm18_concurrent_read(
    client, users, private_conversation
):

    message = create_message(
        client, users, private_conversation
    )

    with ThreadPoolExecutor(max_workers=2) as pool:

        futures = [
            pool.submit(
                acknowledge,
                client,
                users,
                message,
                "read"
            )
            for _ in range(2)
        ]

        responses = [
            future.result()
            for future in futures
        ]

    assert all(
        response.status_code == 200
        for response in responses
    )

    assert len(
        message_changes(
            private_conversation,
            message,
            "message.delivered"
        )
    ) == 2

    assert len(
        message_changes(
            private_conversation,
            message,
            "message.read"
        )
    ) == 2
