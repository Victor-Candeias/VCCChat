import asyncio
import json
import time

from uuid import uuid4

import pytest

from tests.test_websocket_auth import (
    client,
    create_identity,
    modify_token,
    open_socket,
    receive_event,
    auth_headers,
    update_test_database
)


PREFIX = "/api/v1"


@pytest.fixture
def accounts(client):

    return {
        name: create_identity(client)
        for name in ("alice", "bob", "charlie")
    }


def headers(user):

    return auth_headers(
        user["access_token"]
    )


def create_conversation(
    client,
    owner,
    members,
    group=False
):

    payload = {
        "type": "group" if group else "private",
        "member_ids": [
            member["user_id"]
            for member in members
        ]
    }

    if group:

        payload["name"] = (
            f"Realtime {uuid4().hex[:8]}"
        )

    response = client.post(
        f"{PREFIX}/conversations",
        headers=headers(owner),
        json=payload
    )

    assert response.status_code == 201, response.text

    return response.json()


@pytest.fixture
def private_chat(client, accounts):

    return create_conversation(
        client,
        accounts["alice"],
        [accounts["bob"]]
    )


@pytest.fixture
def group_chat(client, accounts):

    return create_conversation(
        client,
        accounts["alice"],
        [
            accounts["bob"],
            accounts["charlie"]
        ],
        group=True
    )


def message_payload(content="Hello realtime"):

    return {
        "client_message_id": str(uuid4()),
        "content": content,
        "message_type": "text"
    }


def post_message(
    client,
    user,
    conversation,
    payload=None
):

    return client.post(
        (
            f"{PREFIX}/conversations/"
            f"{conversation['id']}/messages"
        ),
        headers=headers(user),
        json=(
            payload if payload is not None
            else message_payload()
        )
    )


def send_message(
    client,
    user,
    conversation,
    payload=None
):

    response = post_message(
        client,
        user,
        conversation,
        payload
    )

    assert response.status_code == 201, response.text

    return response.json()


async def ready(socket):

    event = await receive_event(socket)

    assert event["type"] == "connection.established"


async def assert_message(socket, message):

    event = await receive_event(socket)

    assert event["type"] == "message.created"

    assert event["event_id"]

    assert event["timestamp"]

    assert event["data"] == message

    return event


async def assert_no_event(socket):

    # The POST request has already completed.
    # Any message event should precede this pong.

    await socket.send(
        json.dumps({"type": "ping"})
    )

    event = await receive_event(socket)

    assert event["type"] == "pong"


