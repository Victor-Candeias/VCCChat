"""Real server integration tests for initial synchronization."""

import asyncio
import sqlite3

from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest

from Client.rest import RestClient, RestHTTPError
from Client.storage import LocalStorage
from Client.sync import SyncClient, SyncEngine
from Client.sync_models import parse_checkpoint

from tests.client.test_auth_integration import (
    config,
    authenticated
)


@asynccontextmanager
async def participants(rest, count):

    async with AsyncExitStack() as stack:

        users = []

        for _ in range(count):

            auth, session, identity = (
                await stack.enter_async_context(
                    authenticated(
                        rest,
                        persist=True
                    )
                )
            )

            users.append({
                "auth": auth,
                "session": session,
                "identity": identity,
                "token": session.tokens.access_token,
                "account_id": session.account_id,
                "id": session.user.id
            })

        yield users


async def create_chat(
    rest,
    owner,
    members,
    *,
    group=False
):

    payload = {
        "type": "group" if group else "private",
        "name": (
            "Integration group"
            if group
            else None
        ),
        "member_ids": [
            member["id"]
            for member in members
        ]
    }

    return await rest.post(
        "/conversations",
        payload=payload,
        access_token=owner["token"]
    )


async def send_message(
    rest,
    sender,
    conversation,
    content
):

    return await rest.post(
        f"/conversations/{conversation['id']}/messages",
        payload={
            "client_message_id": str(uuid4()),
            "message_type": "text",
            "content": content
        },
        access_token=sender["token"]
    )


async def delete_resource(
    config,
    path,
    token
):

    assert config.test_mode is True

    assert config.base_url == "http://127.0.0.1:8001"

    async with httpx.AsyncClient(
        timeout=30.0,
        follow_redirects=False,
        trust_env=False
    ) as client:

        response = await client.delete(
            config.api_url + path,
            headers={
                "Authorization": f"Bearer {token}"
            }
        )

        assert response.status_code in (200, 204)


async def synchronize(rest, user):

    engine = SyncEngine(
        rest,
        user["auth"]
    )

    checkpoint = await engine.full_sync()

    assert checkpoint.account_id == user["account_id"]

    assert parse_checkpoint({
        "cursor": checkpoint.cursor
    }) == checkpoint.cursor

    return checkpoint


async def read_cache(config, user):

    storage = LocalStorage(config)

    await storage.initialize()

    account_id = user["account_id"]

    conversations = await storage.list_conversations(
        account_id
    )

    return {
        conversation["id"]: {
            "conversation": conversation,
            "messages": {
                item["message"]["id"]: item
                for item in await storage.list_messages(
                    account_id,
                    conversation["id"]
                )
            }
        }
        for conversation in conversations
    }


def assert_database_integrity(config):

    with sqlite3.connect(config.database_path) as db:

        assert db.execute(
            "PRAGMA integrity_check"
        ).fetchall() == [("ok",)]

        assert db.execute(
            "PRAGMA foreign_key_check"
        ).fetchall() == []


def test_real_sync_empty_account(config):

    async def run():

        async with RestClient(config) as rest:

            async with participants(rest, 1) as users:

                user = users[0]

                storage = LocalStorage(config)

                before = await storage.get_checkpoint(
                    user["account_id"]
                )

                assert before.cursor is None
                assert before.revision == 0

                result = await synchronize(
                    rest,
                    user
                )

                assert result.revision == 1

                assert await read_cache(
                    config,
                    user
                ) == {}

                assert await storage.get_checkpoint(
                    user["account_id"]
                ) == result

        assert_database_integrity(config)

    asyncio.run(run())


def test_real_sync_multiple_pages(config):

    config = replace(config, page_size=1)

    async def run():

        async with RestClient(config) as rest:

            async with participants(rest, 3) as users:

                alice, bob, charlie = users

                private = await create_chat(
                    rest,
                    alice,
                    [bob]
                )

                group = await create_chat(
                    rest,
                    alice,
                    [bob, charlie],
                    group=True
                )

                expected = {}

                for index in range(3):

                    content = f"Integration message {index}"

                    message = await send_message(
                        rest,
                        alice,
                        private,
                        content
                    )

                    expected[message["id"]] = content

                result = await synchronize(
                    rest,
                    bob
                )

                cache = await read_cache(config, bob)

                assert set(cache) == {
                    private["id"],
                    group["id"]
                }

                messages = cache[
                    private["id"]
                ]["messages"]

                assert set(messages) == set(expected)

                assert {
                    mid: item["message"]["content"]
                    for mid, item in messages.items()
                } == expected

                assert cache[group["id"]]["messages"] == {}

                assert result.revision == 1

                reopened = LocalStorage(config)

                assert await reopened.get_checkpoint(
                    bob["account_id"]
                ) == result

        assert_database_integrity(config)

    asyncio.run(run())


@pytest.mark.parametrize(
    "action",
    ["delivered", "read"]
)
def test_real_sync_message_status(config, action):

    async def run():

        async with RestClient(config) as rest:

            async with participants(rest, 3) as users:

                alice, bob, charlie = users

                group = await create_chat(
                    rest,
                    alice,
                    [bob, charlie],
                    group=True
                )

                message = await send_message(
                    rest,
                    alice,
                    group,
                    "Status integration test"
                )

                await rest.post(
                    f"/messages/{message['id']}/{action}",
                    payload={},
                    access_token=bob["token"]
                )

                await synchronize(rest, alice)

                await synchronize(rest, bob)

                sender_cache = await read_cache(
                    config,
                    alice
                )

                receiver_cache = await read_cache(
                    config,
                    bob
                )

                sender_item = sender_cache[
                    group["id"]
                ]["messages"][message["id"]]

                receiver_item = receiver_cache[
                    group["id"]
                ]["messages"][message["id"]]

                sender_statuses = {
                    status["user_id"]: status
                    for status in sender_item["statuses"]
                }

                receiver_statuses = {
                    status["user_id"]: status
                    for status in receiver_item["statuses"]
                }

                assert bob["id"] in sender_statuses

                assert set(receiver_statuses) == {
                    bob["id"]
                }

                assert sender_statuses[bob["id"]] == (
                    receiver_statuses[bob["id"]]
                )

                status = receiver_statuses[bob["id"]]

                assert status["status"] == action

                assert status["delivered_at"] is not None

                if action == "read":

                    assert status["read_at"] is not None

                else:

                    assert status["read_at"] is None

        assert_database_integrity(config)

    asyncio.run(run())


