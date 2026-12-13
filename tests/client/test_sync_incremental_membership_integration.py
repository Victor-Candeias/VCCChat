"""Real incremental membership reconciliation tests."""

import asyncio

import pytest

from Client.rest import RestClient, RestHTTPError
from Client.storage import LocalStorage
from Client.sync import SyncClient

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    participants,
    create_chat,
    send_message,
    synchronize,
    read_cache,
    delete_resource
)

from tests.client.test_sync_incremental_integration import (
    incremental,
    message_contents
)

from tests.client.test_sync_incremental_message_status_integration import (
    assert_test_environment
)

from tests.client.test_sync_incremental_concurrency import (
    assert_integrity
)


async def add_member(rest, owner, conversation_id, user):

    assert_test_environment(rest.config)

    result = await rest.post(
        f"/conversations/{conversation_id}/members",
        payload={"user_id": user["id"]},
        access_token=owner["token"]
    )

    assert result["conversation_id"] == conversation_id
    assert result["user_id"] == user["id"]
    assert result["role"] == "member"

    return result


async def remove_member(rest, owner, conversation_id, user):

    assert_test_environment(rest.config)

    await delete_resource(
        rest.config,
        f"/conversations/{conversation_id}/members/{user['id']}",
        owner["token"]
    )


async def assert_inaccessible(rest, user, conversation_id):

    for path in (
        f"/conversations/{conversation_id}",
        f"/sync/conversations/{conversation_id}/messages"
    ):

        with pytest.raises(RestHTTPError) as error:

            await rest.get(
                path,
                access_token=user["token"]
            )

        assert error.value.status_code == 404


async def conversation_events(
    rest, user, checkpoint, conversation_id
):

    sync = SyncClient(rest)

    cursor = checkpoint.cursor
    events = []

    for _ in range(100):

        page = await sync.get_changes(
            access_token=user["token"],
            cursor=cursor
        )

        events.extend(
            item
            for item in page.items
            if item.conversation_id == conversation_id
        )

        if not page.has_more:

            return events

        cursor = page.next_cursor

    pytest.fail("Unexpected number of feed pages")


async def assert_authorized_snapshot(
    rest, user, conversation_id
):

    cache = await read_cache(rest.config, user)

    assert conversation_id in cache

    local = cache[conversation_id]

    remote = await SyncClient(
        rest
    ).collect_conversation_snapshot(
        conversation_id=conversation_id,
        access_token=user["token"]
    )

    assert remote is not None

    assert local["conversation"] == remote["conversation"]

    remote_messages = {
        item["message"]["id"]: item
        for item in remote["messages"]
    }

    assert set(local["messages"]) == set(remote_messages)

    for message_id, item in local["messages"].items():

        expected = remote_messages[message_id]

        assert item["message"] == expected["message"]

        local_statuses = {
            status["id"]: status
            for status in item["statuses"]
        }

        remote_statuses = {
            status["id"]: status
            for status in expected["statuses"]
        }

        assert len(local_statuses) == len(item["statuses"])

        assert local_statuses == remote_statuses

    return local


async def assert_removal_persisted(
    config, user, conversation_id
):

    storage = LocalStorage(config)

    cache = await read_cache(config, user)

    assert conversation_id not in cache

    assert await storage.get_conversation(
        user["account_id"],
        conversation_id
    ) is None

    assert await storage.list_messages(
        user["account_id"],
        conversation_id
    ) == []

    await assert_integrity(storage)


def test_incremental_real_new_member(config):

    async def run():

        assert_test_environment(config)

        async with RestClient(config) as rest:

            async with participants(rest, 4) as users:

                owner, member_a, member_b, newcomer = users

                conversation = await create_chat(
                    rest,
                    owner,
                    [member_a, member_b],
                    group=True
                )

                conversation_id = conversation["id"]

                await send_message(
                    rest,
                    owner,
                    conversation,
                    "Before admission"
                )

                previous = await synchronize(
                    rest, newcomer
                )

                assert await read_cache(
                    config, newcomer
                ) == {}

                await assert_inaccessible(
                    rest, newcomer, conversation_id
                )

                await add_member(
                    rest, owner, conversation_id, newcomer
                )

                await send_message(
                    rest,
                    owner,
                    conversation,
                    "After admission"
                )

                events = await conversation_events(
                    rest,
                    newcomer,
                    previous,
                    conversation_id
                )

                assert any(
                    item.event_type == "conversation.member_added"
                    and item.subject_user_id == newcomer["id"]
                    for item in events
                )

                assert await read_cache(
                    config, newcomer
                ) == {}

                confirmed = await incremental(
                    rest, newcomer, previous
                )

                local = await assert_authorized_snapshot(
                    rest, newcomer, conversation_id
                )

                assert "After admission" in message_contents(local)

                cache = await read_cache(config, newcomer)

                assert set(cache) == {conversation_id}

                await incremental(
                    rest, newcomer, confirmed
                )

                assert await read_cache(
                    config, newcomer
                ) == cache

                await assert_integrity(LocalStorage(config))

    asyncio.run(run())


