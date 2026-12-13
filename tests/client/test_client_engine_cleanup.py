"""ClientEngine concurrent shutdown and cleanup recovery."""

import asyncio

from contextlib import nullcontext

import pytest

from Client.engine import (
    ClientEngineError,
    ClientEngineStateError
)

from Client.state import ClientState

from tests.client.test_client_engine_auth import (
    login,
    LOGOUT
)

from tests.client.test_client_engine_websocket import (
    websocket_case,
    connect,
    wait,
    wait_state
)

from tests.client.test_client_engine_sync import (
    sync_case,
    complete_initial_sync,
    assert_integrity
)

from tests.client.test_client_engine_expiration import (
    expiration
)


def assert_released(engine):

    assert engine.state == ClientState.STOPPED

    assert not engine.started

    assert not engine.is_authenticated

    assert not engine.is_connected

    assert not engine.is_online

    assert engine.user is None

    assert engine._session_key is None

    assert engine._expiry_task is None

    assert engine._coordinator is None

    assert engine._coordinator_task is None

    assert engine._supervisor is None

    assert engine._supervisor_task is None

    assert engine._supervisor_observer is None

    assert engine._auth is None

    assert engine._rest is None


@pytest.mark.parametrize(
    "other_failure",
    ["none", "logout", "rest"]
)
def test_engine_shutdown_retry_preserves_other_failures(
    tmp_path,
    monkeypatch,
    other_failure
):

    async def scenario():

        finished = False

        expectation = (
            nullcontext()
            if other_failure == "none"
            else pytest.raises(
                ClientEngineError,
                match="Client resource cleanup failed"
            )
        )

        with expectation:

            async with websocket_case(
                tmp_path,
                monkeypatch
            ) as h:

                engine, transport, client, sleep, supervisors = h

                await login(engine)

                await connect(engine, client)

                supervisor = supervisors[0]

                client.close_error = RuntimeError(
                    "private-websocket-cleanup-diagnostic"
                )

                if other_failure == "logout":

                    transport.logout_status = 503

                elif other_failure == "rest":

                    original_close = transport.aclose

                    async def failed_close():

                        await original_close()

                        raise RuntimeError(
                            "private-rest-cleanup-diagnostic"
                        )

                    monkeypatch.setattr(
                        transport,
                        "aclose",
                        failed_close
                    )

                with pytest.raises(ClientEngineError) as error:

                    await engine.stop()

                assert str(error.value) == (
                    "Client resource cleanup failed"
                )

                assert engine.state == ClientState.STOPPED

                assert engine.status.cleanup_failed

                assert not engine.is_authenticated

                assert not engine.is_online

                assert engine._supervisor is supervisor

                assert supervisor.cleanup_required

                assert not supervisor.running

                assert client.active_receivers == 0

                assert engine._expiry_task is None

                assert engine._auth is None

                assert engine._rest is None

                assert client.close_calls == 1

                assert transport.close_calls == 1

                assert transport.paths.count(LOGOUT) == 1

                with pytest.raises(ClientEngineStateError):

                    await engine.start()

                previous = engine.status

                client.close_error = None

                if other_failure == "none":

                    await engine.stop()

                    assert not engine.status.cleanup_failed

                    assert engine.status.revision > previous.revision

                else:

                    with pytest.raises(ClientEngineError):

                        await engine.stop()

                    assert engine.status.cleanup_failed

                assert_released(engine)

                assert not supervisor.cleanup_required

                assert client.close_calls == 2

                assert len(client.connect_calls) == 1

                assert transport.close_calls == 1

                assert transport.paths.count(LOGOUT) == 1

                # The context manager invokes stop() again.
                # Other failures must remain observable.

                finished = True

        assert finished

    asyncio.run(scenario())