def test_real_sync_deleted_message(config):

    async def run():

        async with RestClient(config) as rest:

            async with participants(rest, 2) as users:

                alice, bob = users

                chat = await create_chat(
                    rest,
                    alice,
                    [bob]
                )

                message = await send_message(
                    rest,
                    alice,
                    chat,
                    "Content to be deleted"
                )

                first = await synchronize(rest, bob)

                cache = await read_cache(config, bob)

                assert cache[chat["id"]]["messages"][
                    message["id"]
                ]["message"]["content"] == (
                    "Content to be deleted"
                )

                await delete_resource(
                    config,
                    f"/messages/{message['id']}",
                    alice["token"]
                )

                second = await synchronize(rest, bob)

                cache = await read_cache(config, bob)

                recovered = cache[chat["id"]]["messages"][
                    message["id"]
                ]["message"]

                assert recovered["content"] is None

                assert recovered["deleted_at"] is not None

                assert second.revision == (
                    first.revision + 1
                )

        assert_database_integrity(config)

    asyncio.run(run())


def test_real_sync_account_isolation(config):

    async def run():

        async with RestClient(config) as rest:

            async with participants(rest, 3) as users:

                alice, bob, charlie = users

                chat = await create_chat(
                    rest,
                    alice,
                    [bob]
                )

                await send_message(
                    rest,
                    alice,
                    chat,
                    "Private conversation content"
                )

                bob_checkpoint = await synchronize(
                    rest,
                    bob
                )

                bob_cache = await read_cache(
                    config,
                    bob
                )

                assert set(bob_cache) == {chat["id"]}

                charlie_checkpoint = await synchronize(
                    rest,
                    charlie
                )

                assert await read_cache(
                    config,
                    charlie
                ) == {}

                assert (
                    bob_checkpoint.account_id
                    != charlie_checkpoint.account_id
                )

                sync = SyncClient(rest)

                with pytest.raises(RestHTTPError) as error:

                    await sync.list_messages(
                        conversation_id=chat["id"],
                        access_token=charlie["token"]
                    )

                assert error.value.status_code == 404

                storage = LocalStorage(config)

                assert await storage.get_checkpoint(
                    bob["account_id"]
                ) == bob_checkpoint

                assert await read_cache(
                    config,
                    bob
                ) == bob_cache

        assert_database_integrity(config)

    asyncio.run(run())


def test_real_sync_removed_membership(config):

    async def run():

        async with RestClient(config) as rest:

            async with participants(rest, 3) as users:

                alice, bob, charlie = users

                group = await create_chat(
                    rest,
                    alice,
                    [bob, charlie],
                    group=True
                )

                private = await create_chat(
                    rest,
                    alice,
                    [bob]
                )

                await send_message(
                    rest,
                    alice,
                    group,
                    "Group content"
                )

                await send_message(
                    rest,
                    alice,
                    private,
                    "Private content"
                )

                first = await synchronize(rest, bob)

                before = await read_cache(config, bob)

                assert set(before) == {
                    group["id"],
                    private["id"]
                }

                await delete_resource(
                    config,
                    f"/conversations/{group['id']}"
                    f"/members/{bob['id']}",
                    alice["token"]
                )

                second = await synchronize(rest, bob)

                after = await read_cache(config, bob)

                assert set(after) == {
                    private["id"]
                }

                assert after[private["id"]] == (
                    before[private["id"]]
                )

                storage = LocalStorage(config)

                assert await storage.list_messages(
                    bob["account_id"],
                    group["id"]
                ) == []

                assert second.revision == (
                    first.revision + 1
                )

        assert_database_integrity(config)

    asyncio.run(run())


def test_real_sync_checkpoint_recovers_later_changes(config):

    async def run():

        async with RestClient(config) as rest:

            async with participants(rest, 2) as users:

                alice, bob = users

                chat = await create_chat(
                    rest,
                    alice,
                    [bob]
                )

                checkpoint = await synchronize(
                    rest,
                    bob
                )

                message = await send_message(
                    rest,
                    alice,
                    chat,
                    "Created after initial synchronization"
                )

                changes = await rest.get(
                    "/sync/changes",
                    access_token=bob["token"],
                    params={
                        "cursor": checkpoint.cursor,
                        "limit": 100
                    }
                )

                assert any(
                    item["event_type"] == "message.created"
                    and item["conversation_id"] == chat["id"]
                    and item["message_id"] == message["id"]
                    for item in changes["items"]
                )

                assert changes["has_more"] is False

                parse_checkpoint({
                    "cursor": changes["next_cursor"]
                })

                storage = LocalStorage(config)

                # Reading incremental changes must not
                # advance the locally persisted checkpoint.

                assert await storage.get_checkpoint(
                    bob["account_id"]
                ) == checkpoint

                cache = await read_cache(config, bob)

                assert message["id"] not in (
                    cache[chat["id"]]["messages"]
                )

        assert_database_integrity(config)

    asyncio.run(run())
