"""ClientEngine WebSocket lifecycle integration."""

import asyncio

from contextlib import asynccontextmanager

import pytest

import Client.engine as engine_module

import Client.websocket_supervisor as supervisor_module

from Client.engine import (
    ClientEngineError,
    ClientEngineStateError
)

from Client.state import ClientState

from Client.websocket_supervisor import (
    WebSocketSupervisor
)

from tests.client.test_client_engine_auth import (
    make_engine,
    login,
    LOGOUT
)

from tests.client.test_client_websocket_supervisor import (
    NotificationSupervisorClient,
    ControlledSleep,
    remote_close
)


async def wait(awaitable):

    return await asyncio.wait_for(
        awaitable,
        timeout=5.0
    )


async def wait_state(engine, expected):

    async def observe():

        status = engine.status

        while status.state != expected:

            status = await engine.wait_for_status(
                after_revision=status.revision
            )

        return status

    return await wait(observe())


@asynccontextmanager
async def websocket_case(
    tmp_path,
    monkeypatch
):

    engine, transport = make_engine(tmp_path)

    client = NotificationSupervisorClient()

    sleep = ControlledSleep()

    supervisors = []

    monkeypatch.setattr(
        supervisor_module,
        "WebSocketClient",
        lambda config: client
    )

    def create_supervisor(
        config,
        *,
        credential_provider
    ):

        supervisor = WebSocketSupervisor(
            config,
            credential_provider=credential_provider,
            random_source=lambda: 1.0,
            sleep=sleep
        )

        supervisors.append(supervisor)

        return supervisor

    monkeypatch.setattr(
        engine_module,
        "WebSocketSupervisor",
        create_supervisor
    )

    await engine.start()

    try:

        yield (
            engine,
            transport,
            client,
            sleep,
            supervisors
        )

    finally:

        if client.connect_gate is not None:

            client.connect_gate.set()

        if client.close_gate is not None:

            client.close_gate.set()

        client.close_error = None

        await engine.stop()


async def connect(engine, client):

    await engine.connect()

    await wait(
        client.receivers_started.get()
    )

    await wait_state(
        engine,
        ClientState.SYNCHRONIZING
    )


@pytest.mark.parametrize(
    "phase",
    ["not-started", "unauthenticated", "stopped"]
)
def test_engine_websocket_requires_authentication(
    tmp_path,
    phase
):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        if phase != "not-started":

            await engine.start()

        if phase == "stopped":

            await engine.stop()

        try:

            with pytest.raises(ClientEngineStateError):

                await engine.connect()

            assert not engine.is_connected

            assert not engine.is_online

            assert transport.paths == []

        finally:

            await engine.stop()

    asyncio.run(scenario())


