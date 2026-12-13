"""ClientEngine foundation and lifecycle tests."""

import asyncio

from dataclasses import FrozenInstanceError, fields

import httpx
import pytest

from Client.config import ClientConfig
from Client.state import ClientState

from Client.engine import (
    ClientEngine,
    ClientEngineError,
    ClientEngineStateError,
    ClientEngineStatus
)


class ControlledTransport(httpx.AsyncBaseTransport):
    """HTTP transport with controlled resource cleanup."""

    def __init__(self):

        self.requests = 0

        self.close_calls = 0

        self.close_started = asyncio.Event()

        self.close_gate = None

        self.close_error = None

    async def handle_async_request(self, request):

        self.requests += 1

        raise AssertionError(
            "Unexpected network request"
        )

    async def aclose(self):

        self.close_calls += 1

        self.close_started.set()

        if self.close_gate is not None:

            await self.close_gate.wait()

        if self.close_error is not None:

            raise self.close_error


def make_engine(tmp_path):

    config = ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "engine.db",
        test_mode=True
    )

    transport = ControlledTransport()

    engine = ClientEngine(
        config,
        transport=transport
    )

    return engine, transport


async def wait(awaitable):

    return await asyncio.wait_for(
        awaitable,
        timeout=2.0
    )


def test_engine_initial_snapshot(tmp_path):

    engine, transport = make_engine(tmp_path)

    status = engine.status

    assert isinstance(
        status,
        ClientEngineStatus
    )

    assert status.revision == 0

    assert engine.state == ClientState.DISCONNECTED

    assert not engine.started

    assert not engine.is_authenticated

    assert not engine.is_online

    assert not status.stopping

    assert not status.cleanup_failed

    assert not engine.config.database_path.exists()

    assert transport.requests == 0

    assert transport.close_calls == 0

    assert {
        item.name
        for item in fields(status)
    } == {
        "revision",
        "state",
        "started",
        "stopping",
        "cleanup_failed"
    }

    with pytest.raises(FrozenInstanceError):

        status.revision = 100


@pytest.mark.parametrize(
    "revision",
    [-1, True, 1.5, None, 1]
)
def test_engine_invalid_status_revision(
    tmp_path,
    revision
):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        with pytest.raises(ValueError):

            await engine.wait_for_status(
                after_revision=revision
            )

    asyncio.run(scenario())


