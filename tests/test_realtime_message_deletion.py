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


def delete_message(client, user, message):

    return client.delete(
        f"{PREFIX}/messages/{message['id']}",
        headers=headers(user)
    )


async def expect_deleted(socket, message):

    event = await receive_event(socket)

    assert event["type"] == "message.deleted"

    assert event["event_id"]

    assert event["timestamp"]

    assert event["data"] == message

    assert event["data"]["content"] is None

    assert event["data"]["deleted_at"] is not None

    return event


def test_rd01_private_deletion(
    client, accounts, private_chat
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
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

            response = delete_message(
                client,
                accounts["alice"],
                message
            )

            assert response.status_code == 200

            deleted = response.json()

            first = await expect_deleted(
                sockets["alice"],
                deleted
            )

            second = await expect_deleted(
                sockets["bob"],
                deleted
            )

            assert (
                first["event_id"]
                == second["event_id"]
            )

            await assert_no_event(
                sockets["charlie"]
            )

    asyncio.run(run())


def test_rd02_group_deletion(
    client, accounts, group_chat
):

    message = send_message(
        client,
        accounts["alice"],
        group_chat
    )

    async def run():

        async with AsyncExitStack() as stack:

            sockets = []

            for name in ("alice", "bob", "charlie"):

                socket = await stack.enter_async_context(
                    open_socket(
                        accounts[name]["access_token"]
                    )
                )

                await ready(socket)

                sockets.append(socket)

            response = delete_message(
                client,
                accounts["alice"],
                message
            )

            assert response.status_code == 200

            events = []

            for socket in sockets:

                event = await expect_deleted(
                    socket,
                    response.json()
                )

                events.append(event)

            assert len({
                event["event_id"]
                for event in events
            }) == 1

    asyncio.run(run())


def test_rd03_duplicate_deletion(
    client, accounts, private_chat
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

            first = delete_message(
                client,
                accounts["alice"],
                message
            )

            assert first.status_code == 200

            await expect_deleted(
                socket,
                first.json()
            )

            second = delete_message(
                client,
                accounts["alice"],
                message
            )

            assert second.status_code == 200

            assert first.json() == second.json()

            await assert_no_event(socket)

    asyncio.run(run())


def test_rd04_concurrent_deletion(
    client, accounts, private_chat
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

            responses = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        delete_message,
                        client,
                        accounts["alice"],
                        message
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

            await expect_deleted(
                socket,
                expected
            )

            await assert_no_event(socket)

    asyncio.run(run())


@pytest.mark.parametrize(
    "user,expected_code",
    [
        ("bob", 403),
        ("charlie", 404)
    ]
)
def test_rd05_unauthorized_deletion(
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
            accounts["alice"]["access_token"]
        ) as socket:

            await ready(socket)

            response = delete_message(
                client,
                accounts[user],
                message
            )

            assert (
                response.status_code
                == expected_code
            )

            await assert_no_event(socket)

    asyncio.run(run())


def test_rd06_removed_member(
    client, accounts, group_chat
):

    message = send_message(
        client,
        accounts["alice"],
        group_chat
    )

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

            response = delete_message(
                client,
                accounts["alice"],
                message
            )

            assert response.status_code == 200

            await assert_no_event(socket)

    asyncio.run(run())


def test_rd07_multiple_devices(
    client, accounts, private_chat
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    async def run():

        async with AsyncExitStack() as stack:

            sockets = []

            for name in ("alice", "alice", "bob", "bob"):

                socket = await stack.enter_async_context(
                    open_socket(
                        accounts[name]["access_token"]
                    )
                )

                await ready(socket)

                sockets.append(socket)

            response = delete_message(
                client,
                accounts["alice"],
                message
            )

            assert response.status_code == 200

            for socket in sockets:

                await expect_deleted(
                    socket,
                    response.json()
                )

    asyncio.run(run())


def test_rd08_revoked_session(
    client, accounts, private_chat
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

            response = client.post(
                f"{PREFIX}/auth/logout",
                headers=headers(accounts["bob"])
            )

            assert response.status_code == 200

            response = delete_message(
                client,
                accounts["alice"],
                message
            )

            assert response.status_code == 200

            with pytest.raises(asyncio.TimeoutError):

                await asyncio.wait_for(
                    socket.recv(),
                    timeout=0.5
                )

    asyncio.run(run())


def test_rd09_offline_deletion_persistence(
    client, accounts, private_chat
):

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    response = delete_message(
        client,
        accounts["alice"],
        message
    )

    assert response.status_code == 200

    deleted = response.json()

    assert deleted["content"] is None

    assert deleted["deleted_at"] is not None

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=headers(accounts["bob"])
    )

    assert response.status_code == 200

    assert response.json() == deleted
