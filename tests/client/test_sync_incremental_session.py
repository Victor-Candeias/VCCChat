"""Session lifecycle tests for incremental synchronization."""

import asyncio

from contextlib import asynccontextmanager

import httpx
import pytest

from Client.auth import AuthStateError

from Client.rest import RestClient

from Client.storage import LocalStorage

from Client.sync import SyncEngine

from tests.client.test_sync import (
    ENGINE_USERNAME,
    ENGINE_PASSWORD,
    engine_login,
    engine_transport
)

from tests.client.test_sync_affected import (
    entity_id,
    event
)

from tests.client.test_sync_reconciliation import (
    make_config,
    conversation_payload
)

from tests.client.test_sync_reconciled_page import (
    conversation_path,
    messages_path,
    snapshot_message
)

from tests.client.test_sync_conversation_snapshot import (
    message_page
)

from tests.client.test_sync_incremental_atomic import (
    CURSOR,
    NEXT_CURSOR,
    OTHER_CURSOR,
    CHANGES_PATH,
    feed_payload,
    read_cache,
    seed,
    snapshot
)

from tests.client.test_sync_incremental_concurrency import (
    TIMEOUT,
    wait_event,
    cleanup_tasks,
    assert_integrity
)


LOGOUT_PATH = "/api/v1/auth/logout"


@asynccontextmanager
async def session_environment(
    tmp_path,
    handler,
    *,
    persist=True,
    logout_hook=None
):

    config = make_config(
        tmp_path,
        page_size=2
    )

    authenticated_handler = engine_transport(
        handler
    )

    async def transport_handler(request):

        if (
            request.url.path == LOGOUT_PATH
            and logout_hook is not None
        ):

            await logout_hook()

        return await authenticated_handler(
            request
        )

    async with RestClient(
        config,
        transport=httpx.MockTransport(
            transport_handler
        )
    ) as rest:

        auth, session = await engine_login(
            rest,
            persist=persist
        )

        storage = LocalStorage(config)

        try:

            yield (
                SyncEngine(rest, auth),
                auth,
                session,
                storage,
                rest
            )

        finally:

            if auth.session is not None:

                await auth.logout()


@pytest.mark.parametrize(
    "queued_sync",
    [False, True],
    ids=[
        "logout-waits",
        "queued-sync-rejected"
    ]
)
def test_incremental_session_logout_serialization(
    tmp_path,
    queued_sync
):

    async def run():

        feed_started = asyncio.Event()

        feed_release = asyncio.Event()

        logout_attempting = asyncio.Event()

        second_attempting = asyncio.Event()

        requests = []

        async def handler(request):

            assert request.url.path == CHANGES_PATH

            requests.append(CHANGES_PATH)

            assert len(requests) == 1

            feed_started.set()

            await feed_release.wait()

            return httpx.Response(
                200,
                json=feed_payload([])
            )

        async def logout_hook():

            requests.append(LOGOUT_PATH)

        async with session_environment(
            tmp_path,
            handler,
            logout_hook=logout_hook
        ) as (
            engine,
            auth,
            session,
            storage,
            rest
        ):

            account_id = session.account_id

            old, previous = await seed(
                storage,
                account_id
            )

            sync_task = None

            logout_task = None

            second_task = None

            async def logout_operation():

                logout_attempting.set()

                return await auth.logout()

            async def second_operation():

                second_attempting.set()

                return await engine.incremental_sync()

            try:

                sync_task = asyncio.create_task(
                    engine.incremental_sync()
                )

                await wait_event(feed_started)

                logout_task = asyncio.create_task(
                    logout_operation()
                )

                await wait_event(
                    logout_attempting
                )

                assert not logout_task.done()

                assert auth.session is session

                if queued_sync:

                    second_task = asyncio.create_task(
                        second_operation()
                    )

                    await wait_event(
                        second_attempting
                    )

                    assert not second_task.done()

                assert requests == [CHANGES_PATH]

                assert await storage.get_checkpoint(
                    account_id
                ) == previous

                feed_release.set()

                confirmed = await asyncio.wait_for(
                    sync_task,
                    timeout=TIMEOUT
                )

                assert confirmed.cursor == NEXT_CURSOR

                assert confirmed.revision == (
                    previous.revision + 1
                )

                assert await asyncio.wait_for(
                    logout_task,
                    timeout=TIMEOUT
                ) is True

                assert auth.session is None

                if second_task is not None:

                    with pytest.raises(AuthStateError):

                        await asyncio.wait_for(
                            second_task,
                            timeout=TIMEOUT
                        )

                assert requests == [
                    CHANGES_PATH,
                    LOGOUT_PATH
                ]

                assert await storage.get_checkpoint(
                    account_id
                ) == confirmed

                assert await read_cache(
                    storage,
                    account_id
                ) == old

                await assert_integrity(storage)

            finally:

                feed_release.set()

                await cleanup_tasks(
                    sync_task,
                    logout_task,
                    second_task
                )

    asyncio.run(run())


