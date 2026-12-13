"""SEC-001 cursor recovery lifecycle regression tests."""

import asyncio

import httpx
import pytest

from Client.state import ClientState

from tests.client.test_client_engine_sync import (
    sync_case,
    complete_initial_sync,
    wait,
    wait_state,
    read_cache,
    message_page,
    assert_integrity,
    remote_close,
    NEXT_CURSOR,
)


NEW = "X" * 71
FINAL = "Y" * 71
RECONNECTED = "Z" * 71


def changes(cursor):
    return httpx.Response(
        200,
        json={
            "items": [],
            "next_cursor": cursor,
            "has_more": False,
        }
    )


def rejected(status=400):
    return httpx.Response(
        status,
        json={
            "detail": (
                "Synchronization cursor expired"
                if status == 410
                else "Invalid synchronization cursor"
            )
        }
    )


@pytest.mark.parametrize(
    "mode",
    [
        "invalid",
        "expired",
        "repeated",
        "snapshot-failure",
        "auth-failure",
        "generic",
        "reconnect",
        "logout",
    ],
)
def test_cursor_recovery_lifecycle(tmp_path, monkeypatch, mode):

    async def scenario():

        async with sync_case(tmp_path, monkeypatch) as h:

            previous = await complete_initial_sync(h)

            engine = h.engine
            supervisor = h.supervisors[0]
            session = engine._auth.session
            task = engine._coordinator_task
            old_status = supervisor.status

            original_cache = await read_cache(
                h.storage, h.account_id
            )

            assert previous.cursor == NEXT_CURSOR
            assert engine.is_online
            assert old_status.recovered

            assert len({
                NEXT_CURSOR, NEW, FINAL, RECONNECTED
            }) == 4

            snapshot_started = asyncio.Event()
            snapshot_gate = asyncio.Event()
            incremental_started = asyncio.Event()
            incremental_gate = asyncio.Event()
            generation_started = asyncio.Event()
            generation_gate = asyncio.Event()

            requests = []
            checkpoints = 0

            original_delegate = h.transport.delegate

            async def current_checkpoint():
                return await h.storage.get_checkpoint(
                    h.account_id
                )

            async def assert_previous():
                assert await current_checkpoint() == previous
                assert await read_cache(
                    h.storage, h.account_id
                ) == original_cache

            async def delegate(request):
                nonlocal checkpoints

                path = request.url.path

                if path == "/api/v1/sync/changes":
                    cursor = request.url.params["cursor"]
                    requests.append(cursor)

                    if cursor == NEXT_CURSOR:
                        if mode == "generic":
                            return httpx.Response(
                                400,
                                json={"detail": "Unrelated error"}
                            )

                        return rejected(
                            410 if mode == "expired" else 400
                        )

                    if cursor == NEW:
                        incremental_started.set()
                        await incremental_gate.wait()

                        if mode == "repeated":
                            return rejected()

                        return changes(FINAL)

                    if cursor == FINAL and mode == "reconnect":
                        generation_started.set()
                        await generation_gate.wait()
                        return changes(RECONNECTED)

                    raise AssertionError(
                        f"Unexpected cursor in {mode}"
                    )

                if path == "/api/v1/sync/checkpoint":
                    checkpoints += 1
                    assert checkpoints == 1

                    return httpx.Response(
                        200,
                        json={"cursor": NEW}
                    )

                if path == "/api/v1/sync/conversations":
                    snapshot_started.set()
                    await snapshot_gate.wait()

                    if mode == "snapshot-failure":
                        return httpx.Response(
                            503,
                            json={"detail": "Snapshot unavailable"}
                        )

                    if mode == "auth-failure":
                        return httpx.Response(
                            401,
                            json={"detail": "Authentication required"}
                        )

                    return httpx.Response(
                        200,
                        json=message_page([])
                    )

                return await original_delegate(request)

            h.transport.delegate = delegate

            try:
                h.client.notify()

                if mode == "generic":
                    await wait(task)

                    await wait_state(
                        engine, ClientState.DISCONNECTED
                    )

                    assert checkpoints == 0
                    assert requests == [NEXT_CURSOR]
                    assert engine.is_authenticated
                    assert not engine.is_online

                    await assert_previous()
                    await assert_integrity(h.storage)
                    return

                await wait(snapshot_started.wait())

                await wait_state(
                    engine, ClientState.SYNCHRONIZING
                )

                assert engine.is_authenticated
                assert engine.is_connected
                assert not engine.is_online
                assert not supervisor.status.recovered

                await assert_previous()

                # A stale status cannot restore ONLINE.
                engine._apply_supervisor_status(
                    supervisor,
                    engine._session_key,
                    old_status
                )

                assert not engine.is_online
                assert engine.state == ClientState.SYNCHRONIZING

                if mode == "logout":
                    await wait(engine.logout())

                    assert not engine.is_authenticated
                    assert not engine.is_online
                    assert not supervisor.running
                    assert task.done()

                    await assert_previous()
                    await assert_integrity(h.storage)
                    return

                if mode == "reconnect":
                    h.client.receiver_results.put_nowait(
                        remote_close(1006)
                    )

                    assert await wait(
                        h.sleep.delays.get()
                    ) == 1.0

                    await wait_state(
                        engine, ClientState.RECONNECTING
                    )

                    h.sleep.release()

                    await wait(
                        h.client.receivers_started.get()
                    )

                    await wait_state(
                        engine, ClientState.SYNCHRONIZING
                    )

                    assert supervisor.connection_generation == 2

                    revision = supervisor.status.revision

                    assert not supervisor._invalidate_recovery(1)
                    assert supervisor.status.revision == revision
                    assert not supervisor.status.recovered
                    assert not engine.is_online

                snapshot_gate.set()

                if mode in {"snapshot-failure", "auth-failure"}:
                    await wait(task)

                    expected = (
                        ClientState.AUTH_REQUIRED
                        if mode == "auth-failure"
                        else ClientState.RESYNC_REQUIRED
                    )

                    await wait_state(engine, expected)

                    assert not engine.is_online
                    assert not engine.is_connected
                    assert not supervisor.running

                    assert engine.is_authenticated == (
                        mode != "auth-failure"
                    )

                    assert requests == [NEXT_CURSOR]

                    await assert_previous()
                    await assert_integrity(h.storage)
                    return

                await wait(incremental_started.wait())

                checkpoint = await current_checkpoint()

                assert checkpoint.cursor == NEW
                assert not engine.is_online
                assert not supervisor.status.recovered

                incremental_gate.set()

                if mode == "repeated":
                    await wait(task)

                    await wait_state(
                        engine, ClientState.RESYNC_REQUIRED
                    )

                    assert not supervisor.running
                    assert not engine.is_connected
                    assert not engine.is_online
                    assert engine.is_authenticated
                    assert engine._auth.session is session
                    assert await current_checkpoint() == checkpoint
                    assert requests == [NEXT_CURSOR, NEW]

                elif mode == "reconnect":
                    await wait(generation_started.wait())

                    assert supervisor.connection_generation == 2
                    assert not supervisor.status.recovered
                    assert not engine.is_online

                    generation_gate.set()

                    await wait_state(
                        engine, ClientState.ONLINE
                    )

                    assert engine.is_online
                    assert supervisor.status.recovered

                    assert (
                        await current_checkpoint()
                    ).cursor == RECONNECTED

                    assert requests == [
                        NEXT_CURSOR, NEW, FINAL
                    ]

                    revision = supervisor.status.revision

                    assert not supervisor._invalidate_recovery(1)
                    assert supervisor.status.revision == revision
                    assert supervisor.status.recovered
                    assert engine.is_online

                else:
                    await wait_state(
                        engine, ClientState.ONLINE
                    )

                    assert engine.is_online
                    assert supervisor.status.recovered
                    assert engine._auth.session is session

                    assert (
                        await current_checkpoint()
                    ).cursor == FINAL

                    assert requests == [NEXT_CURSOR, NEW]

                assert checkpoints == 1

                await assert_integrity(h.storage)

            finally:
                snapshot_gate.set()
                incremental_gate.set()
                generation_gate.set()

    asyncio.run(scenario())
