"""ClientEngine expiration and ONLINE-state hardening."""

import asyncio
from time import monotonic
from types import SimpleNamespace

import pytest

from Client.auth import SessionTokens
from Client.engine import ClientEngine, ClientEngineStateError
from Client.state import ClientState

from tests.client.test_client_engine_auth import (
    make_engine,
    login,
    LOGOUT
)

from tests.client.test_client_engine_websocket import (
    websocket_case,
    wait,
    wait_state
)

from tests.client.test_client_engine_sync import (
    sync_case,
    complete_initial_sync,
    CURSOR,
    assert_integrity
)

from tests.client.test_client_websocket_supervisor import (
    remote_close
)


class ControlledExpiration:

    def __init__(self):

        self.records = []

    def record(self, tokens):

        for recorded, gate in self.records:

            if recorded is tokens:

                return gate

        gate = asyncio.Event()

        self.records.append(
            (tokens, gate)
        )

        return gate

    def expire(self, engine):

        session = engine._auth.session

        assert session is not None

        self.record(
            session.tokens
        ).set()


@pytest.fixture
def expiration(monkeypatch):

    control = ControlledExpiration()

    original = SessionTokens.is_expired

    def is_expired(tokens, *, now=None):

        for recorded, gate in control.records:

            if recorded is tokens and gate.is_set():

                return True

        return original(
            tokens,
            now=now
        )

    async def wait_for_expiry(engine, session):

        await control.record(
            session.tokens
        ).wait()

    monkeypatch.setattr(
        SessionTokens,
        "is_expired",
        is_expired
    )

    monkeypatch.setattr(
        ClientEngine,
        "_wait_for_session_expiry",
        wait_for_expiry
    )

    return control


async def expire_and_join(engine, expiration):

    task = engine._expiry_task

    assert task is not None

    expiration.expire(engine)

    await wait(task)

    await wait_state(
        engine,
        ClientState.AUTH_REQUIRED
    )

    assert not engine.is_authenticated

    assert not engine.is_connected

    assert not engine.is_online

    assert engine.user is None

    assert engine._session_key is None

    assert engine._coordinator is None

    assert engine._coordinator_task is None

    assert engine._supervisor is None

    assert engine._supervisor_task is None

    assert engine._supervisor_observer is None


@pytest.mark.parametrize(
    "phase",
    ["before-connect", "connecting", "backoff"]
)
def test_engine_expiration_connection_phases(
    tmp_path,
    monkeypatch,
    expiration,
    phase
):

    async def scenario():

        async with websocket_case(
            tmp_path,
            monkeypatch
        ) as h:

            engine, transport, client, sleep, supervisors = h

            await login(engine)

            if phase == "connecting":

                client.connect_gate = asyncio.Event()

                await engine.connect()

                await wait(
                    client.connect_started.wait()
                )

            elif phase == "backoff":

                await engine.connect()

                await wait(
                    client.receivers_started.get()
                )

                await wait_state(
                    engine,
                    ClientState.SYNCHRONIZING
                )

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

            await expire_and_join(
                engine,
                expiration
            )

            assert client.active_receivers == 0

            assert all(
                not supervisor.running
                for supervisor in supervisors
            )

            assert len(client.connect_calls) == (
                0 if phase == "before-connect" else 1
            )

            # Expiration invalidates the usable session.
            # Remote revocation remains an explicit
            # logout or shutdown operation.

            assert LOGOUT not in transport.paths

            with pytest.raises(ClientEngineStateError):

                await engine.connect()

            await engine.logout()

            assert engine.state == ClientState.DISCONNECTED

            assert engine._expiry_task is None

            assert transport.paths.count(LOGOUT) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "phase",
    ["initialization", "incremental", "online"]
)
def test_engine_expiration_synchronization_phases(
    tmp_path,
    monkeypatch,
    expiration,
    phase
):

    async def scenario():

        async with sync_case(
            tmp_path,
            monkeypatch
        ) as h:

            await wait(
                h.full_started.wait()
            )

            if phase == "incremental":

                h.full_gate.set()

                await h.feed.expect(CURSOR)

            elif phase == "online":

                await complete_initial_sync(h)

                assert h.engine.is_online

            checkpoint = await h.storage.get_checkpoint(
                h.account_id
            )

            sync_task = h.engine._coordinator_task

            await expire_and_join(
                h.engine,
                expiration
            )

            assert sync_task.done()

            assert not h.supervisors[0].running

            assert h.client.active_receivers == 0

            assert h.feed.active == 0

            assert LOGOUT not in h.transport.paths

            assert await h.storage.get_checkpoint(
                h.account_id
            ) == checkpoint

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())


def test_engine_expiration_relogin_isolation(
    tmp_path,
    expiration
):

    async def scenario():

        engine, transport = make_engine(
            tmp_path
        )

        await engine.start()

        try:

            await login(engine)

            first_session = engine._auth.session

            first_task = engine._expiry_task

            first_key = engine._session_key

            await engine.logout()

            assert first_task.done()

            assert engine._expiry_task is None

            await login(engine)

            second_task = engine._expiry_task

            assert second_task is not first_task

            assert engine._session_key != first_key

            # Expire the original session after a new
            # login. Its old timer must not affect
            # the newly authenticated account.

            expiration.record(
                first_session.tokens
            ).set()

            await asyncio.sleep(0)

            assert engine.is_authenticated

            assert engine.state == ClientState.CONNECTING

            assert not second_task.done()

            await expire_and_join(
                engine,
                expiration
            )

        finally:

            await engine.stop()

        assert engine._expiry_task is None

        assert transport.paths.count(LOGOUT) == 2

    asyncio.run(scenario())


def test_engine_expiration_real_monotonic_timer(
    tmp_path
):

    async def scenario():

        engine, transport = make_engine(
            tmp_path
        )

        deadline = monotonic() + 0.05

        tokens = SimpleNamespace(
            expires_at=deadline,
            is_expired=lambda: monotonic() >= deadline
        )

        session = SimpleNamespace(
            tokens=tokens
        )

        await wait(
            engine._wait_for_session_expiry(
                session
            )
        )

        assert monotonic() >= deadline

        assert transport.paths == []

        await engine.stop()

    asyncio.run(scenario())


def test_engine_online_snapshot_invalidated_on_disconnect(
    tmp_path,
    monkeypatch
):

    async def scenario():

        async with sync_case(
            tmp_path,
            monkeypatch
        ) as h:

            await complete_initial_sync(h)

            previous = h.engine.status

            assert previous.state == ClientState.ONLINE

            # Simulate transport loss before the engine
            # observer has processed the next revision.

            h.client.is_connected = False

            assert not h.engine.is_online

            current = h.engine.status

            assert current.state != ClientState.ONLINE

            assert current.revision > previous.revision

            assert previous.state == ClientState.ONLINE

            h.client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await wait(
                h.sleep.delays.get()
            )

            await wait_state(
                h.engine,
                ClientState.RECONNECTING
            )

            assert not h.engine.is_connected

            assert h.engine.is_authenticated

            await assert_integrity(
                h.storage
            )

    asyncio.run(scenario())