def test_engine_cancelled_concurrent_cleanup_retry(
    tmp_path,
    monkeypatch
):

    async def scenario():

        original_tasks = set(asyncio.all_tasks())

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await connect(engine, client)

            client.close_error = RuntimeError(
                "initial cleanup failure"
            )

            with pytest.raises(ClientEngineError):

                await engine.stop()

            assert engine.status.cleanup_failed

            client.close_error = None

            client.close_started.clear()

            client.close_gate = asyncio.Event()

            first = asyncio.create_task(
                engine.stop()
            )

            try:

                await wait(
                    client.close_started.wait()
                )

                second = asyncio.create_task(
                    engine.stop()
                )

                try:

                    first.cancel()

                    await asyncio.sleep(0)

                    first.cancel()

                    await asyncio.sleep(0)

                    assert not first.done()

                    assert not second.done()

                    assert client.close_calls == 2

                    assert engine.status.cleanup_failed

                    client.close_gate.set()

                    with pytest.raises(asyncio.CancelledError):

                        await wait(first)

                    await wait(second)

                    assert_released(engine)

                    assert not engine.status.cleanup_failed

                    assert client.close_calls == 2

                    assert transport.close_calls == 1

                    assert transport.paths.count(LOGOUT) == 1

                finally:

                    client.close_gate.set()

                    await asyncio.gather(
                        second,
                        return_exceptions=True
                    )

            finally:

                client.close_gate.set()

                await asyncio.gather(
                    first,
                    return_exceptions=True
                )

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_engine_expiration_cleanup_failure_retry(
    tmp_path,
    monkeypatch,
    expiration
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await connect(engine, client)

            supervisor = supervisors[0]

            client.close_error = RuntimeError(
                "expiration cleanup failure"
            )

            expiry_task = engine._expiry_task

            expiration.expire(engine)

            await wait(expiry_task)

            assert engine.state == ClientState.AUTH_REQUIRED

            assert not engine.is_authenticated

            assert not engine.is_connected

            assert not engine.is_online

            assert engine._supervisor is supervisor

            assert supervisor.cleanup_required

            assert LOGOUT not in transport.paths

            with pytest.raises(ClientEngineStateError):

                await login(engine)

            client.close_error = None

            assert await engine.logout() is True

            assert engine.state == ClientState.DISCONNECTED

            assert engine._supervisor is None

            assert engine._expiry_task is None

            assert not supervisor.cleanup_required

            assert client.close_calls == 2

            assert transport.paths.count(LOGOUT) == 1

            await login(engine)

            await connect(engine, client)

            assert engine.is_authenticated

            assert len(supervisors) == 2

            assert client.maximum_receivers == 1

    asyncio.run(scenario())


def test_engine_logout_expiration_and_stop_concurrency(
    tmp_path,
    monkeypatch,
    expiration
):

    async def scenario():

        original_tasks = set(asyncio.all_tasks())

        async with sync_case(
            tmp_path,
            monkeypatch
        ) as h:

            checkpoint = await complete_initial_sync(h)

            engine = h.engine

            session = engine._auth.session

            expiry_task = engine._expiry_task

            coordinator_task = engine._coordinator_task

            h.client.close_gate = asyncio.Event()

            logout_task = asyncio.create_task(
                engine.logout()
            )

            stop_task = None

            try:

                await wait(
                    h.client.close_started.wait()
                )

                assert not engine.is_authenticated

                assert not engine.is_online

                assert expiry_task.done()

                assert coordinator_task.done()

                assert not logout_task.done()

                assert not h.transport.logout_started.is_set()

                expiration.record(
                    session.tokens
                ).set()

                stop_task = asyncio.create_task(
                    engine.stop()
                )

                await asyncio.sleep(0)

                assert not stop_task.done()

                h.client.close_gate.set()

                assert await wait(logout_task) is True

                await wait(stop_task)

                assert_released(engine)

                assert not engine.status.cleanup_failed

                assert h.transport.paths.count(LOGOUT) == 1

                assert h.client.close_calls == 1

                assert h.transport.close_calls == 1

                assert await h.storage.get_checkpoint(
                    h.account_id
                ) == checkpoint

                await assert_integrity(h.storage)

            finally:

                h.client.close_gate.set()

                tasks = [logout_task]

                if stop_task is not None:

                    tasks.append(stop_task)

                await asyncio.gather(
                    *tasks,
                    return_exceptions=True
                )

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_engine_stop_waits_for_expiration_cleanup(
    tmp_path,
    monkeypatch,
    expiration
):

    async def scenario():

        original_tasks = set(asyncio.all_tasks())

        async with sync_case(
            tmp_path,
            monkeypatch
        ) as h:

            checkpoint = await complete_initial_sync(h)

            engine = h.engine

            expiry_task = engine._expiry_task

            h.client.close_gate = asyncio.Event()

            expiration.expire(engine)

            stop_task = None

            try:

                await wait(
                    h.client.close_started.wait()
                )

                assert engine.state == ClientState.AUTH_REQUIRED

                assert not engine.is_online

                assert not expiry_task.done()

                assert not h.transport.logout_started.is_set()

                stop_task = asyncio.create_task(
                    engine.stop()
                )

                await asyncio.sleep(0)

                assert not stop_task.done()

                assert h.client.close_calls == 1

                h.client.close_gate.set()

                await wait(expiry_task)

                await wait(stop_task)

                assert_released(engine)

                assert not engine.status.cleanup_failed

                assert h.client.close_calls == 1

                assert h.transport.close_calls == 1

                assert h.transport.paths.count(LOGOUT) == 1

                assert await h.storage.get_checkpoint(
                    h.account_id
                ) == checkpoint

                await assert_integrity(h.storage)

            finally:

                h.client.close_gate.set()

                if stop_task is not None:

                    await asyncio.gather(
                        stop_task,
                        return_exceptions=True
                    )

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_engine_immediate_synchronized_shutdown(
    tmp_path,
    monkeypatch
):

    async def scenario():

        original_tasks = set(asyncio.all_tasks())

        async with sync_case(
            tmp_path,
            monkeypatch,
            connect_now=False
        ) as h:

            engine = h.engine

            await engine.connect(
                synchronize=True
            )

            supervisor_task = engine._supervisor_task

            coordinator_task = engine._coordinator_task

            observer_task = engine._supervisor_observer

            expiry_task = engine._expiry_task

            await engine.stop()

            assert all(
                task.done()
                for task in (
                    supervisor_task,
                    coordinator_task,
                    observer_task,
                    expiry_task
                )
            )

            assert_released(engine)

            assert not engine.status.cleanup_failed

            assert not h.supervisors[0].running

            assert h.client.active_receivers == 0

            assert h.feed.active == 0

            assert h.transport.paths.count(LOGOUT) == 1

            assert h.transport.close_calls == 1

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == h.previous

            await assert_integrity(h.storage)

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())
