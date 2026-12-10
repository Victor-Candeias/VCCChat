"""Real incremental message status synchronization tests."""

import asyncio

import pytest

from Client.rest import RestClient
from Client.storage import LocalStorage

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
    incremental
)

from tests.client.test_sync_incremental_concurrency import (
    assert_integrity
)


def assert_test_environment(config):

    assert config.test_mode is True

    assert config.base_url == (
        "http://127.0.0.1:8001"
    )


async def prepare_message(
    config,
    rest,
    users
):

    owner = users[0]

    conversation = await create_chat(
        rest,
        owner,
        users[1:],
        group=len(users) > 2
    )

    conversation_id = conversation["id"]

    await send_message(
        rest,
        owner,
        conversation,
        "Incremental status test message"
    )

    checkpoints = {}

    for user in users:

        checkpoints[user["id"]] = (
            await synchronize(rest, user)
        )

    cache = await read_cache(
        config,
        owner
    )

    messages = cache[
        conversation_id
    ]["messages"]

    assert len(messages) == 1

    message_id = next(iter(messages))

    return (
        conversation_id,
        message_id,
        checkpoints
    )


async def get_item(
    config,
    user,
    conversation_id,
    message_id
):

    cache = await read_cache(
        config,
        user
    )

    assert set(cache) == {
        conversation_id
    }

    messages = cache[
        conversation_id
    ]["messages"]

    assert set(messages) == {
        message_id
    }

    item = messages[message_id]

    assert item["message"]["id"] == (
        message_id
    )

    return item


def statuses_by_user(item):

    statuses = item["statuses"]

    indexed = {
        status["user_id"]: status
        for status in statuses
    }

    assert len(indexed) == len(statuses)

    assert len({
        status["id"]
        for status in statuses
    }) == len(statuses)

    return indexed


def assert_status(status, expected):

    assert status["status"] == expected

    if expected == "sent":

        assert status["delivered_at"] is None

        assert status["read_at"] is None

    elif expected == "delivered":

        assert status["delivered_at"] is not None

        assert status["read_at"] is None

    elif expected == "read":

        assert status["delivered_at"] is not None

        assert status["read_at"] is not None

    else:

        pytest.fail("Unknown expected status")


async def confirm_status(
    rest,
    user,
    message_id,
    operation
):

    assert_test_environment(rest.config)

    assert operation in {
        "delivered",
        "read"
    }

    return await rest.post(
        f"/messages/{message_id}/{operation}",
        payload={},
        access_token=user["token"]
    )


@pytest.mark.parametrize(
    "direct_read",
    [False, True],
    ids=[
        "delivered-then-read",
        "direct-read"
    ]
)
def test_incremental_real_message_status(
    config,
    direct_read
):

    async def run():

        assert_test_environment(config)

        async with RestClient(config) as rest:

            async with participants(
                rest, 2
            ) as users:

                owner, recipient = users

                (
                    conversation_id,
                    message_id,
                    checkpoints
                ) = await prepare_message(
                    config,
                    rest,
                    users
                )

                initial_status_ids = {}

                for user in users:

                    item = await get_item(
                        config,
                        user,
                        conversation_id,
                        message_id
                    )

                    statuses = statuses_by_user(
                        item
                    )

                    assert set(statuses) == {
                        recipient["id"]
                    }

                    status = statuses[
                        recipient["id"]
                    ]

                    assert_status(
                        status,
                        "sent"
                    )

                    initial_status_ids[user["id"]] = (
                        status["id"]
                    )

                operations = (
                    ["read"]
                    if direct_read
                    else ["delivered", "read"]
                )

                delivered_timestamps = {}

                for operation in operations:

                    old_cache = {}

                    for user in users:

                        old_cache[user["id"]] = (
                            await read_cache(
                                config,
                                user
                            )
                        )

                    response = await confirm_status(
                        rest,
                        recipient,
                        message_id,
                        operation
                    )

                    assert_status(
                        response,
                        operation
                    )

                    for user in users:

                        # The local cache must not change
                        # until incremental sync is executed.

                        assert await read_cache(
                            config,
                            user
                        ) == old_cache[user["id"]]

                        checkpoints[user["id"]] = (
                            await incremental(
                                rest,
                                user,
                                checkpoints[user["id"]]
                            )
                        )

                        item = await get_item(
                            config,
                            user,
                            conversation_id,
                            message_id
                        )

                        statuses = statuses_by_user(
                            item
                        )

                        assert set(statuses) == {
                            recipient["id"]
                        }

                        status = statuses[
                            recipient["id"]
                        ]

                        assert_status(
                            status,
                            operation
                        )

                        assert status["id"] == (
                            initial_status_ids[
                                user["id"]
                            ]
                        )

                        assert status["message_id"] == (
                            message_id
                        )

                        assert item["message"]["content"] == (
                            "Incremental status test message"
                        )

                        if operation == "delivered":

                            delivered_timestamps[
                                user["id"]
                            ] = status["delivered_at"]

                        elif not direct_read:

                            assert status["delivered_at"] == (
                                delivered_timestamps[
                                    user["id"]
                                ]
                            )

                # Repeated synchronization must not
                # duplicate messages or their statuses.

                for user in users:

                    before = await read_cache(
                        config,
                        user
                    )

                    await incremental(
                        rest,
                        user,
                        checkpoints[user["id"]]
                    )

                    assert await read_cache(
                        config,
                        user
                    ) == before

                await assert_integrity(
                    LocalStorage(config)
                )

    asyncio.run(run())