def test_incremental_session_replaced_while_waiting(
    tmp_path
):

    async def run():

        logout_started = asyncio.Event()

        logout_release = asyncio.Event()

        login_attempting = asyncio.Event()

        sync_attempting = asyncio.Event()

        logout_calls = []

        async def handler(request):

            pytest.fail(
                "Unexpected synchronization request"
            )

        async def logout_hook():

            logout_calls.append(True)

            if len(logout_calls) == 1:

                logout_started.set()

                await logout_release.wait()

        async with session_environment(
            tmp_path,
            handler,
            logout_hook=logout_hook
        ) as (
            engine,
            auth,
            session,
            storage,
            rest
        ):

            account_id = session.account_id

            old, previous = await seed(
                storage,
                account_id
            )

            logout_task = None

            login_task = None

            sync_task = None

            async def login_operation():

                login_attempting.set()

                return await auth.login(
                    ENGINE_USERNAME,
                    ENGINE_PASSWORD
                )

            async def sync_operation():

                sync_attempting.set()

                return await engine.incremental_sync()

            try:

                logout_task = asyncio.create_task(
                    auth.logout()
                )

                await wait_event(logout_started)

                assert auth.session is None

                login_task = asyncio.create_task(
                    login_operation()
                )

                await wait_event(
                    login_attempting
                )

                sync_task = asyncio.create_task(
                    sync_operation()
                )

                await wait_event(
                    sync_attempting
                )

                assert not login_task.done()

                assert not sync_task.done()

                logout_release.set()

                assert await asyncio.wait_for(
                    logout_task,
                    timeout=TIMEOUT
                ) is True

                new_session = await asyncio.wait_for(
                    login_task,
                    timeout=TIMEOUT
                )

                assert new_session is not session

                assert auth.session is new_session

                assert new_session.account_id == (
                    account_id
                )

                with pytest.raises(
                    AuthStateError,
                    match="session changed while waiting"
                ):

                    await asyncio.wait_for(
                        sync_task,
                        timeout=TIMEOUT
                    )

                assert await storage.get_checkpoint(
                    account_id
                ) == previous

                assert await read_cache(
                    storage,
                    account_id
                ) == old

                await assert_integrity(storage)

            finally:

                logout_release.set()

                await cleanup_tasks(
                    logout_task,
                    login_task,
                    sync_task
                )

    asyncio.run(run())