def test_engine_start_and_stop_idempotent(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        initial = engine.status

        try:

            await engine.start()

            started = engine.status

            assert engine.started

            assert engine.state == ClientState.DISCONNECTED

            assert not engine.is_authenticated

            assert not engine.is_online

            assert started.revision == initial.revision + 1

            assert not initial.started

            await engine.start()

            assert engine.status == started

            assert transport.requests == 0

            assert transport.close_calls == 0

            assert not engine.config.database_path.exists()

        finally:

            await engine.stop()

        stopped = engine.status

        assert engine.state == ClientState.STOPPED

        assert not engine.started

        assert not engine.is_authenticated

        assert not engine.is_online

        assert not stopped.stopping

        assert not stopped.cleanup_failed

        assert stopped.revision > started.revision

        assert transport.close_calls == 1

        await engine.stop()

        assert engine.status == stopped

        assert transport.close_calls == 1

        with pytest.raises(ClientEngineStateError):

            await engine.start()

        assert engine.status == stopped

    asyncio.run(scenario())


def test_engine_stop_before_start(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        await engine.stop()

        assert engine.state == ClientState.STOPPED

        assert not engine.started

        assert not engine.status.cleanup_failed

        assert transport.requests == 0

        assert transport.close_calls == 0

        assert not engine.config.database_path.exists()

        with pytest.raises(ClientEngineStateError):

            await engine.start()

    asyncio.run(scenario())


def test_engine_concurrent_start(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        try:

            await asyncio.gather(
                *(engine.start() for _ in range(20))
            )

            assert engine.started

            assert engine.status.revision == 1

            assert transport.requests == 0

            assert transport.close_calls == 0

        finally:

            await engine.stop()

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_engine_independent_status_observers(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        revision = engine.status.revision

        first = asyncio.create_task(
            engine.wait_for_status(
                after_revision=revision
            )
        )

        second = asyncio.create_task(
            engine.wait_for_status(
                after_revision=revision
            )
        )

        try:

            await asyncio.sleep(0)

            assert not first.done()

            assert not second.done()

            first.cancel()

            with pytest.raises(asyncio.CancelledError):

                await first

            assert not second.done()

            await engine.start()

            observed = await wait(second)

            assert observed.started

            assert observed.revision == 1

            assert observed == engine.status

            assert await engine.wait_for_status(
                after_revision=0
            ) == observed

        finally:

            for observer in (first, second):

                if not observer.done():

                    observer.cancel()

            await asyncio.gather(
                first,
                second,
                return_exceptions=True
            )

            await engine.stop()

    asyncio.run(scenario())


def test_engine_cancelled_stop_finishes_cleanup(tmp_path):

    async def scenario():

        original_tasks = set(
            asyncio.all_tasks()
        )

        engine, transport = make_engine(tmp_path)

        transport.close_gate = asyncio.Event()

        await engine.start()

        previous = engine.status

        stop_task = asyncio.create_task(
            engine.stop()
        )

        try:

            await wait(
                transport.close_started.wait()
            )

            stopping = await wait(
                engine.wait_for_status(
                    after_revision=previous.revision
                )
            )

            assert stopping.stopping

            assert stopping.started

            assert not engine.is_online

            stop_task.cancel()

            await asyncio.sleep(0)

            assert not stop_task.done()

            stop_task.cancel()

            await asyncio.sleep(0)

            assert not stop_task.done()

            assert engine.status.stopping

            assert transport.close_calls == 1

            transport.close_gate.set()

            with pytest.raises(asyncio.CancelledError):

                await wait(stop_task)

            assert engine.state == ClientState.STOPPED

            assert not engine.status.stopping

            assert not engine.status.cleanup_failed

            assert not engine.started

            assert transport.close_calls == 1

        finally:

            transport.close_gate.set()

            await asyncio.gather(
                stop_task,
                return_exceptions=True
            )

            await engine.stop()

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

    asyncio.run(scenario())


def test_engine_cleanup_failure_is_observable(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        transport.close_error = RuntimeError(
            "private-transport-diagnostic"
        )

        await engine.start()

        with pytest.raises(ClientEngineError) as captured:

            await engine.stop()

        assert str(captured.value) == (
            "Client resource cleanup failed"
        )

        assert (
            "private-transport-diagnostic"
            not in str(captured.value)
        )

        assert engine.state == ClientState.STOPPED

        assert engine.status.cleanup_failed

        assert not engine.started

        assert not engine.status.stopping

        assert not engine.is_online

        assert transport.close_calls == 1

        # A failed cleanup must never be reported
        # as a successful subsequent stop.

        with pytest.raises(ClientEngineError):

            await engine.stop()

        with pytest.raises(ClientEngineStateError):

            await engine.start()

        assert transport.close_calls == 1

    asyncio.run(scenario())


def test_engine_concurrent_stop(tmp_path):

    async def scenario():

        engine, transport = make_engine(tmp_path)

        transport.close_gate = asyncio.Event()

        await engine.start()

        first = asyncio.create_task(
            engine.stop()
        )

        second = asyncio.create_task(
            engine.stop()
        )

        try:

            await wait(
                transport.close_started.wait()
            )

            assert engine.status.stopping

            assert not first.done()

            assert not second.done()

            assert transport.close_calls == 1

            transport.close_gate.set()

            await wait(
                asyncio.gather(
                    first,
                    second
                )
            )

            assert engine.state == ClientState.STOPPED

            assert not engine.status.cleanup_failed

            assert transport.close_calls == 1

        finally:

            transport.close_gate.set()

            await asyncio.gather(
                first,
                second,
                return_exceptions=True
            )

            await engine.stop()

    asyncio.run(scenario())
