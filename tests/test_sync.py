import asyncio

import pytest

from tests.test_realtime_messages import (
    client,
    accounts,
    private_chat,
    group_chat,
    headers,
    send_message,
    ready,
    open_socket,
    assert_message
)


PREFIX = "/api/v1"


def conversations_url():

    return f"{PREFIX}/sync/conversations"


def messages_url(conversation):

    return (
        f"{PREFIX}/sync/conversations/"
        f"{conversation['id']}/messages"
    )


def sync_messages(
    client,
    user,
    conversation,
    **params
):

    response = client.get(
        messages_url(conversation),
        headers=headers(user),
        params=params
    )

    assert response.status_code == 200, response.text

    return response.json()


def acknowledge(client, user, message, action):

    response = client.post(
        f"{PREFIX}/messages/{message['id']}/{action}",
        headers=headers(user)
    )

    assert response.status_code == 200, response.text

    return response.json()


def test_sy01_conversations(
    client, accounts, private_chat, group_chat
):

    response = client.get(
        conversations_url(),
        headers=headers(accounts["alice"])
    )

    assert response.status_code == 200

    page = response.json()

    assert {
        item["id"]
        for item in page["items"]
    } == {
        private_chat["id"],
        group_chat["id"]
    }

    assert not page["has_more"]


def test_sy02_conversation_pagination(
    client, accounts, private_chat, group_chat
):

    first = client.get(
        conversations_url(),
        headers=headers(accounts["alice"]),
        params={"limit": 1}
    )

    assert first.status_code == 200

    first = first.json()

    assert first["has_more"]

    assert first["next_cursor"]

    second = client.get(
        conversations_url(),
        headers=headers(accounts["alice"]),
        params={
            "limit": 1,
            "cursor": first["next_cursor"]
        }
    )

    assert second.status_code == 200

    second = second.json()

    assert not second["has_more"]

    ids = {
        first["items"][0]["id"],
        second["items"][0]["id"]
    }

    assert ids == {
        private_chat["id"],
        group_chat["id"]
    }


def test_sy03_conversation_isolation(
    client, accounts, private_chat
):

    response = client.get(
        conversations_url(),
        headers=headers(accounts["charlie"])
    )

    assert response.status_code == 200

    assert response.json()["items"] == []


def test_sy04_empty_messages(
    client, accounts, private_chat
):

    page = sync_messages(
        client,
        accounts["bob"],
        private_chat
    )

    assert page["items"] == []

    assert page["next_cursor"] is None

    assert not page["has_more"]


def test_sy05_offline_messages(
    client, accounts, private_chat
):

    expected = []

    for i in range(3):

        message = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        expected.append(message["id"])

    page = sync_messages(
        client,
        accounts["bob"],
        private_chat
    )

    assert {
        item["message"]["id"]
        for item in page["items"]
    } == set(expected)


