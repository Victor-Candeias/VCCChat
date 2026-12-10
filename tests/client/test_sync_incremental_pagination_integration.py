"""Real incremental pagination and session recovery tests."""

import asyncio

from dataclasses import replace

import pytest

from Client.auth import AuthClient
from Client.rest import RestClient
from Client.storage import LocalStorage

from Client.sync import (
    SyncClient,
    SyncEngine,
    SyncPageLimitError
)

from tests.client.test_auth_integration import config

from tests.client.test_sync_integration import (
    participants,
    create_chat,
    send_message,
    synchronize,
    read_cache
)

from tests.client.test_sync_incremental_integration import (
    incremental,
    message_contents
)

from tests.client.test_sync_incremental_membership_integration import (
    conversation_events,
    assert_authorized_snapshot
)

from tests.client.test_sync_incremental_message_status_integration import (
    assert_test_environment
)

from tests.client.test_sync_incremental_concurrency import (
    assert_integrity
)


async def prepare_pending_messages(
    rest,
    owner,
    recipient,
    *,
    count=5
):

    conversation = await create_chat(
        rest, owner, [recipient]
    )

    conversation_id = conversation["id"]

    await send_message(
        rest, owner, conversation, "Initial message"
    )

    previous = await synchronize(
        rest, recipient
    )

    old_cache = await read_cache(
        rest.config, recipient
    )

    assert set(old_cache) == {conversation_id}

    assert message_contents(
        old_cache[conversation_id]
    ) == {"Initial message"}

    expected_contents = {"Initial message"}

    for number in range(1, count + 1):

        content = f"Pending message {number}"

        await send_message(
            rest, owner, conversation, content
        )

        expected_contents.add(content)

    assert await read_cache(
        rest.config, recipient
    ) == old_cache

    return (
        conversation,
        previous,
        expected_contents,
        old_cache
    )


async def assert_message_cache(
    rest,
    user,
    conversation_id,
    expected_contents
):

    local = await assert_authorized_snapshot(
        rest, user, conversation_id
    )

    assert message_contents(local) == expected_contents

    assert len(local["messages"]) == len(
        expected_contents
    )

    for item in local["messages"].values():

        assert item["message"]["conversation_id"] == (
            conversation_id
        )

        statuses = item["statuses"]

        assert len({
            status["id"]
            for status in statuses
        }) == len(statuses)

    return local


def test_incremental_real_multiple_pages(config):

    async def run():

        assert_test_environment(config)

        small_config = replace(
            config, page_size=2
        )

        async with RestClient(small_config) as rest:

            async with participants(rest, 2) as users:

                owner, recipient = users

                (
                    conversation,
                    previous,
                    expected_contents,
                    old_cache
                ) = await prepare_pending_messages(
                    rest, owner, recipient
                )

                conversation_id = conversation["id"]

                sync = SyncClient(rest)

                first = await sync.get_changes(
                    access_token=recipient["token"],
                    cursor=previous.cursor
                )

                assert len(first.items) == 2

                assert first.has_more is True

                events = await conversation_events(
                    rest,
                    recipient,
                    previous,
                    conversation_id
                )

                assert len(events) == 5

                assert all(
                    item.event_type == "message.created"
                    for item in events
                )

                assert len({
                    item.message_id for item in events
                }) == 5

                confirmed = await incremental(
                    rest, recipient, previous
                )

                # Five events with page size two:
                # three independently committed pages.

                assert confirmed.revision == (
                    previous.revision + 3
                )

                local = await assert_message_cache(
                    rest,
                    recipient,
                    conversation_id,
                    expected_contents
                )

                assert len(local["messages"]) == 6

                old_message_ids = set(
                    old_cache[conversation_id]["messages"]
                )

                assert old_message_ids.issubset(
                    local["messages"]
                )

                terminal = await sync.get_changes(
                    access_token=recipient["token"],
                    cursor=confirmed.cursor
                )

                assert terminal.items == ()
                assert terminal.has_more is False

                before = await read_cache(
                    small_config, recipient
                )

                repeated = await incremental(
                    rest, recipient, confirmed
                )

                assert repeated.revision == (
                    confirmed.revision + 1
                )

                assert await read_cache(
                    small_config, recipient
                ) == before

                await assert_integrity(
                    LocalStorage(small_config)
                )

    asyncio.run(run())