def test_engine_websocket_private_session_binding(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            user = await login(engine)

            assert supervisors == []

            assert not engine.is_connected

            await connect(engine, client)

            assert len(supervisors) == 1

            supervisor = supervisors[0]

            assert supervisor.is_connected

            assert engine.is_connected

            assert engine.is_authenticated

            assert not engine.is_online

            assert engine.state == ClientState.SYNCHRONIZING

            assert client.active_receivers == 1

            assert len(client.connect_calls) == 1

            access_token, expected_user_id = (
                client.connect_calls[0]
            )

            assert expected_user_id == user.id

            assert access_token == (
                engine._auth.session.tokens.access_token
            )

            assert access_token not in repr(engine.status)

            assert access_token not in repr(engine.user)

            assert engine._session_key not in repr(
                engine.status
            )

            await engine.logout()

            assert not supervisor.running

            assert client.active_receivers == 0

            assert not engine.is_connected

            assert not engine.is_authenticated

            assert engine._supervisor is None

            assert engine._supervisor_task is None

            assert engine._supervisor_observer is None

            assert engine.state == ClientState.DISCONNECTED

            assert transport.paths.count(LOGOUT) == 1

    asyncio.run(scenario())


def test_engine_websocket_concurrent_connect(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await asyncio.gather(
                *(engine.connect() for _ in range(20))
            )

            await wait(
                client.receivers_started.get()
            )

            await wait_state(
                engine,
                ClientState.SYNCHRONIZING
            )

            assert len(supervisors) == 1

            assert len(client.connect_calls) == 1

            assert client.maximum_receivers == 1

            await engine.connect()

            assert len(supervisors) == 1

            assert len(client.connect_calls) == 1

    asyncio.run(scenario())


def test_engine_websocket_reconnection_states(
    tmp_path,
    monkeypatch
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

            assert supervisor.connection_generation == 1

            client.receiver_results.put_nowait(
                remote_close(1006)
            )

            assert await wait(
                sleep.delays.get()
            ) == 1.0

            await wait_state(
                engine,
                ClientState.RECONNECTING
            )

            assert not engine.is_connected

            assert engine.is_authenticated

            assert not engine.is_online

            sleep.release()

            await wait(
                client.receivers_started.get()
            )

            await wait_state(
                engine,
                ClientState.SYNCHRONIZING
            )

            assert supervisor.connection_generation == 2

            assert supervisor.retry_attempts == 1

            assert engine.is_connected

            assert not engine.is_online

            assert client.maximum_receivers == 1

            assert len(supervisors) == 1

    asyncio.run(scenario())


def test_engine_websocket_authentication_failure(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await connect(engine, client)

            client.receiver_results.put_nowait(
                remote_close(4401)
            )

            await wait_state(
                engine,
                ClientState.AUTH_REQUIRED
            )

            assert not engine.is_connected

            assert not engine.is_authenticated

            assert not engine.is_online

            assert engine.user is None

            assert engine._session_key is None

            with pytest.raises(ClientEngineStateError):

                await engine.connect()

            await engine.logout()

            assert engine.state == ClientState.DISCONNECTED

            assert engine._supervisor is None

            await login(engine)

            assert engine.is_authenticated

            await connect(engine, client)

            assert len(supervisors) == 2

            assert engine.is_connected

    asyncio.run(scenario())


def test_engine_websocket_fatal_failure(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await connect(engine, client)

            client.receiver_results.put_nowait(
                RuntimeError(
                    "private-transport-diagnostic"
                )
            )

            await wait_state(
                engine,
                ClientState.DISCONNECTED
            )

            assert not engine.is_connected

            assert not engine.is_online

            assert engine.is_authenticated

            assert (
                "private-transport-diagnostic"
                not in repr(engine.status)
            )

            await wait(
                engine._supervisor_task
            )

            with pytest.raises(ClientEngineStateError):

                await engine.connect()

            await engine.logout()

            assert engine._supervisor is None

            assert not engine.is_authenticated

    asyncio.run(scenario())


def test_engine_websocket_logout_during_connect(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            client.connect_gate = asyncio.Event()

            await login(engine)

            await engine.connect()

            await wait(
                client.connect_started.wait()
            )

            assert engine.state == ClientState.CONNECTING

            assert not engine.is_connected

            assert await engine.logout() is True

            assert not supervisors[0].running

            assert client.active_receivers == 0

            assert client.close_calls == 1

            assert transport.paths.count(LOGOUT) == 1

            assert engine._supervisor is None

            assert engine.state == ClientState.DISCONNECTED

    asyncio.run(scenario())


def test_engine_websocket_logout_during_backoff(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await connect(engine, client)

            client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await wait(
                sleep.delays.get()
            )

            await wait_state(
                engine,
                ClientState.RECONNECTING
            )

            assert await engine.logout() is True

            assert not supervisors[0].running

            assert engine._supervisor is None

            assert engine.state == ClientState.DISCONNECTED

            assert len(client.connect_calls) == 1

            assert transport.paths.count(LOGOUT) == 1

    asyncio.run(scenario())


def test_engine_websocket_cleanup_precedes_revocation(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            client.close_gate = asyncio.Event()

            await login(engine)

            await connect(engine, client)

            logout_task = asyncio.create_task(
                engine.logout()
            )

            try:

                await wait(
                    client.close_started.wait()
                )

                assert not logout_task.done()

                assert not transport.logout_started.is_set()

                assert not engine.is_authenticated

                assert not engine.is_connected

                assert client.active_receivers == 0

                client.close_gate.set()

                assert await wait(logout_task) is True

                assert transport.logout_started.is_set()

                assert engine._supervisor is None

                assert engine.state == ClientState.DISCONNECTED

            finally:

                client.close_gate.set()

                await asyncio.gather(
                    logout_task,
                    return_exceptions=True
                )

    asyncio.run(scenario())


def test_engine_websocket_cancelled_stop_finishes_cleanup(
    tmp_path,
    monkeypatch
):

    async def scenario():

        original_tasks = set(
            asyncio.all_tasks()
        )

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            client.close_gate = asyncio.Event()

            await login(engine)

            await connect(engine, client)

            stop_task = asyncio.create_task(
                engine.stop()
            )

            try:

                await wait(
                    client.close_started.wait()
                )

                assert engine.status.stopping

                assert transport.close_calls == 0

                assert not transport.logout_started.is_set()

                stop_task.cancel()

                await asyncio.sleep(0)

                assert not stop_task.done()

                stop_task.cancel()

                await asyncio.sleep(0)

                assert not stop_task.done()

                client.close_gate.set()

                with pytest.raises(asyncio.CancelledError):

                    await wait(stop_task)

                assert engine.state == ClientState.STOPPED

                assert not engine.status.cleanup_failed

                assert not supervisors[0].running

                assert client.active_receivers == 0

                assert engine._supervisor is None

                assert engine._supervisor_task is None

                assert engine._supervisor_observer is None

                assert transport.paths.count(LOGOUT) == 1

                assert transport.close_calls == 1

            finally:

                client.close_gate.set()

                await asyncio.gather(
                    stop_task,
                    return_exceptions=True
                )

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_engine_websocket_cleanup_failure_blocks_new_session(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await connect(engine, client)

            client.close_error = RuntimeError(
                "private-cleanup-diagnostic"
            )

            with pytest.raises(ClientEngineError) as captured:

                await engine.logout()

            assert str(captured.value) == (
                "WebSocket cleanup failed"
            )

            assert not engine.is_authenticated

            assert engine.user is None

            assert transport.paths.count(LOGOUT) == 1

            assert engine._supervisor is supervisors[0]

            assert supervisors[0].cleanup_required

            with pytest.raises(ClientEngineStateError):

                await login(engine)

            client.close_error = None

            # Retry WebSocket cleanup without attempting
            # to revoke an already discarded local session.

            assert await engine.logout() is False

            assert engine._supervisor is None

            assert not supervisors[0].cleanup_required

            assert transport.paths.count(LOGOUT) == 1

            await login(engine)

            await connect(engine, client)

            assert len(supervisors) == 2

    asyncio.run(scenario())


def test_engine_websocket_immediate_shutdown(
    tmp_path,
    monkeypatch
):

    async def scenario():

        original_tasks = set(
            asyncio.all_tasks()
        )

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            await engine.connect()

            await engine.stop()

            assert engine.state == ClientState.STOPPED

            assert not engine.is_connected

            assert not engine.is_authenticated

            assert not supervisors[0].running

            assert client.active_receivers == 0

            assert engine._supervisor is None

            assert engine._supervisor_task is None

            assert engine._supervisor_observer is None

            assert transport.close_calls == 1

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())
