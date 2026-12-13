"""Real-server incremental synchronization integration tests."""

import asyncio

import pytest

from Client.rest import RestClient

from Client.storage import LocalStorage

from Client.sync import SyncEngine

from Client.sync_models import parse_checkpoint

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    participants,
    create_chat,
    send_message,
    synchronize,
    read_cache
)

from tests.client.test_sync_incremental_concurrency import (
    assert_integrity
)


async def incremental(rest, user, previous):

    engine = SyncEngine(
        rest,
        user["auth"]
    )

    result = await engine.incremental_sync()

    assert result.account_id == (
        user["account_id"]
    )

    assert result.revision > previous.revision

    assert parse_checkpoint({
        "cursor": result.cursor
    }) == result.cursor

    storage = LocalStorage(rest.config)

    assert await storage.get_checkpoint(
        user["account_id"]
    ) == result

    return result


def message_contents(conversation):

    return {
        item["message"]["content"]
        for item in conversation["messages"].values()
    }


@pytest.mark.parametrize(
    "with_message",
    [False, True],
    ids=[
        "empty-conversation",
        "conversation-with-message"
    ]
)
def test_incremental_real_new_conversation(
    config,
    with_message
):

    async def run():

        assert config.test_mode is True

        assert config.base_url == (
            "http://127.0.0.1:8001"
        )

        async with RestClient(config) as rest:

            async with participants(
                rest, 2
            ) as users:

                owner, recipient = users

                checkpoints = []

                for user in users:

                    checkpoint = await synchronize(
                        rest,
                        user
                    )

                    checkpoints.append(checkpoint)

                    assert await read_cache(
                        config,
                        user
                    ) == {}

                conversation = await create_chat(
                    rest,
                    owner,
                    [recipient]
                )

                conversation_id = conversation["id"]

                content = "New incremental message"

                if with_message:

                    await send_message(
                        rest,
                        owner,
                        conversation,
                        content
                    )

                for index, user in enumerate(users):

                    # Server changes must not appear
                    # in local storage before sync.

                    assert await read_cache(
                        config,
                        user
                    ) == {}

                    await incremental(
                        rest,
                        user,
                        checkpoints[index]
                    )

                    cache = await read_cache(
                        config,
                        user
                    )

                    assert set(cache) == {
                        conversation_id
                    }

                    entry = cache[conversation_id]

                    assert entry["conversation"]["id"] == (
                        conversation_id
                    )

                    assert len(entry["messages"]) == (
                        1 if with_message else 0
                    )

                    assert message_contents(entry) == (
                        {content}
                        if with_message
                        else set()
                    )

                    for item in entry["messages"].values():

                        assert item["message"]["sender_id"] == (
                            owner["id"]
                        )

                        assert item["message"]["conversation_id"] == (
                            conversation_id
                        )

                await assert_integrity(
                    LocalStorage(config)
                )

    asyncio.run(run())


def test_incremental_real_existing_conversation(
    config
):

    async def run():

        assert config.test_mode is True

        assert config.base_url == (
            "http://127.0.0.1:8001"
        )

        async with RestClient(config) as rest:

            async with participants(
                rest, 3
            ) as users:

                owner, recipient, third = users

                affected = await create_chat(
                    rest,
                    owner,
                    [recipient]
                )

                unaffected = await create_chat(
                    rest,
                    owner,
                    [third]
                )

                affected_id = affected["id"]

                unaffected_id = unaffected["id"]

                assert affected_id != unaffected_id

                await send_message(
                    rest,
                    owner,
                    affected,
                    "Initial message"
                )

                await send_message(
                    rest,
                    owner,
                    unaffected,
                    "Unaffected conversation"
                )

                checkpoints = []

                for user in users:

                    checkpoints.append(
                        await synchronize(
                            rest,
                            user
                        )
                    )

                old_owner = await read_cache(
                    config,
                    owner
                )

                old_recipient = await read_cache(
                    config,
                    recipient
                )

                old_third = await read_cache(
                    config,
                    third
                )

                assert set(old_owner) == {
                    affected_id,
                    unaffected_id
                }

                assert set(old_recipient) == {
                    affected_id
                }

                assert set(old_third) == {
                    unaffected_id
                }

                await send_message(
                    rest,
                    owner,
                    affected,
                    "Incremental message from owner"
                )

                await send_message(
                    rest,
                    recipient,
                    affected,
                    "Incremental message from recipient"
                )

                assert await read_cache(
                    config,
                    owner
                ) == old_owner

                expected_contents = {
                    "Initial message",
                    "Incremental message from owner",
                    "Incremental message from recipient"
                }

                for index, user in enumerate(
                    [owner, recipient]
                ):

                    await incremental(
                        rest,
                        user,
                        checkpoints[index]
                    )

                    cache = await read_cache(
                        config,
                        user
                    )

                    entry = cache[affected_id]

                    assert len(entry["messages"]) == 3

                    assert message_contents(entry) == (
                        expected_contents
                    )

                    if user is owner:

                        assert set(cache) == {
                            affected_id,
                            unaffected_id
                        }

                        assert cache[unaffected_id] == (
                            old_owner[unaffected_id]
                        )

                    else:

                        assert set(cache) == {
                            affected_id
                        }

                storage = LocalStorage(config)

                # Updating other accounts must not
                # change the third account's checkpoint.

                assert await storage.get_checkpoint(
                    third["account_id"]
                ) == checkpoints[2]

                assert await read_cache(
                    config,
                    third
                ) == old_third

                # Changes outside the third user's
                # conversations must remain invisible.

                await incremental(
                    rest,
                    third,
                    checkpoints[2]
                )

                assert await read_cache(
                    config,
                    third
                ) == old_third

                await assert_integrity(storage)

    asyncio.run(run())


def test_incremental_real_no_changes(
    config
):

    async def run():

        assert config.test_mode is True

        assert config.base_url == (
            "http://127.0.0.1:8001"
        )

        async with RestClient(config) as rest:

            async with participants(
                rest, 2
            ) as users:

                owner, recipient = users

                conversation = await create_chat(
                    rest,
                    owner,
                    [recipient]
                )

                await send_message(
                    rest,
                    owner,
                    conversation,
                    "Unchanged message"
                )

                previous = await synchronize(
                    rest,
                    owner
                )

                old_cache = await read_cache(
                    config,
                    owner
                )

                assert message_contents(
                    old_cache[conversation["id"]]
                ) == {
                    "Unchanged message"
                }

                for _ in range(2):

                    confirmed = await incremental(
                        rest,
                        owner,
                        previous
                    )

                    assert confirmed.revision == (
                        previous.revision + 1
                    )

                    assert await read_cache(
                        config,
                        owner
                    ) == old_cache

                    # Opaque cursors may have different
                    # encodings for the same logical position.

                    previous = confirmed

                await assert_integrity(
                    LocalStorage(config)
                )

    asyncio.run(run())