def test_incremental_real_group_status_visibility(
    config
):

    async def run():

        assert_test_environment(config)

        async with RestClient(config) as rest:

            async with participants(
                rest, 3
            ) as users:

                owner, recipient_a, recipient_b = users

                (
                    conversation_id,
                    message_id,
                    checkpoints
                ) = await prepare_message(
                    config,
                    rest,
                    users
                )

                await confirm_status(
                    rest,
                    recipient_a,
                    message_id,
                    "delivered"
                )

                await confirm_status(
                    rest,
                    recipient_b,
                    message_id,
                    "read"
                )

                for user in users:

                    checkpoints[user["id"]] = (
                        await incremental(
                            rest,
                            user,
                            checkpoints[user["id"]]
                        )
                    )

                    item = await get_item(
                        config,
                        user,
                        conversation_id,
                        message_id
                    )

                    statuses = statuses_by_user(
                        item
                    )

                    if user is owner:

                        assert set(statuses) == {
                            recipient_a["id"],
                            recipient_b["id"]
                        }

                        assert_status(
                            statuses[recipient_a["id"]],
                            "delivered"
                        )

                        assert_status(
                            statuses[recipient_b["id"]],
                            "read"
                        )

                    elif user is recipient_a:

                        assert set(statuses) == {
                            recipient_a["id"]
                        }

                        assert_status(
                            statuses[recipient_a["id"]],
                            "delivered"
                        )

                    else:

                        assert set(statuses) == {
                            recipient_b["id"]
                        }

                        assert_status(
                            statuses[recipient_b["id"]],
                            "read"
                        )

                await confirm_status(
                    rest,
                    recipient_a,
                    message_id,
                    "read"
                )

                for user in users:

                    checkpoints[user["id"]] = (
                        await incremental(
                            rest,
                            user,
                            checkpoints[user["id"]]
                        )
                    )

                    item = await get_item(
                        config,
                        user,
                        conversation_id,
                        message_id
                    )

                    statuses = statuses_by_user(item)

                    expected_users = (
                        {
                            recipient_a["id"],
                            recipient_b["id"]
                        }
                        if user is owner
                        else {user["id"]}
                    )

                    assert set(statuses) == (
                        expected_users
                    )

                    for status in statuses.values():

                        assert_status(
                            status,
                            "read"
                        )

                await assert_integrity(
                    LocalStorage(config)
                )

    asyncio.run(run())


def test_incremental_real_deleted_message(
    config
):

    async def run():

        assert_test_environment(config)

        async with RestClient(config) as rest:

            async with participants(
                rest, 2
            ) as users:

                owner, recipient = users

                (
                    conversation_id,
                    message_id,
                    checkpoints
                ) = await prepare_message(
                    config,
                    rest,
                    users
                )

                original_messages = {}

                for user in users:

                    item = await get_item(
                        config,
                        user,
                        conversation_id,
                        message_id
                    )

                    message = item["message"]

                    assert message["deleted_at"] is None

                    assert message["content"] == (
                        "Incremental status test message"
                    )

                    original_messages[user["id"]] = (
                        message
                    )

                await delete_resource(
                    config,
                    f"/messages/{message_id}",
                    owner["token"]
                )

                for user in users:

                    before = await get_item(
                        config,
                        user,
                        conversation_id,
                        message_id
                    )

                    assert before["message"] == (
                        original_messages[user["id"]]
                    )

                    checkpoints[user["id"]] = (
                        await incremental(
                            rest,
                            user,
                            checkpoints[user["id"]]
                        )
                    )

                    item = await get_item(
                        config,
                        user,
                        conversation_id,
                        message_id
                    )

                    message = item["message"]

                    assert message["id"] == message_id

                    assert message["content"] is None

                    assert message["deleted_at"] is not None

                    original = original_messages[
                        user["id"]
                    ]

                    for field in (
                        "id",
                        "conversation_id",
                        "sender_id",
                        "client_message_id",
                        "created_at"
                    ):

                        assert message[field] == (
                            original[field]
                        )

                    # Validate the persisted tombstone
                    # after a second synchronization.

                    checkpoints[user["id"]] = (
                        await incremental(
                            rest,
                            user,
                            checkpoints[user["id"]]
                        )
                    )

                    repeated = await get_item(
                        config,
                        user,
                        conversation_id,
                        message_id
                    )

                    assert repeated == item

                await assert_integrity(
                    LocalStorage(config)
                )

    asyncio.run(run())