@pytest.mark.parametrize(
    "sync_while_removed",
    [True, False],
    ids=[
        "remove-sync-readmit",
        "remove-and-readmit-between-syncs"
    ]
)
def test_incremental_real_member_readmission(
    config,
    sync_while_removed
):

    async def run():

        assert_test_environment(config)

        async with RestClient(config) as rest:

            async with participants(rest, 3) as users:

                owner, remaining, removed = users

                conversation = await create_chat(
                    rest,
                    owner,
                    [remaining, removed],
                    group=True
                )

                conversation_id = conversation["id"]

                unaffected = await create_chat(
                    rest, owner, [removed]
                )

                unaffected_id = unaffected["id"]

                await send_message(
                    rest,
                    owner,
                    conversation,
                    "Before removal"
                )

                await send_message(
                    rest,
                    owner,
                    unaffected,
                    "Unrelated private message"
                )

                checkpoints = {
                    user["id"]: await synchronize(rest, user)
                    for user in users
                }

                previous = checkpoints[removed["id"]]

                old_cache = await read_cache(
                    config, removed
                )

                assert set(old_cache) == {
                    conversation_id,
                    unaffected_id
                }

                assert message_contents(
                    old_cache[conversation_id]
                ) == {"Before removal"}

                await remove_member(
                    rest, owner, conversation_id, removed
                )

                await send_message(
                    rest,
                    owner,
                    conversation,
                    "While excluded"
                )

                await assert_inaccessible(
                    rest, removed, conversation_id
                )

                events = await conversation_events(
                    rest,
                    removed,
                    previous,
                    conversation_id
                )

                assert [
                    item.event_type for item in events
                ] == ["conversation.member_removed"]

                assert events[0].subject_user_id == removed["id"]

                assert await read_cache(
                    config, removed
                ) == old_cache

                if sync_while_removed:

                    previous = await incremental(
                        rest, removed, previous
                    )

                    await assert_removal_persisted(
                        config, removed, conversation_id
                    )

                    assert await read_cache(
                        config, removed
                    ) == {
                        unaffected_id: old_cache[unaffected_id]
                    }

                    await send_message(
                        rest,
                        owner,
                        conversation,
                        "Still excluded"
                    )

                    assert await conversation_events(
                        rest,
                        removed,
                        previous,
                        conversation_id
                    ) == []

                    previous = await incremental(
                        rest, removed, previous
                    )

                    await assert_removal_persisted(
                        config, removed, conversation_id
                    )

                # Remaining members retain their access.

                for user in (owner, remaining):

                    checkpoints[user["id"]] = await incremental(
                        rest,
                        user,
                        checkpoints[user["id"]]
                    )

                    local = await assert_authorized_snapshot(
                        rest, user, conversation_id
                    )

                    assert "While excluded" in message_contents(local)

                # Restore membership and create a new event.

                await add_member(
                    rest, owner, conversation_id, removed
                )

                await send_message(
                    rest,
                    owner,
                    conversation,
                    "After readmission"
                )

                events = await conversation_events(
                    rest,
                    removed,
                    previous,
                    conversation_id
                )

                expected_types = (
                    [
                        "conversation.member_added",
                        "message.created"
                    ]
                    if sync_while_removed
                    else [
                        "conversation.member_removed",
                        "conversation.member_added",
                        "message.created"
                    ]
                )

                assert [
                    item.event_type for item in events
                ] == expected_types

                for user in users:

                    checkpoint = (
                        previous
                        if user is removed
                        else checkpoints[user["id"]]
                    )

                    checkpoints[user["id"]] = await incremental(
                        rest, user, checkpoint
                    )

                    local = await assert_authorized_snapshot(
                        rest, user, conversation_id
                    )

                    assert "After readmission" in message_contents(local)

                recovered = await read_cache(
                    config, removed
                )

                assert set(recovered) == {
                    conversation_id,
                    unaffected_id
                }

                assert recovered[unaffected_id] == (
                    old_cache[unaffected_id]
                )

                await incremental(
                    rest,
                    removed,
                    checkpoints[removed["id"]]
                )

                assert await read_cache(
                    config, removed
                ) == recovered

                await assert_integrity(LocalStorage(config))

    asyncio.run(run())
