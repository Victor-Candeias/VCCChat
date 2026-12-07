import asyncio

from contextlib import AsyncExitStack

import pytest

from tests.test_realtime_messages import (
    client,
    accounts,
    private_chat,
    group_chat,
    headers,
    send_message,
    ready,
    assert_no_event,
    open_socket,
    receive_event
)


PREFIX = "/api/v1"


def acknowledge(
    client,
    user,
    message,
    action
):

    return client.post(
        f"{PREFIX}/messages/{message['id']}/{action}",
        headers=headers(user)
    )


async def expect_status(socket, action, status):

    event = await receive_event(socket)

    assert event["type"] == f"message.{action}"

    assert event["event_id"]

    assert event["timestamp"]

    assert event["data"] == status

    return event


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_rs01_status_distribution(
    client, accounts, private_chat, action
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with AsyncExitStack() as stack:

            sockets = []

            for user in ("alice", "alice", "bob", "bob"):

                socket = await stack.enter_async_context(
                    open_socket(
                        accounts[user]["access_token"]
                    )
                )

                await ready(socket)

                sockets.append(socket)

            response = acknowledge(
                client,
                accounts["bob"],
                message,
                action
            )

            assert response.status_code == 200

            status = response.json()

            assert status["status"] == action

            assert status["message_id"] == message["id"]

            assert (
                status["user_id"]
                == accounts["bob"]["user_id"]
            )

            events = []

            for socket in sockets:

                event = await expect_status(
                    socket,
                    action,
                    status
                )

                events.append(event)

            assert len({
                event["event_id"]
                for event in events
            }) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_rs02_duplicate_status(
    client, accounts, private_chat, action
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with open_socket(
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            first = acknowledge(
                client,
                accounts["bob"],
                message,
                action
            )

            assert first.status_code == 200

            await expect_status(
                socket,
                action,
                first.json()
            )

            second = acknowledge(
                client,
                accounts["bob"],
                message,
                action
            )

            assert second.status_code == 200

            assert first.json() == second.json()

            await assert_no_event(socket)

    asyncio.run(run())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_rs03_concurrent_status(
    client, accounts, private_chat, action
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with open_socket(
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            responses = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        acknowledge,
                        client,
                        accounts["bob"],
                        message,
                        action
                    )
                    for _ in range(5)
                )
            )

            assert all(
                response.status_code == 200
                for response in responses
            )

            expected = responses[0].json()

            assert all(
                response.json() == expected
                for response in responses
            )

            await expect_status(
                socket,
                action,
                expected
            )

            await assert_no_event(socket)

    asyncio.run(run())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_rs04_group_privacy(
    client, accounts, group_chat, action
):

    message = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    async def run():

        async with AsyncExitStack() as stack:

            sockets = {}

            for name in ("alice", "bob", "charlie"):

                socket = await stack.enter_async_context(
                    open_socket(
                        accounts[name]["access_token"]
                    )
                )

                await ready(socket)

                sockets[name] = socket

            response = acknowledge(
                client,
                accounts["bob"],
                message,
                action
            )

            assert response.status_code == 200

            status = response.json()

            await expect_status(
                sockets["alice"],
                action,
                status
            )

            await expect_status(
                sockets["bob"],
                action,
                status
            )

            await assert_no_event(
                sockets["charlie"]
            )

    asyncio.run(run())


@pytest.mark.parametrize(
    "user,expected_code",
    [
        ("alice", 403),
        ("charlie", 404)
    ]
)
def test_rs05_unauthorized_acknowledgement(
    client, accounts, private_chat,
    user, expected_code
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with open_socket(
            accounts["bob"]["access_token"]
        ) as socket:

            await ready(socket)

            response = acknowledge(
                client,
                accounts[user],
                message,
                "read"
            )

            assert (
                response.status_code
                == expected_code
            )

            await assert_no_event(socket)

    asyncio.run(run())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_rs06_revoked_session(
    client, accounts, private_chat, action
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with open_socket(
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            response = client.post(
                f"{PREFIX}/auth/logout",
                headers=headers(accounts["alice"])
            )

            assert response.status_code == 200

            response = acknowledge(
                client,
                accounts["bob"],
                message,
                action
            )

            assert response.status_code == 200

            with pytest.raises(asyncio.TimeoutError):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=0.5
                )

    asyncio.run(run())


def test_rs07_read_without_delivery(
    client, accounts, private_chat
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with open_socket(
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            response = acknowledge(
                client,
                accounts["bob"],
                message,
                "read"
            )

            assert response.status_code == 200

            status = response.json()

            assert status["status"] == "read"

            assert status["delivered_at"] is not None

            assert status["read_at"] is not None

            assert (
                status["delivered_at"]
                == status["read_at"]
            )

            await expect_status(
                socket,
                "read",
                status
            )

            await assert_no_event(socket)

    asyncio.run(run())


def test_rs08_status_cannot_regress(
    client, accounts, private_chat
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with open_socket(
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            first = acknowledge(
                client,
                accounts["bob"],
                message,
                "read"
            )

            assert first.status_code == 200

            await expect_status(
                socket,
                "read",
                first.json()
            )

            second = acknowledge(
                client,
                accounts["bob"],
                message,
                "delivered"
            )

            assert second.status_code == 200

            assert second.json() == first.json()

            await assert_no_event(socket)

    asyncio.run(run())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_rs09_deleted_message_rejected(
    client, accounts, private_chat, action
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

    async def run():

        async with open_socket(
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            response = acknowledge(
                client,
                accounts["bob"],
                message,
                action
            )

            assert response.status_code == 409

            await assert_no_event(socket)

    asyncio.run(run())