@pytest.mark.parametrize(
    "phase",
    [
        "before-request",
        "during-collection",
        "between-pages"
    ]
)
def test_incremental_session_token_expiration(
    tmp_path,
    monkeypatch,
    phase
):

    async def run():

        expired = False

        requests = []

        async def handler(request):

            nonlocal expired

            path = request.url.path

            requests.append(path)

            if path == CHANGES_PATH:

                assert dict(request.url.params) == {
                    "cursor": CURSOR,
                    "limit": "2"
                }

                if phase == "before-request":

                    pytest.fail(
                        "Request with expired session"
                    )

                if phase == "during-collection":

                    expired = True

                    return httpx.Response(
                        200,
                        json=feed_payload([])
                    )

                return httpx.Response(
                    200,
                    json=feed_payload(
                        [
                            event(1),
                            event(1, "message.read")
                        ],
                        has_more=True
                    )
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

            pytest.fail("Unexpected REST path")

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

            account_id = session.account_id

            old, previous = await seed(
                storage,
                account_id
            )

            token_class = type(session.tokens)

            original_expiration = (
                token_class.is_expired
            )

            original_apply = (
                LocalStorage.apply_incremental_page
            )

            def controlled_expiration(
                self,
                *args,
                **kwargs
            ):

                if self is session.tokens and expired:

                    return True

                return original_expiration(
                    self,
                    *args,
                    **kwargs
                )

            async def expire_after_commit(
                self,
                *args,
                **kwargs
            ):

                nonlocal expired

                result = await original_apply(
                    self,
                    *args,
                    **kwargs
                )

                expired = True

                return result

            with monkeypatch.context() as patch:

                patch.setattr(
                    token_class,
                    "is_expired",
                    controlled_expiration
                )

                if phase == "before-request":

                    expired = True

                if phase == "between-pages":

                    patch.setattr(
                        LocalStorage,
                        "apply_incremental_page",
                        expire_after_commit
                    )

                with pytest.raises(AuthStateError):

                    await engine.incremental_sync()

            confirmed = await storage.get_checkpoint(
                account_id
            )

            if phase == "between-pages":

                assert confirmed.cursor == NEXT_CURSOR

                assert confirmed.revision == (
                    previous.revision + 1
                )

                assert await read_cache(
                    storage,
                    account_id
                ) == [
                    snapshot(1, 10),
                    old[1],
                    old[2]
                ]

                assert requests == [
                    CHANGES_PATH,
                    conversation_path(1),
                    messages_path(1)
                ]

            else:

                assert confirmed == previous

                assert await read_cache(
                    storage,
                    account_id
                ) == old

                assert requests == (
                    []
                    if phase == "before-request"
                    else [CHANGES_PATH]
                )

            await assert_integrity(storage)

    asyncio.run(run())


@pytest.mark.parametrize(
    "recreate",
    [False, True],
    ids=[
        "deleted-account",
        "recreated-account"
    ]
)
def test_incremental_session_local_account_changed(
    tmp_path,
    recreate
):

    async def run():

        state = {}

        requests = []

        async def handler(request):

            assert request.url.path == CHANGES_PATH

            requests.append(
                request.url.path
            )

            storage = state["storage"]

            user_id = state["user_id"]

            assert await storage.delete_account(
                user_id
            ) is True

            if recreate:

                state["new_account_id"] = (
                    await storage.get_or_create_account(
                        user_id
                    )
                )

            return httpx.Response(
                200,
                json=feed_payload([])
            )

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

            account_id = session.account_id

            await seed(
                storage,
                account_id
            )

            state.update({
                "storage": storage,
                "user_id": session.user.id
            })

            with pytest.raises(
                AuthStateError,
                match="Authenticated local account changed"
            ):

                await engine.incremental_sync()

            if recreate:

                new_account_id = (
                    state["new_account_id"]
                )

                assert new_account_id != account_id

                assert await storage.get_account_id(
                    session.user.id
                ) == new_account_id

                checkpoint = (
                    await storage.get_checkpoint(
                        new_account_id
                    )
                )

                assert checkpoint.cursor is None

                assert await read_cache(
                    storage,
                    new_account_id
                ) == []

            else:

                assert await storage.get_account_id(
                    session.user.id
                ) is None

            assert requests == [CHANGES_PATH]

            await assert_integrity(storage)

    asyncio.run(run())


def test_incremental_session_requires_local_account(
    tmp_path
):

    async def handler(request):

        pytest.fail(
            "Unexpected synchronization request"
        )

    async def run():

        async with session_environment(
            tmp_path,
            handler,
            persist=False
        ) as (
            engine,
            auth,
            session,
            storage,
            rest
        ):

            assert session.account_id is None

            with pytest.raises(
                AuthStateError,
                match="Authenticated local account required"
            ):

                await engine.incremental_sync()

    asyncio.run(run())


def test_incremental_session_transport_mismatch(
    tmp_path
):

    async def handler(request):

        pytest.fail(
            "Unexpected synchronization request"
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

            old, previous = await seed(
                storage,
                session.account_id
            )

            async with RestClient(
                rest.config,
                transport=httpx.MockTransport(
                    handler
                )
            ) as other_rest:

                mismatched_engine = SyncEngine(
                    other_rest,
                    auth
                )

                with pytest.raises(
                    AuthStateError,
                    match="Authentication transport mismatch"
                ):

                    await mismatched_engine.incremental_sync()

            assert await storage.get_checkpoint(
                session.account_id
            ) == previous

            assert await read_cache(
                storage,
                session.account_id
            ) == old

    asyncio.run(run())