def test_rm01_private_message(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            message = send_message(
                client,
                accounts["alice"],
                private_chat
            )

            await assert_message(socket, message)

    asyncio.run(run())


def test_rm02_group_message(
    client, accounts, group_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as bob:

            async with open_socket(
                accounts["charlie"]["access_token"]
            ) as charlie:

                await ready(bob)
                await ready(charlie)

                message = send_message(
                    client,
                    accounts["alice"],
                    group_chat
                )

                first = await assert_message(
                    bob, message
                )

                second = await assert_message(
                    charlie, message
                )

                assert first["event_id"] == second["event_id"]

    asyncio.run(run())


def test_rm03_sender_synchronization(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            message = send_message(
                client,
                accounts["alice"],
                private_chat
            )

            await assert_message(socket, message)

    asyncio.run(run())


def test_rm04_multiple_recipient_devices(
    client, accounts, private_chat
):

    async def run():

        token = accounts["bob"]["access_token"]

        async with open_socket(token) as first:

            async with open_socket(token) as second:

                await ready(first)
                await ready(second)

                message = send_message(
                    client,
                    accounts["alice"],
                    private_chat
                )

                event1 = await assert_message(
                    first, message
                )

                event2 = await assert_message(
                    second, message
                )

                assert (
                    event1["event_id"]
                    == event2["event_id"]
                )

    asyncio.run(run())


def test_rm05_multiple_sender_devices(
    client, accounts, private_chat
):

    async def run():

        token = accounts["alice"]["access_token"]

        async with open_socket(token) as first:

            async with open_socket(token) as second:

                await ready(first)
                await ready(second)

                message = send_message(
                    client,
                    accounts["alice"],
                    private_chat
                )

                await assert_message(first, message)
                await assert_message(second, message)

    asyncio.run(run())


def test_rm06_external_user_isolation(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["charlie"]["access_token"]
        ) as outsider:

            await ready(outsider)

            send_message(
                client,
                accounts["alice"],
                private_chat
            )

            await assert_no_event(outsider)

    asyncio.run(run())


def test_rm07_offline_recipient(
    client, accounts, private_chat
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=headers(accounts["bob"])
    )

    assert response.status_code == 200
    assert response.json() == message


def test_rm08_duplicate_message_no_event(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            payload = message_payload()

            message = send_message(
                client,
                accounts["alice"],
                private_chat,
                payload
            )

            await assert_message(socket, message)

            duplicate = post_message(
                client,
                accounts["alice"],
                private_chat,
                payload
            )

            assert duplicate.status_code == 200

            assert (
                duplicate.json()["id"]
                == message["id"]
            )

            await assert_no_event(socket)

    asyncio.run(run())


def test_rm09_conflicting_duplicate(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            payload = message_payload()

            message = send_message(
                client,
                accounts["alice"],
                private_chat,
                payload
            )

            await assert_message(socket, message)

            payload["content"] = "Different content"

            response = post_message(
                client,
                accounts["alice"],
                private_chat,
                payload
            )

            assert response.status_code == 409

            await assert_no_event(socket)

    asyncio.run(run())


def test_rm10_removed_member(
    client, accounts, group_chat
):

    async def run():

        async with open_socket(
            accounts["charlie"]["access_token"]
        ) as socket:

            await ready(socket)

            response = client.delete(
                (
                    f"{PREFIX}/conversations/"
                    f"{group_chat['id']}/members/"
                    f"{accounts['charlie']['user_id']}"
                ),
                headers=headers(accounts["alice"])
            )

            assert response.status_code in (200, 204)

            send_message(
                client,
                accounts["alice"],
                group_chat
            )

            await assert_no_event(socket)

    asyncio.run(run())


def test_rm11_revoked_session(
    client, accounts, private_chat
):

    async def run():

        token = accounts["bob"]["access_token"]

        async with open_socket(token) as socket:

            await ready(socket)

            response = client.post(
                f"{PREFIX}/auth/logout",
                headers=headers(accounts["bob"])
            )

            assert response.status_code == 200

            send_message(
                client,
                accounts["alice"],
                private_chat
            )

            # The periodic session check may close
            # this socket later. No private message
            # should arrive in the meantime.

            with pytest.raises(asyncio.TimeoutError):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=0.5
                )

    asyncio.run(run())


def test_rm12_inactive_recipient(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            update_test_database(
                "UPDATE users SET is_active = 0 WHERE id = ?",
                (accounts["bob"]["user_id"],)
            )

            send_message(
                client,
                accounts["alice"],
                private_chat
            )

            with pytest.raises(asyncio.TimeoutError):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=0.5
                )

    asyncio.run(run())


def test_rm13_expired_session(
    client, accounts, private_chat
):

    import jwt

    async def run():

        token = accounts["bob"]["access_token"]

        payload = jwt.decode(
            token,
            options={"verify_signature": False}
        )

        async with open_socket(token) as socket:

            await ready(socket)

            update_test_database(
                """
                UPDATE user_sessions
                SET expires_at = ?
                WHERE id = ?
                """,
                (
                    int(time.time()) - 1,
                    payload["sid"]
                )
            )

            send_message(
                client,
                accounts["alice"],
                private_chat
            )

            with pytest.raises(asyncio.TimeoutError):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=0.5
                )

    asyncio.run(run())


def test_rm14_unauthorized_sender(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            response = post_message(
                client,
                accounts["charlie"],
                private_chat
            )

            assert response.status_code == 404

            await assert_no_event(socket)

    asyncio.run(run())


def test_rm15_invalid_message(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            response = post_message(
                client,
                accounts["alice"],
                private_chat,
                message_payload("   ")
            )

            assert response.status_code == 422

            await assert_no_event(socket)

    asyncio.run(run())


def test_rm16_concurrent_duplicates(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            payload = message_payload()

            responses = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        post_message,
                        client,
                        accounts["alice"],
                        private_chat,
                        payload
                    )
                    for _ in range(5)
                )
            )

            assert sorted(
                response.status_code
                for response in responses
            ) == [200, 200, 200, 200, 201]

            messages = [
                response.json()
                for response in responses
            ]

            assert len({
                message["id"]
                for message in messages
            }) == 1

            await assert_message(
                socket,
                messages[0]
            )

            await assert_no_event(socket)

    asyncio.run(run())


def test_rm17_concurrent_messages(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            responses = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        post_message,
                        client,
                        accounts["alice"],
                        private_chat,
                        message_payload(f"Message {i}")
                    )
                    for i in range(5)
                )
            )

            assert all(
                response.status_code == 201
                for response in responses
            )

            expected = {
                response.json()["id"]
                for response in responses
            }

            received = set()

            for _ in range(5):

                event = await receive_event(socket)

                assert event["type"] == "message.created"

                received.add(
                    event["data"]["id"]
                )

            assert received == expected

            await assert_no_event(socket)

    asyncio.run(run())


def test_rm18_message_persisted(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            message = send_message(
                client,
                accounts["alice"],
                private_chat
            )

            await assert_message(socket, message)

            response = client.get(
                f"{PREFIX}/messages/{message['id']}",
                headers=headers(accounts["bob"])
            )

            assert response.status_code == 200

            assert response.json() == message

    asyncio.run(run())


def test_rm19_unicode_message(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            content = "Ola! \u00c1\u00c9\u00cd\u00d3\u00da \U0001f600"

            message = send_message(
                client,
                accounts["alice"],
                private_chat,
                message_payload(content)
            )

            event = await assert_message(
                socket,
                message
            )

            assert event["data"]["content"] == content

    asyncio.run(run())


def test_rm20_maximum_message_size(
    client, accounts, private_chat
):

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            content = "A" * 10000

            message = send_message(
                client,
                accounts["alice"],
                private_chat,
                message_payload(content)
            )

            event = await assert_message(
                socket,
                message
            )

            assert len(event["data"]["content"]) == 10000

    asyncio.run(run())


def test_rm21_publisher_failure(
    client, accounts, private_chat, monkeypatch
):

    from Server.schemas.message import MessageResponse

    from Server.realtime.message_publisher import (
        publish_message_created
    )

    class FailingManager:

        async def send_to_users(
            self, *args, **kwargs
        ):

            raise RuntimeError(
                "Simulated publication failure"
            )

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def fake_recipients(message):

        return {accounts["bob"]["user_id"]}

    monkeypatch.setattr(
        "Server.realtime.message_publisher.get_message_recipient_ids",
        fake_recipients
    )

    result = asyncio.run(
        publish_message_created(
            FailingManager(),
            MessageResponse.model_validate(message)
        )
    )

    assert result == 0

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=headers(accounts["bob"])
    )

    assert response.status_code == 200

    assert response.json() == message


def test_rm22_missing_session_metadata():

    from types import SimpleNamespace

    from Server.realtime.message_publisher import (
        can_receive_message
    )

    connection = SimpleNamespace(
        active=True,
        session_id=None,
        expires_at=time.time() + 60
    )

    assert not asyncio.run(
        can_receive_message(
            connection,
            None
        )
    )


def test_rm23_expired_connection_metadata():

    from types import SimpleNamespace

    from Server.realtime.message_publisher import (
        can_receive_message
    )

    connection = SimpleNamespace(
        active=True,
        session_id="test-session",
        expires_at=time.time() - 1
    )

    assert not asyncio.run(
        can_receive_message(
            connection,
            None
        )
    )