def test_sy06_deleted_message(
    client, accounts, private_chat
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    response = client.delete(
        f"{PREFIX}/messages/{message['id']}",
        headers=headers(accounts["alice"])
    )

    assert response.status_code == 200

    page = sync_messages(
        client,
        accounts["bob"],
        private_chat
    )

    recovered = page["items"][0]["message"]

    assert recovered["id"] == message["id"]

    assert recovered["content"] is None

    assert recovered["deleted_at"] is not None


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_sy07_recover_status(
    client, accounts, private_chat, action
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    status = acknowledge(
        client,
        accounts["bob"],
        message,
        action
    )

    page = sync_messages(
        client,
        accounts["alice"],
        private_chat
    )

    assert page["items"][0]["statuses"] == [
        status
    ]


def test_sy08_group_status_privacy(
    client, accounts, group_chat
):

    message = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    bob_status = acknowledge(
        client,
        accounts["bob"],
        message,
        "read"
    )

    charlie_status = acknowledge(
        client,
        accounts["charlie"],
        message,
        "delivered"
    )

    sender = sync_messages(
        client,
        accounts["alice"],
        group_chat
    )

    assert {
        status["id"]
        for status in sender["items"][0]["statuses"]
    } == {
        bob_status["id"],
        charlie_status["id"]
    }

    bob = sync_messages(
        client,
        accounts["bob"],
        group_chat
    )

    assert bob["items"][0]["statuses"] == [
        bob_status
    ]

    charlie = sync_messages(
        client,
        accounts["charlie"],
        group_chat
    )

    assert charlie["items"][0]["statuses"] == [
        charlie_status
    ]


def test_sy09_message_pagination(
    client, accounts, private_chat
):

    expected = set()

    for _ in range(5):

        message = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        expected.add(message["id"])

    recovered = []

    cursor = None

    for _ in range(5):

        params = {"limit": 2}

        if cursor is not None:

            params["cursor"] = cursor

        page = sync_messages(
            client,
            accounts["bob"],
            private_chat,
            **params
        )

        recovered.extend(
            item["message"]["id"]
            for item in page["items"]
        )

        if not page["has_more"]:

            break

        cursor = page["next_cursor"]

        assert cursor is not None

    assert len(recovered) == 5

    assert set(recovered) == expected

    assert not page["has_more"]


def test_sy10_external_user(
    client, accounts, private_chat
):

    response = client.get(
        messages_url(private_chat),
        headers=headers(accounts["charlie"])
    )

    assert response.status_code == 404


def test_sy11_removed_member(
    client, accounts, group_chat
):

    send_message(
        client,
        accounts["alice"],
        group_chat
    )

    response = client.delete(
        (
            f"{PREFIX}/conversations/"
            f"{group_chat['id']}/members/"
            f"{accounts['charlie']['user_id']}"
        ),
        headers=headers(accounts["alice"])
    )

    assert response.status_code in (200, 204)

    response = client.get(
        messages_url(group_chat),
        headers=headers(accounts["charlie"])
    )

    assert response.status_code == 404

    response = client.get(
        conversations_url(),
        headers=headers(accounts["charlie"])
    )

    assert response.status_code == 200

    assert response.json()["items"] == []


@pytest.mark.parametrize(
    "endpoint",
    ["conversations", "messages"]
)
def test_sy12_authentication(
    client, private_chat, endpoint
):

    url = (
        conversations_url()
        if endpoint == "conversations"
        else messages_url(private_chat)
    )

    response = client.get(url)

    assert response.status_code == 401


@pytest.mark.parametrize(
    "endpoint",
    ["conversations", "messages"]
)
def test_sy13_invalid_cursor(
    client, accounts, private_chat, endpoint
):

    url = (
        conversations_url()
        if endpoint == "conversations"
        else messages_url(private_chat)
    )

    response = client.get(
        url,
        headers=headers(accounts["alice"]),
        params={"cursor": "invalid-cursor"}
    )

    assert response.status_code == 400


def test_sy14_invalid_limit(
    client, accounts, private_chat
):

    for limit in (0, 101):

        for url in (
            conversations_url(),
            messages_url(private_chat)
        ):

            response = client.get(
                url,
                headers=headers(accounts["alice"]),
                params={"limit": limit}
            )

            assert response.status_code == 422


def test_sy15_reconnect_and_recovery(
    client, accounts, private_chat
):

    async def run():

        token = accounts["bob"]["access_token"]

        async with open_socket(token) as socket:

            await ready(socket)

            first = send_message(
                client,
                accounts["alice"],
                private_chat
            )

            await assert_message(socket, first)

        # Bob is offline.

        missed = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        async with open_socket(token) as socket:

            await ready(socket)

            page = sync_messages(
                client,
                accounts["bob"],
                private_chat
            )

            local_messages = {
                item["message"]["id"]: item["message"]
                for item in page["items"]
            }

            assert first["id"] in local_messages

            assert missed["id"] in local_messages

            # Realtime communication continues.

            latest = send_message(
                client,
                accounts["alice"],
                private_chat
            )

            await assert_message(socket, latest)

            local_messages[latest["id"]] = latest

            assert len(local_messages) == 3

    asyncio.run(run())
