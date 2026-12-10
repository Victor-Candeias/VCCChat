"""Security and account isolation tests for incremental sync."""

import asyncio

from dataclasses import replace

import httpx
import pytest

from Client.auth import (
    AuthClient,
    AuthStateError
)

from Client.rest import (
    RestClient,
    RestProtocolError
)

from Client.storage import LocalStorage

from Client.sync import (
    SyncEngine,
    SyncClient,
    IncrementalPageResult,
    ReconciledPage
)

from tests.client.test_sync_affected import (
    entity_id,
    event
)

from tests.client.test_sync_reconciliation import (
    TIMESTAMP,
    make_config,
    conversation_payload
)

from tests.client.test_sync_conversation_snapshot import (
    message_page
)

from tests.client.test_sync_reconciled_page import (
    conversation_path,
    messages_path,
    snapshot_message
)

from tests.client.test_sync_incremental_atomic import (
    CURSOR,
    NEXT_CURSOR,
    OTHER_CURSOR,
    CHANGES_PATH,
    environment,
    feed_payload,
    read_cache,
    seed,
    snapshot
)

from tests.client.test_sync_incremental_concurrency import (
    assert_integrity
)

from tests.client.test_sync_incremental_session import (
    session_environment
)


PASSWORD = "test-security-password-123"

USER_A = entity_id(901)

USER_B = entity_id(902)


def authenticated_transport(
    handler,
    *,
    user_id,
    username,
    access_token
):

    async def transport(request):

        path = request.url.path

        if path == "/api/v1/auth/login":

            assert request.method == "POST"

            return httpx.Response(
                200,
                json={
                    "access_token": access_token,
                    "refresh_token": "r" * 64,
                    "token_type": "bearer",
                    "expires_in": 900
                }
            )

        assert request.headers["Authorization"] == (
            f"Bearer {access_token}"
        )

        if path == "/api/v1/users/me":

            assert request.method == "GET"

            return httpx.Response(
                200,
                json={
                    "id": user_id,
                    "username": username,
                    "email": f"{username}@example.com",
                    "display_name": username,
                    "is_active": True,
                    "created_at": TIMESTAMP
                }
            )

        if path == "/api/v1/auth/logout":

            assert request.method == "POST"

            return httpx.Response(
                200,
                json={"status": "logged_out"}
            )

        return await handler(request)

    return httpx.MockTransport(transport)


@pytest.mark.parametrize(
    "mode",
    [
        "different-users",
        "different-servers"
    ]
)
def test_incremental_security_account_isolation(
    tmp_path,
    mode
):

    async def run():

        requests_a = []

        config_a = make_config(
            tmp_path,
            page_size=2
        )

        if mode == "different-servers":

            config_b = replace(
                config_a,
                base_url="https://second.example.invalid",
                test_mode=False
            )

            user_b = USER_A

            username_b = "account-a"

        else:

            config_b = config_a

            user_b = USER_B

            username_b = "account-b"

        assert config_a.database_path == (
            config_b.database_path
        )

        async def handler_a(request):

            assert request.method == "GET"

            path = request.url.path

            requests_a.append(path)

            if path == CHANGES_PATH:

                assert dict(request.url.params) == {
                    "cursor": CURSOR,
                    "limit": "2"
                }

                return httpx.Response(
                    200,
                    json=feed_payload([
                        event(1),
                        event(
                            2,
                            "conversation.member_removed"
                        )
                    ])
                )

            if path == conversation_path(1):

                return httpx.Response(
                    200,
                    json=conversation_payload(
                        entity_id(1)
                    )
                )

            if path == messages_path(1):

                return httpx.Response(
                    200,
                    json=message_page([
                        snapshot_message(1, 10)
                    ])
                )

            if path == conversation_path(2):

                return httpx.Response(404)

            pytest.fail("Unexpected REST path")

        async def handler_b(request):

            pytest.fail(
                "Unexpected synchronization of account B"
            )

        transport_a = authenticated_transport(
            handler_a,
            user_id=USER_A,
            username="account-a",
            access_token="test-security-token-a"
        )

        transport_b = authenticated_transport(
            handler_b,
            user_id=user_b,
            username=username_b,
            access_token="test-security-token-b"
        )

        async with (
            RestClient(
                config_a,
                transport=transport_a
            ) as rest_a,
            RestClient(
                config_b,
                transport=transport_b
            ) as rest_b
        ):

            auth_a = AuthClient(
                rest_a,
                persist_local_account=True
            )

            auth_b = AuthClient(
                rest_b,
                persist_local_account=True
            )

            try:

                session_a = await auth_a.login(
                    "account-a",
                    PASSWORD
                )

                session_b = await auth_b.login(
                    username_b,
                    PASSWORD
                )

                account_a = session_a.account_id

                account_b = session_b.account_id

                assert account_a != account_b

                storage_a = LocalStorage(config_a)

                storage_b = LocalStorage(config_b)

                old_a, previous_a = await seed(
                    storage_a,
                    account_a
                )

                old_b, previous_b = await seed(
                    storage_b,
                    account_b
                )

                # Give account B different content and cursor,
                # while retaining overlapping conversation IDs.

                checkpoint_b = (
                    await storage_b.apply_incremental_page(
                        account_b,
                        expected=previous_b,
                        next_cursor=OTHER_CURSOR,
                        snapshots=[
                            snapshot(1, 20)
                        ],
                        removed_conversation_ids=[]
                    )
                )

                expected_b = [
                    snapshot(1, 20),
                    old_b[1],
                    old_b[2]
                ]

                assert await read_cache(
                    storage_b,
                    account_b
                ) == expected_b

                engine = SyncEngine(
                    rest_a,
                    auth_a
                )

                # A checkpoint from another account must
                # never be used to request changes.

                async with auth_a.local_session(
                    rest=rest_a
                ) as (
                    active_session,
                    active_storage
                ):

                    with pytest.raises(
                        AuthStateError,
                        match="checkpoint account mismatch"
                    ):

                        await engine._sync_incremental_page(
                            active_session,
                            active_storage,
                            checkpoint_b
                        )

                assert requests_a == []

                confirmed = (
                    await engine.incremental_sync()
                )

                assert confirmed.account_id == (
                    account_a
                )

                assert confirmed.cursor == NEXT_CURSOR

                assert confirmed.revision == (
                    previous_a.revision + 1
                )

                assert await storage_a.get_checkpoint(
                    account_a
                ) == confirmed

                assert await read_cache(
                    storage_a,
                    account_a
                ) == [
                    snapshot(1, 10),
                    old_a[2]
                ]

                # Account B must retain its own data,
                # including the conversation removed from A.

                assert await storage_b.get_checkpoint(
                    account_b
                ) == checkpoint_b

                assert await read_cache(
                    storage_b,
                    account_b
                ) == expected_b

                assert await storage_b.get_conversation(
                    account_b,
                    entity_id(2)
                ) is not None

                assert requests_a == [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1),
                    conversation_path(2)
                ]

                await assert_integrity(storage_a)

                await assert_integrity(storage_b)

            finally:

                try:

                    if auth_b.session is not None:

                        await auth_b.logout()

                finally:

                    if auth_a.session is not None:

                        await auth_a.logout()

    asyncio.run(run())