def test_incremental_real_page_limit_recovery(config):

    async def run():

        assert_test_environment(config)

        small_config = replace(
            config, page_size=2
        )

        async with RestClient(small_config) as rest:

            async with participants(rest, 2) as users:

                owner, recipient = users

                (
                    conversation,
                    previous,
                    expected_contents,
                    _
                ) = await prepare_pending_messages(
                    rest, owner, recipient
                )

                conversation_id = conversation["id"]

                account_id = recipient["account_id"]

                engine = SyncEngine(
                    rest, recipient["auth"]
                )

                storage = LocalStorage(small_config)

                with pytest.raises(SyncPageLimitError):

                    await engine.incremental_sync(
                        max_pages=1
                    )

                confirmed = await storage.get_checkpoint(
                    account_id
                )

                assert confirmed.revision == (
                    previous.revision + 1
                )

                # The conversation snapshot is current,
                # even if pending feed events remain.

                await assert_message_cache(
                    rest,
                    recipient,
                    conversation_id,
                    expected_contents
                )

                remaining = await conversation_events(
                    rest,
                    recipient,
                    confirmed,
                    conversation_id
                )

                assert len(remaining) == 3

                await assert_integrity(storage)

                # Reopen storage and construct a new engine.

                reopened = LocalStorage(small_config)

                await reopened.initialize()

                assert await reopened.get_checkpoint(
                    account_id
                ) == confirmed

                recovered_engine = SyncEngine(
                    rest, recipient["auth"]
                )

                recovered = (
                    await recovered_engine.incremental_sync(
                        max_pages=2
                    )
                )

                assert recovered.revision == (
                    previous.revision + 3
                )

                assert await reopened.get_checkpoint(
                    account_id
                ) == recovered

                assert await conversation_events(
                    rest,
                    recipient,
                    recovered,
                    conversation_id
                ) == []

                await assert_message_cache(
                    rest,
                    recipient,
                    conversation_id,
                    expected_contents
                )

                await assert_integrity(reopened)

    asyncio.run(run())


def test_incremental_real_session_persistence(config):

    async def run():

        assert_test_environment(config)

        small_config = replace(
            config, page_size=2
        )

        async with RestClient(small_config) as rest:

            async with participants(rest, 2) as users:

                owner, recipient = users

                conversation = await create_chat(
                    rest, owner, [recipient]
                )

                conversation_id = conversation["id"]

                await send_message(
                    rest,
                    owner,
                    conversation,
                    "Before logout"
                )

                previous = await synchronize(
                    rest, recipient
                )

                old_cache = await read_cache(
                    small_config, recipient
                )

                account_id = recipient["account_id"]

                identity = recipient["identity"]

                assert await recipient["auth"].logout() is True

                assert recipient["auth"].session is None

                expected_contents = {
                    "Before logout"
                }

                for number in range(1, 4):

                    content = f"Offline message {number}"

                    await send_message(
                        rest, owner, conversation, content
                    )

                    expected_contents.add(content)

                reopened = LocalStorage(small_config)

                await reopened.initialize()

                assert await reopened.get_checkpoint(
                    account_id
                ) == previous

                assert await read_cache(
                    small_config, recipient
                ) == old_cache

                # New REST transport, authentication
                # instance and synchronization engine.

                async with RestClient(
                    small_config
                ) as new_rest:

                    new_auth = AuthClient(
                        new_rest,
                        persist_local_account=True
                    )

                    try:

                        new_session = await new_auth.login(
                            identity["username"],
                            identity["password"]
                        )

                        assert new_session.user.id == (
                            recipient["id"]
                        )

                        assert new_session.account_id == (
                            account_id
                        )

                        resumed_user = dict(
                            recipient,
                            auth=new_auth,
                            session=new_session,
                            token=new_session.tokens.access_token,
                            account_id=new_session.account_id
                        )

                        assert await reopened.get_checkpoint(
                            account_id
                        ) == previous

                        confirmed = await incremental(
                            new_rest,
                            resumed_user,
                            previous
                        )

                        # Three pending events, two pages.

                        assert confirmed.revision == (
                            previous.revision + 2
                        )

                        local = await assert_message_cache(
                            new_rest,
                            resumed_user,
                            conversation_id,
                            expected_contents
                        )

                        assert len(local["messages"]) == 4

                        assert await conversation_events(
                            new_rest,
                            resumed_user,
                            confirmed,
                            conversation_id
                        ) == []

                        await assert_integrity(reopened)

                    finally:

                        if new_auth.session is not None:

                            await new_auth.logout()

                # Persisted data must survive another logout.

                assert await reopened.get_checkpoint(
                    account_id
                ) == confirmed

                final_cache = await read_cache(
                    small_config, recipient
                )

                assert message_contents(
                    final_cache[conversation_id]
                ) == expected_contents

                await assert_integrity(reopened)

    asyncio.run(run())