@pytest.mark.parametrize(
    "case",
    [
        "invalid-next-cursor",
        "wrong-conversation",
        "wrong-message-conversation"
    ]
)
def test_incremental_security_invalid_data(
    tmp_path,
    case
):

    async def handler(request):

        path = request.url.path

        if path == CHANGES_PATH:

            return httpx.Response(
                200,
                json=feed_payload(
                    [event(1)],
                    next_cursor=(
                        None
                        if case == "invalid-next-cursor"
                        else NEXT_CURSOR
                    )
                )
            )

        if path == conversation_path(1):

            return httpx.Response(
                200,
                json=conversation_payload(
                    entity_id(
                        2
                        if case == "wrong-conversation"
                        else 1
                    )
                )
            )

        if path == messages_path(1):

            assert case == (
                "wrong-message-conversation"
            )

            return httpx.Response(
                200,
                json=message_page([
                    snapshot_message(2, 10)
                ])
            )

        pytest.fail("Unexpected REST path")

    async def run():

        async with environment(
            tmp_path,
            handler
        ) as (
            engine,
            storage,
            account_id
        ):

            old, previous = await seed(
                storage,
                account_id
            )

            with pytest.raises(RestProtocolError):

                await engine.incremental_sync()

            assert await storage.get_checkpoint(
                account_id
            ) == previous

            assert await read_cache(
                storage,
                account_id
            ) == old

            await assert_integrity(storage)

    asyncio.run(run())


def test_incremental_security_sensitive_repr(
    tmp_path
):

    async def handler(request):

        assert request.url.path == CHANGES_PATH

        return httpx.Response(
            200,
            json=feed_payload([
                event(1)
            ])
        )

    async def run():

        async with session_environment(
            tmp_path,
            handler
        ) as (
            engine,
            auth,
            session,
            storage,
            rest
        ):

            _, checkpoint = await seed(
                storage,
                session.account_id
            )

            page = await SyncClient(rest).get_changes(
                access_token=session.tokens.access_token,
                cursor=CURSOR
            )

            reconciled = ReconciledPage(
                next_cursor=NEXT_CURSOR,
                has_more=False,
                snapshots=[
                    snapshot(1, 10)
                ],
                removed_conversation_ids=[
                    entity_id(2)
                ]
            )

            result = IncrementalPageResult(
                checkpoint=checkpoint,
                has_more=False
            )

            representations = [
                repr(session),
                repr(session.tokens),
                repr(checkpoint),
                repr(page),
                repr(page.items[0]),
                repr(reconciled),
                repr(result)
            ]

            sensitive_values = [
                session.tokens.access_token,
                session.tokens.refresh_token,
                CURSOR,
                NEXT_CURSOR,
                entity_id(1),
                entity_id(2),
                "Message 10"
            ]

            for representation in representations:

                for value in sensitive_values:

                    assert value not in representation

    asyncio.run(run())
