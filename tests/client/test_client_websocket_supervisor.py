"""WebSocket reconnection policy and supervisor tests."""

import asyncio
import math

import pytest

from Client.config import ClientConfig

from Client.websocket import (
    WebSocketAuthenticationError,
    WebSocketClosedError,
    WebSocketConfirmationTimeoutError,
    WebSocketHandshakeError,
    WebSocketHeartbeatTimeoutError,
    WebSocketTimeoutError,
    WebSocketTransportError,
    WebSocketTransportStateError
)

from Client.websocket_models import (
    WebSocketProtocolError
)

from Client.websocket_supervisor import (
    ReconnectBackoff,
    ReconnectDecision,
    classify_reconnect_error
)


@pytest.fixture
def config_factory(tmp_path):

    def create(**kwargs):

        return ClientConfig(
            base_url="http://127.0.0.1:8001",
            database_path=tmp_path / "unused.db",
            test_mode=True,
            **kwargs
        )

    return create


@pytest.mark.parametrize(
    "code",
    [
        1000,
        1001,
        1006,
        1011,
        1012,
        1013,
        4408
    ]
)
def test_retryable_close_codes(code):

    error = WebSocketClosedError(
        received_code=(
            None if code == 1006 else code
        ),
        sent_code=None
    )

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.RETRY
    )


@pytest.mark.parametrize(
    "code",
    [
        1002,
        1003,
        1007,
        1008,
        1009,
        1010,
        1015,
        4000,
        4403,
        4499
    ]
)
def test_fatal_close_codes(code):

    error = WebSocketClosedError(
        received_code=code,
        sent_code=None
    )

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.FATAL
    )


def test_authentication_close_code():

    error = WebSocketClosedError(
        received_code=4401,
        sent_code=None
    )

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.AUTH_REQUIRED
    )


@pytest.mark.parametrize(
    "code",
    [
        1002,
        1003,
        1007,
        1008,
        1009,
        1010,
        1015
    ]
)
def test_fatal_sent_close_code_without_received_code(code):

    error = WebSocketClosedError(
        received_code=None,
        sent_code=code
    )

    assert error.code == 1006

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.FATAL
    )


def test_local_protocol_failure_overrides_remote_normal_close():

    error = WebSocketClosedError(
        received_code=1000,
        sent_code=1002
    )

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.FATAL
    )


def test_native_heartbeat_close_is_retryable():

    error = WebSocketClosedError(
        received_code=None,
        sent_code=1011
    )

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.RETRY
    )


@pytest.mark.parametrize(
    "status",
    [429, 502, 503, 504]
)
def test_retryable_http_status(status):

    error = WebSocketHandshakeError(status)

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.RETRY
    )


@pytest.mark.parametrize(
    "status",
    [401, 403]
)
def test_authentication_http_status(status):

    error = WebSocketHandshakeError(status)

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.AUTH_REQUIRED
    )


@pytest.mark.parametrize(
    "status",
    [
        301,
        302,
        307,
        308,
        400,
        404,
        405,
        426,
        500,
        501
    ]
)
def test_fatal_http_status(status):

    error = WebSocketHandshakeError(status)

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.FATAL
    )


@pytest.mark.parametrize(
    "error",
    [
        WebSocketTimeoutError("timeout"),
        WebSocketConfirmationTimeoutError("timeout"),
        WebSocketHeartbeatTimeoutError("receive_ping"),
        WebSocketHeartbeatTimeoutError("send_pong"),
        WebSocketTransportError("network failure")
    ]
)
def test_retryable_transport_errors(error):

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.RETRY
    )


@pytest.mark.parametrize(
    "error",
    [
        WebSocketAuthenticationError("identity mismatch"),
        WebSocketTransportStateError("invalid state"),
        WebSocketProtocolError("invalid event"),
        ValueError("invalid value"),
        RuntimeError("unexpected failure"),
        TypeError("unexpected type")
    ]
)
def test_fatal_errors(error):

    assert (
        classify_reconnect_error(error)
        == ReconnectDecision.FATAL
    )


def test_unknown_transport_subclass_is_fatal():

    class UnknownTransportError(
        WebSocketTransportError
    ):
        pass

    assert (
        classify_reconnect_error(
            UnknownTransportError("unknown")
        )
        == ReconnectDecision.FATAL
    )


def test_cancellation_never_reconnects():

    assert (
        classify_reconnect_error(
            asyncio.CancelledError()
        )
        == ReconnectDecision.STOP
    )


def test_backoff_initial_state(config_factory):

    backoff = ReconnectBackoff(
        config_factory()
    )

    assert backoff.attempts == 0

    assert backoff.next_ceiling == 1.0


def test_exponential_backoff_ceiling(config_factory):

    backoff = ReconnectBackoff(
        config_factory(),
        random_source=lambda: 1.0
    )

    delays = [
        backoff.next_delay()
        for _ in range(10)
    ]

    assert delays == [
        1.0,
        2.0,
        4.0,
        8.0,
        16.0,
        30.0,
        30.0,
        30.0,
        30.0,
        30.0
    ]

    assert backoff.attempts == 10

    assert backoff.next_ceiling == 30.0


@pytest.mark.parametrize(
    "sample, expected",
    [
        (0.0, 0.5),
        (0.25, 0.625),
        (0.5, 0.75),
        (0.75, 0.875),
        (1.0, 1.0)
    ]
)
def test_equal_jitter(
    config_factory,
    sample,
    expected
):

    backoff = ReconnectBackoff(
        config_factory(),
        random_source=lambda: sample
    )

    assert backoff.next_delay() == expected


def test_jitter_bounds(config_factory):

    backoff = ReconnectBackoff(
        config_factory()
    )

    for _ in range(1000):

        ceiling = backoff.next_ceiling

        delay = backoff.next_delay()

        assert ceiling / 2 <= delay <= ceiling

        assert delay <= 30.0

        assert delay > 0


def test_custom_configuration(config_factory):

    config = config_factory(
        reconnect_initial_delay=2.0,
        reconnect_max_delay=5.0
    )

    backoff = ReconnectBackoff(
        config,
        random_source=lambda: 1.0
    )

    assert [
        backoff.next_delay()
        for _ in range(5)
    ] == [
        2.0,
        4.0,
        5.0,
        5.0,
        5.0
    ]


def test_fractional_configuration(config_factory):

    config = config_factory(
        reconnect_initial_delay=0.1,
        reconnect_max_delay=0.3
    )

    backoff = ReconnectBackoff(
        config,
        random_source=lambda: 1.0
    )

    assert [
        backoff.next_delay()
        for _ in range(5)
    ] == pytest.approx([
        0.1,
        0.2,
        0.3,
        0.3,
        0.3
    ])


def test_equal_initial_and_maximum_delay(config_factory):

    backoff = ReconnectBackoff(
        config_factory(
            reconnect_initial_delay=2.0,
            reconnect_max_delay=2.0
        ),
        random_source=lambda: 1.0
    )

    assert [
        backoff.next_delay()
        for _ in range(5)
    ] == [2.0] * 5


def test_backoff_reset(config_factory):

    backoff = ReconnectBackoff(
        config_factory(),
        random_source=lambda: 1.0
    )

    for _ in range(20):

        backoff.next_delay()

    assert backoff.attempts == 20

    assert backoff.next_ceiling == 30.0

    backoff.reset()

    assert backoff.attempts == 0

    assert backoff.next_ceiling == 1.0

    assert backoff.next_delay() == 1.0

    assert backoff.attempts == 1


def test_backoff_instances_are_independent(config_factory):

    config = config_factory()

    first = ReconnectBackoff(
        config,
        random_source=lambda: 1.0
    )

    second = ReconnectBackoff(
        config,
        random_source=lambda: 1.0
    )

    for _ in range(10):

        first.next_delay()

    assert first.next_ceiling == 30.0

    assert second.next_ceiling == 1.0

    assert second.attempts == 0

    assert second.next_delay() == 1.0


def test_large_retry_count_does_not_overflow(config_factory):

    backoff = ReconnectBackoff(
        config_factory(),
        random_source=lambda: 1.0
    )

    for _ in range(100_000):

        delay = backoff.next_delay()

        assert math.isfinite(delay)

        assert 0 < delay <= 30.0

    assert backoff.attempts == 100_000

    assert backoff.next_ceiling == 30.0


def test_large_finite_delay_does_not_overflow(config_factory):

    backoff = ReconnectBackoff(
        config_factory(
            reconnect_initial_delay=1e308,
            reconnect_max_delay=1.5e308
        ),
        random_source=lambda: 1.0
    )

    assert backoff.next_delay() == 1e308

    assert backoff.next_delay() == 1.5e308

    assert math.isfinite(backoff.next_ceiling)


def test_smallest_positive_delay_remains_positive(config_factory):

    smallest = math.ulp(0.0)

    backoff = ReconnectBackoff(
        config_factory(
            reconnect_initial_delay=smallest,
            reconnect_max_delay=1.0
        ),
        random_source=lambda: 0.0
    )

    assert backoff.next_delay() == smallest


@pytest.mark.parametrize(
    "sample",
    [
        -0.1,
        1.1,
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
        False,
        None,
        "0.5"
    ]
)
def test_invalid_random_sample(config_factory, sample):

    backoff = ReconnectBackoff(
        config_factory(),
        random_source=lambda: sample
    )

    with pytest.raises(ValueError):

        backoff.next_delay()

    assert backoff.attempts == 0

    assert backoff.next_ceiling == 1.0


def test_invalid_random_source(config_factory):

    with pytest.raises(ValueError):

        ReconnectBackoff(
            config_factory(),
            random_source=1
        )


def test_random_source_failure_does_not_advance_backoff(
    config_factory
):

    def broken_random():

        raise RuntimeError("random source failure")

    backoff = ReconnectBackoff(
        config_factory(),
        random_source=broken_random
    )

    with pytest.raises(RuntimeError):

        backoff.next_delay()

    assert backoff.attempts == 0

    assert backoff.next_ceiling == 1.0


def test_backoff_has_no_storage_side_effects(
    config_factory,
    tmp_path
):

    backoff = ReconnectBackoff(
        config_factory()
    )

    for _ in range(100):

        backoff.next_delay()

    backoff.reset()

    assert not list(tmp_path.iterdir())


from uuid import uuid4

import Client.websocket_supervisor as supervisor_module

from Client.websocket_supervisor import (
    SupervisorCredentials,
    SupervisorCleanupError,
    SupervisorState,
    WebSocketSupervisor
)


SUPERVISOR_USER_ID = str(uuid4())

SUPERVISOR_TOKEN = "private-test-token"

SUPERVISOR_SESSION = "private-test-session"


def make_credentials(**changes):

    values = {
        "session_key": SUPERVISOR_SESSION,
        "user_id": SUPERVISOR_USER_ID,
        "access_token": SUPERVISOR_TOKEN
    }

    values.update(changes)

    return SupervisorCredentials(**values)


class FakeSupervisorClient:

    def __init__(self):

        self.is_connected = False

        self.connect_calls = []

        self.close_calls = 0

        self.active_receivers = 0

        self.maximum_receivers = 0

        self.connect_errors = []

        self.close_error = None

        self.connect_gate = None

        self.close_gate = None

        self.connect_started = asyncio.Event()

        self.close_started = asyncio.Event()

        self.receivers_started = asyncio.Queue()

        self.receiver_results = asyncio.Queue()

        self.on_connect = None

    async def connect(
        self,
        *,
        access_token,
        expected_user_id
    ):

        assert not self.is_connected

        assert self.active_receivers == 0

        self.connect_calls.append(
            (access_token, expected_user_id)
        )

        self.connect_started.set()

        if self.connect_gate is not None:

            await self.connect_gate.wait()

        if self.connect_errors:

            raise self.connect_errors.pop(0)

        self.is_connected = True

        if self.on_connect is not None:

            self.on_connect()

    async def run_receiver(self):

        self.active_receivers += 1

        self.maximum_receivers = max(
            self.maximum_receivers,
            self.active_receivers
        )

        self.receivers_started.put_nowait(
            len(self.connect_calls)
        )

        try:

            result = await self.receiver_results.get()

            if isinstance(result, BaseException):

                raise result

            return result

        finally:

            self.active_receivers -= 1

            self.is_connected = False

    async def aclose(self):

        self.close_calls += 1

        self.close_started.set()

        assert self.active_receivers == 0

        if self.close_gate is not None:

            await self.close_gate.wait()

        if self.close_error is not None:

            raise self.close_error

        self.is_connected = False


class ControlledSleep:

    def __init__(self):

        self.delays = asyncio.Queue()

        self.permits = asyncio.Queue()

    async def __call__(self, delay):

        self.delays.put_nowait(delay)

        await self.permits.get()

    def release(self):

        self.permits.put_nowait(None)


class SupervisorHarness:

    def __init__(
        self,
        config,
        monkeypatch
    ):

        self.client = FakeSupervisorClient()

        self.sleep = ControlledSleep()

        self.credentials = make_credentials()

        monkeypatch.setattr(
            supervisor_module,
            "WebSocketClient",
            lambda config: self.client
        )

        self.supervisor = WebSocketSupervisor(
            config,
            credential_provider=lambda: self.credentials,
            random_source=lambda: 1.0,
            sleep=self.sleep
        )

    def start(self):

        return asyncio.create_task(
            self.supervisor.run()
        )

    async def receiver_started(self):

        return await asyncio.wait_for(
            self.client.receivers_started.get(),
            timeout=2.0
        )

    async def next_delay(self):

        return await asyncio.wait_for(
            self.sleep.delays.get(),
            timeout=2.0
        )

    def fail_receiver(self, error):

        self.client.receiver_results.put_nowait(
            error
        )


@pytest.fixture
def supervisor_factory(
    config_factory,
    monkeypatch
):

    def create(**kwargs):

        return SupervisorHarness(
            config_factory(**kwargs),
            monkeypatch
        )

    return create


def remote_close(code):

    return WebSocketClosedError(
        received_code=(
            None if code == 1006 else code
        ),
        sent_code=None
    )


def test_supervisor_credentials_hide_secrets():

    credentials = make_credentials()

    assert SUPERVISOR_TOKEN not in repr(credentials)

    assert SUPERVISOR_SESSION not in repr(credentials)


@pytest.mark.parametrize(
    "changes",
    [
        {"session_key": ""},
        {"session_key": None},
        {"user_id": "invalid"},
        {"user_id": None},
        {"access_token": ""},
        {"access_token": None},
        {"access_token": "invalid token"},
        {"access_token": "invalid\nheader"}
    ]
)
def test_supervisor_invalid_credentials(changes):

    with pytest.raises(ValueError):

        make_credentials(**changes)


def test_supervisor_normalizes_user_id():

    credentials = make_credentials(
        user_id=SUPERVISOR_USER_ID.upper()
    )

    assert credentials.user_id == SUPERVISOR_USER_ID


def test_supervisor_initial_state(supervisor_factory):

    h = supervisor_factory()

    s = h.supervisor

    assert s.state == SupervisorState.IDLE

    assert not s.running

    assert not s.is_connected

    assert not s.cleanup_required

    assert s.connection_generation == 0

    assert s.retry_attempts == 0

    assert s.last_decision is None

    assert not s.confirm_recovery(0)


def test_supervisor_first_connection_is_immediate(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        task = h.start()

        try:

            assert await h.receiver_started() == 1

            assert s.state == SupervisorState.CONNECTED

            assert s.is_connected

            assert s.connection_generation == 1

            assert s.retry_attempts == 0

            assert h.sleep.delays.empty()

            assert h.client.connect_calls == [
                (
                    SUPERVISOR_TOKEN,
                    SUPERVISOR_USER_ID
                )
            ]

        finally:

            await s.stop()

        assert task.done()

        assert s.state == SupervisorState.STOPPED

        assert not s.running

        assert not s.is_connected

        assert not s.cleanup_required

        assert h.client.close_calls == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "error",
    [
        remote_close(1000),
        remote_close(1001),
        remote_close(1006),
        remote_close(1011),
        remote_close(1012),
        remote_close(1013),
        remote_close(4408),
        WebSocketHeartbeatTimeoutError(
            "receive_ping"
        ),
        WebSocketHeartbeatTimeoutError(
            "send_pong"
        ),
        WebSocketTransportError(
            "network failure"
        )
    ]
)
def test_supervisor_reconnects_after_receiver_failure(
    supervisor_factory,
    error
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.start()

        try:

            await h.receiver_started()

            h.fail_receiver(error)

            assert await h.next_delay() == 1.0

            assert s.state == SupervisorState.BACKOFF

            assert s.last_decision == ReconnectDecision.RETRY

            assert not s.is_connected

            assert not s.cleanup_required

            assert h.client.close_calls == 1

            h.sleep.release()

            assert await h.receiver_started() == 2

            assert s.is_connected

            assert s.connection_generation == 2

            assert s.retry_attempts == 1

            assert h.client.maximum_receivers == 1

        finally:

            await s.stop()

        assert h.client.close_calls == 2

    asyncio.run(scenario())


def test_supervisor_retries_initial_connection_failure(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.client.connect_errors.extend([
            WebSocketTimeoutError("timeout"),
            WebSocketHandshakeError(503)
        ])

        h.start()

        try:

            assert await h.next_delay() == 1.0

            assert s.connection_generation == 0

            assert h.client.close_calls == 1

            h.sleep.release()

            assert await h.next_delay() == 2.0

            assert h.client.close_calls == 2

            h.sleep.release()

            assert await h.receiver_started() == 3

            assert s.connection_generation == 1

            assert s.retry_attempts == 2

        finally:

            await s.stop()

    asyncio.run(scenario())


def test_supervisor_backoff_is_not_reset_by_handshake(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.start()

        try:

            await h.receiver_started()

            for delay in [1, 2, 4, 8, 16, 30, 30]:

                h.fail_receiver(
                    remote_close(1006)
                )

                assert await h.next_delay() == delay

                h.sleep.release()

                await h.receiver_started()

            assert s.retry_attempts == 7

            assert s.connection_generation == 8

        finally:

            await s.stop()

    asyncio.run(scenario())


def test_supervisor_recovery_confirmation_resets_backoff(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.start()

        try:

            await h.receiver_started()

            old_generation = s.connection_generation

            h.fail_receiver(remote_close(1006))

            assert await h.next_delay() == 1.0

            assert not s.confirm_recovery(
                old_generation
            )

            h.sleep.release()

            await h.receiver_started()

            generation = s.connection_generation

            assert generation != old_generation

            assert not s.confirm_recovery(
                old_generation
            )

            assert not s.confirm_recovery(True)

            assert s.retry_attempts == 1

            assert s.confirm_recovery(generation)

            assert s.retry_attempts == 0

            assert s.confirm_recovery(generation)

            h.fail_receiver(remote_close(1006))

            assert await h.next_delay() == 1.0

        finally:

            await s.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "error",
    [
        remote_close(4401),
        WebSocketHandshakeError(401),
        WebSocketHandshakeError(403)
    ]
)
def test_supervisor_authentication_failure_stops_retry(
    supervisor_factory,
    error
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        task = h.start()

        await h.receiver_started()

        h.fail_receiver(error)

        await asyncio.wait_for(
            task,
            timeout=2.0
        )

        assert s.state == SupervisorState.AUTH_REQUIRED

        assert s.last_decision == ReconnectDecision.AUTH_REQUIRED

        assert not s.running

        assert not s.is_connected

        assert not s.cleanup_required

        assert h.client.close_calls == 1

        assert h.sleep.delays.empty()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "error",
    [
        remote_close(1003),
        remote_close(1008),
        remote_close(1009),
        WebSocketAuthenticationError(
            "identity mismatch"
        ),
        WebSocketProtocolError(
            "invalid protocol"
        ),
        WebSocketTransportStateError(
            "invalid state"
        ),
        RuntimeError(
            "unexpected error"
        )
    ]
)
def test_supervisor_fatal_failure_is_propagated(
    supervisor_factory,
    error
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        task = h.start()

        await h.receiver_started()

        h.fail_receiver(error)

        with pytest.raises(type(error)) as captured:

            await asyncio.wait_for(
                task,
                timeout=2.0
            )

        assert captured.value is error

        assert s.state == SupervisorState.FAILED

        assert s.last_decision == ReconnectDecision.FATAL

        assert h.client.close_calls == 1

        assert not s.cleanup_required

        assert h.sleep.delays.empty()

    asyncio.run(scenario())


def test_supervisor_missing_initial_session(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.credentials = None

        await asyncio.wait_for(
            h.start(),
            timeout=2.0
        )

        assert s.state == SupervisorState.AUTH_REQUIRED

        assert not h.client.connect_calls

        assert h.client.close_calls == 0

        assert h.sleep.delays.empty()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "replacement",
    [
        None,
        make_credentials(
            session_key="different-session"
        ),
        make_credentials(
            user_id=str(uuid4())
        ),
        make_credentials(
            access_token="different-token"
        )
    ]
)
def test_supervisor_session_change_during_backoff(
    supervisor_factory,
    replacement
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        task = h.start()

        await h.receiver_started()

        h.fail_receiver(remote_close(1006))

        assert await h.next_delay() == 1.0

        h.credentials = replacement

        h.sleep.release()

        await asyncio.wait_for(
            task,
            timeout=2.0
        )

        assert s.state == SupervisorState.AUTH_REQUIRED

        assert len(h.client.connect_calls) == 1

        assert h.client.close_calls == 1

        assert not s.cleanup_required

    asyncio.run(scenario())


def test_supervisor_session_change_during_connect(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.client.on_connect = lambda: setattr(
            h,
            "credentials",
            None
        )

        await asyncio.wait_for(
            h.start(),
            timeout=2.0
        )

        assert s.state == SupervisorState.AUTH_REQUIRED

        assert s.connection_generation == 0

        assert h.client.maximum_receivers == 0

        assert h.client.close_calls == 1

        assert not s.cleanup_required

    asyncio.run(scenario())


def test_supervisor_duplicate_run_rejected(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.start()

        try:

            await h.receiver_started()

            with pytest.raises(
                WebSocketTransportStateError
            ):

                await s.run()

            assert s.is_connected

            assert len(h.client.connect_calls) == 1

            assert h.client.maximum_receivers == 1

        finally:

            await s.stop()

    asyncio.run(scenario())


def test_supervisor_stop_during_backoff(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        task = h.start()

        await h.receiver_started()

        h.fail_receiver(remote_close(1006))

        await h.next_delay()

        await s.stop()

        assert task.cancelled()

        assert s.state == SupervisorState.STOPPED

        assert s.last_decision == ReconnectDecision.STOP

        assert len(h.client.connect_calls) == 1

        assert h.client.close_calls == 1

        assert not s.cleanup_required

    asyncio.run(scenario())


def test_supervisor_stop_during_connect(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.client.connect_gate = asyncio.Event()

        task = h.start()

        await asyncio.wait_for(
            h.client.connect_started.wait(),
            timeout=2.0
        )

        await s.stop()

        assert task.cancelled()

        assert s.state == SupervisorState.STOPPED

        assert h.client.close_calls == 1

        assert h.client.maximum_receivers == 0

        assert not s.cleanup_required

    asyncio.run(scenario())


def test_supervisor_concurrent_stop_is_idempotent(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.start()

        await h.receiver_started()

        await asyncio.gather(
            s.stop(),
            s.stop(),
            s.stop()
        )

        assert s.state == SupervisorState.STOPPED

        assert h.client.close_calls == 1

        assert not s.running

        assert h.client.active_receivers == 0

    asyncio.run(scenario())


def test_supervisor_stop_during_cleanup(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.client.close_gate = asyncio.Event()

        task = h.start()

        await h.receiver_started()

        h.fail_receiver(remote_close(1006))

        await asyncio.wait_for(
            h.client.close_started.wait(),
            timeout=2.0
        )

        stop_task = asyncio.create_task(
            s.stop()
        )

        try:

            await asyncio.sleep(0)

            assert not stop_task.done()

            assert s.state == SupervisorState.CLOSING

            assert len(h.client.connect_calls) == 1

        finally:

            h.client.close_gate.set()

            await asyncio.wait_for(
                stop_task,
                timeout=2.0
            )

        await task

        assert s.state == SupervisorState.STOPPED

        assert h.client.close_calls == 1

        assert h.sleep.delays.empty()

        assert not s.cleanup_required

    asyncio.run(scenario())


def test_supervisor_external_cancellation_preserves_cleanup(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.client.close_gate = asyncio.Event()

        task = h.start()

        await h.receiver_started()

        h.fail_receiver(remote_close(1006))

        await asyncio.wait_for(
            h.client.close_started.wait(),
            timeout=2.0
        )

        try:

            task.cancel()

            await asyncio.sleep(0)

            task.cancel()

            await asyncio.sleep(0)

            assert not task.done()

        finally:

            h.client.close_gate.set()

        with pytest.raises(asyncio.CancelledError):

            await asyncio.wait_for(
                task,
                timeout=2.0
            )

        assert s.state == SupervisorState.STOPPED

        assert not s.cleanup_required

        assert h.client.close_calls == 1

        assert h.sleep.delays.empty()

    asyncio.run(scenario())


def test_supervisor_cleanup_failure_blocks_restart(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.client.close_error = RuntimeError(
            "private-cleanup-details"
        )

        task = h.start()

        await h.receiver_started()

        h.fail_receiver(remote_close(1006))

        with pytest.raises(
            SupervisorCleanupError
        ) as captured:

            await asyncio.wait_for(
                task,
                timeout=2.0
            )

        assert (
            "private-cleanup-details"
            not in str(captured.value)
        )

        assert s.state == SupervisorState.FAILED

        assert s.cleanup_required

        assert h.sleep.delays.empty()

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await s.run()

        assert len(h.client.connect_calls) == 1

        h.client.close_error = None

        await s.stop()

        assert s.state == SupervisorState.STOPPED

        assert not s.cleanup_required

        assert h.client.close_calls == 2

    asyncio.run(scenario())


def test_supervisor_generations_not_reused_after_restart(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.start()

        await h.receiver_started()

        old_generation = s.connection_generation

        await s.stop()

        h.credentials = make_credentials(
            session_key="new-session"
        )

        h.start()

        try:

            await h.receiver_started()

            assert (
                s.connection_generation
                == old_generation + 1
            )

            assert not s.confirm_recovery(
                old_generation
            )

        finally:

            await s.stop()

    asyncio.run(scenario())


def test_supervisor_unexpected_receiver_return_is_fatal(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        task = h.start()

        await h.receiver_started()

        h.client.receiver_results.put_nowait(None)

        with pytest.raises(
            WebSocketTransportStateError
        ):

            await asyncio.wait_for(
                task,
                timeout=2.0
            )

        assert s.state == SupervisorState.FAILED

        assert not s.cleanup_required

        assert h.client.close_calls == 1

        assert h.sleep.delays.empty()

    asyncio.run(scenario())


def test_supervisor_invalid_provider_result_is_fatal(
    supervisor_factory
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        h.credentials = "invalid-provider-result"

        with pytest.raises(TypeError):

            await asyncio.wait_for(
                h.start(),
                timeout=2.0
            )

        assert s.state == SupervisorState.FAILED

        assert not h.client.connect_calls

        assert not s.running

    asyncio.run(scenario())


def test_supervisor_no_orphan_tasks_or_storage(
    supervisor_factory,
    tmp_path
):

    async def scenario():

        h = supervisor_factory()

        s = h.supervisor

        original_tasks = set(
            asyncio.all_tasks()
        )

        h.start()

        try:

            await h.receiver_started()

            for _ in range(5):

                h.fail_receiver(
                    remote_close(1006)
                )

                await h.next_delay()

                h.sleep.release()

                await h.receiver_started()

        finally:

            await s.stop()

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

        assert h.client.maximum_receivers == 1

        assert h.client.active_receivers == 0

        assert h.client.close_calls == 6

        assert not s.cleanup_required

        assert not list(tmp_path.iterdir())

    asyncio.run(scenario())


class NotificationSupervisorClient(FakeSupervisorClient):
    """Simulated client with connection-scoped notifications."""

    def __init__(self):

        super().__init__()

        self._pending_notification = False

        self._notification_signal = asyncio.Event()

        self.notification_waiting = asyncio.Event()

    @property
    def pending_sync(self):

        return (
            self.is_connected
            and self._pending_notification
        )

    def notify(self):

        assert self.is_connected

        self._pending_notification = True

        self._notification_signal.set()

    def take_pending_sync(self):

        if not self.is_connected:

            raise WebSocketTransportStateError(
                "Connection unavailable"
            )

        pending = self._pending_notification

        self._pending_notification = False

        self._notification_signal.clear()

        return pending

    async def wait_for_sync(self):

        signal = self._notification_signal

        self.notification_waiting.set()

        while True:

            if (
                not self.is_connected
                or signal is not self._notification_signal
            ):

                raise WebSocketTransportStateError(
                    "Connection changed"
                )

            if self._pending_notification:

                return

            await signal.wait()

    async def run_receiver(self):

        try:

            await super().run_receiver()

        finally:

            self._pending_notification = False

            self._notification_signal.set()

            self._notification_signal = asyncio.Event()


@pytest.fixture
def notification_factory(
    config_factory,
    monkeypatch
):

    def create():

        client = NotificationSupervisorClient()

        sleep = ControlledSleep()

        credentials = make_credentials()

        monkeypatch.setattr(
            supervisor_module,
            "WebSocketClient",
            lambda config: client
        )

        supervisor = WebSocketSupervisor(
            config_factory(),
            credential_provider=lambda: credentials,
            random_source=lambda: 1.0,
            sleep=sleep
        )

        return supervisor, client, sleep

    return create


async def notification_receiver_started(client):

    return await asyncio.wait_for(
        client.receivers_started.get(),
        timeout=2.0
    )


async def notification_backoff_started(sleep):

    return await asyncio.wait_for(
        sleep.delays.get(),
        timeout=2.0
    )


async def notification_stop(supervisor, task):

    try:

        await asyncio.wait_for(
            supervisor.stop(),
            timeout=2.0
        )

    finally:

        if not task.done():

            task.cancel()

        await asyncio.gather(
            task,
            return_exceptions=True
        )


def test_notification_interface_requires_running_supervisor(
    notification_factory
):

    async def scenario():

        supervisor, _, _ = notification_factory()

        assert not supervisor.is_current_generation(0)

        assert not supervisor.is_current_generation(1)

        with pytest.raises(WebSocketTransportStateError):

            await supervisor.wait_for_connection()

        with pytest.raises(WebSocketTransportStateError):

            supervisor.pending_sync(1)

        with pytest.raises(WebSocketTransportStateError):

            supervisor.take_pending_sync(1)

        with pytest.raises(WebSocketTransportStateError):

            await supervisor.wait_for_sync(1)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "generation",
    [-1, True, False, None, "1", 1.0]
)
def test_notification_invalid_connection_generation(
    notification_factory,
    generation
):

    async def scenario():

        supervisor, _, _ = notification_factory()

        with pytest.raises(ValueError):

            await supervisor.wait_for_connection(
                after_generation=generation
            )

    asyncio.run(scenario())


def test_notification_wait_for_first_connection(
    notification_factory
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        client.connect_gate = asyncio.Event()

        task = asyncio.create_task(
            supervisor.run()
        )

        waiter = None

        try:

            await asyncio.wait_for(
                client.connect_started.wait(),
                timeout=2.0
            )

            waiter = asyncio.create_task(
                supervisor.wait_for_connection()
            )

            await asyncio.sleep(0)

            assert not waiter.done()

            assert supervisor.state == SupervisorState.CONNECTING

            client.connect_gate.set()

            generation = await asyncio.wait_for(
                waiter,
                timeout=2.0
            )

            assert generation == 1

            assert supervisor.is_current_generation(
                generation
            )

            assert await supervisor.wait_for_connection() == 1

        finally:

            if waiter is not None:

                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True
                )

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_wait_for_next_generation(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        waiter = None

        try:

            await notification_receiver_started(client)

            first = supervisor.connection_generation

            waiter = asyncio.create_task(
                supervisor.wait_for_connection(
                    after_generation=first
                )
            )

            await asyncio.sleep(0)

            assert not waiter.done()

            client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await notification_backoff_started(sleep)

            assert not waiter.done()

            assert not supervisor.is_current_generation(first)

            sleep.release()

            second = await asyncio.wait_for(
                waiter,
                timeout=2.0
            )

            assert second == first + 1

            assert supervisor.is_current_generation(second)

            assert not supervisor.is_current_generation(first)

        finally:

            if waiter is not None:

                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True
                )

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "generation",
    [0, -1, 2, True, False, None, "1", 1.0]
)
def test_notification_rejects_invalid_or_stale_generation(
    notification_factory,
    generation
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        try:

            await notification_receiver_started(client)

            assert supervisor.connection_generation == 1

            client.notify()

            assert not supervisor.is_current_generation(
                generation
            )

            with pytest.raises(WebSocketTransportStateError):

                supervisor.pending_sync(generation)

            with pytest.raises(WebSocketTransportStateError):

                supervisor.take_pending_sync(generation)

            with pytest.raises(WebSocketTransportStateError):

                await supervisor.wait_for_sync(generation)

            assert supervisor.pending_sync(1)

        finally:

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_signals_are_coalesced(
    notification_factory
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        try:

            await notification_receiver_started(client)

            generation = supervisor.connection_generation

            assert not supervisor.pending_sync(generation)

            assert not supervisor.take_pending_sync(generation)

            for _ in range(100):

                client.notify()

            await asyncio.wait_for(
                supervisor.wait_for_sync(generation),
                timeout=2.0
            )

            assert supervisor.pending_sync(generation)

            assert supervisor.take_pending_sync(generation)

            assert not supervisor.pending_sync(generation)

            assert not supervisor.take_pending_sync(generation)

            client.notify()

            assert supervisor.pending_sync(generation)

        finally:

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_wait_does_not_consume_signal(
    notification_factory
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        waiter = None

        try:

            await notification_receiver_started(client)

            generation = supervisor.connection_generation

            waiter = asyncio.create_task(
                supervisor.wait_for_sync(generation)
            )

            await asyncio.wait_for(
                client.notification_waiting.wait(),
                timeout=2.0
            )

            assert not waiter.done()

            client.notify()

            await asyncio.wait_for(
                waiter,
                timeout=2.0
            )

            assert supervisor.pending_sync(generation)

            assert supervisor.take_pending_sync(generation)

        finally:

            if waiter is not None:

                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True
                )

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_wait_cancel_does_not_stop_receiver(
    notification_factory
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        try:

            await notification_receiver_started(client)

            generation = supervisor.connection_generation

            waiter = asyncio.create_task(
                supervisor.wait_for_sync(generation)
            )

            await asyncio.wait_for(
                client.notification_waiting.wait(),
                timeout=2.0
            )

            waiter.cancel()

            with pytest.raises(asyncio.CancelledError):

                await waiter

            assert supervisor.is_connected

            assert client.active_receivers == 1

            client.notify()

            await asyncio.wait_for(
                supervisor.wait_for_sync(generation),
                timeout=2.0
            )

            assert supervisor.take_pending_sync(generation)

        finally:

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_old_waiter_wakes_on_disconnect(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        waiter = None

        try:

            await notification_receiver_started(client)

            generation = supervisor.connection_generation

            waiter = asyncio.create_task(
                supervisor.wait_for_sync(generation)
            )

            await asyncio.wait_for(
                client.notification_waiting.wait(),
                timeout=2.0
            )

            client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await notification_backoff_started(sleep)

            with pytest.raises(WebSocketTransportStateError):

                await asyncio.wait_for(
                    waiter,
                    timeout=2.0
                )

            assert not supervisor.is_connected

        finally:

            if waiter is not None:

                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True
                )

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_old_generation_cannot_consume_new_signal(
    notification_factory
):

    async def scenario():

        supervisor, client, sleep = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        try:

            await notification_receiver_started(client)

            first = supervisor.connection_generation

            client.notify()

            client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await notification_backoff_started(sleep)

            sleep.release()

            await notification_receiver_started(client)

            second = supervisor.connection_generation

            assert second == first + 1

            assert not supervisor.pending_sync(second)

            client.notify()

            with pytest.raises(WebSocketTransportStateError):

                supervisor.take_pending_sync(first)

            assert supervisor.pending_sync(second)

            assert supervisor.take_pending_sync(second)

            assert not supervisor.pending_sync(second)

        finally:

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_generation_is_checked_after_wait(
    notification_factory,
    monkeypatch
):

    async def scenario():

        supervisor, client, sleep = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        entered = asyncio.Event()

        release = asyncio.Event()

        waiter = None

        async def delayed_wait():

            entered.set()

            await release.wait()

        try:

            await notification_receiver_started(client)

            first = supervisor.connection_generation

            monkeypatch.setattr(
                client,
                "wait_for_sync",
                delayed_wait
            )

            waiter = asyncio.create_task(
                supervisor.wait_for_sync(first)
            )

            await asyncio.wait_for(
                entered.wait(),
                timeout=2.0
            )

            client.receiver_results.put_nowait(
                remote_close(1006)
            )

            await notification_backoff_started(sleep)

            sleep.release()

            await notification_receiver_started(client)

            second = supervisor.connection_generation

            client.notify()

            release.set()

            with pytest.raises(WebSocketTransportStateError):

                await asyncio.wait_for(
                    waiter,
                    timeout=2.0
                )

            assert supervisor.pending_sync(second)

        finally:

            release.set()

            if waiter is not None:

                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True
                )

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "termination",
    ["stop", "auth", "fatal"]
)
def test_connection_waiter_wakes_on_terminal_state(
    notification_factory,
    termination
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        waiter = None

        try:

            await notification_receiver_started(client)

            generation = supervisor.connection_generation

            waiter = asyncio.create_task(
                supervisor.wait_for_connection(
                    after_generation=generation
                )
            )

            await asyncio.sleep(0)

            assert not waiter.done()

            if termination == "stop":

                await supervisor.stop()

            elif termination == "auth":

                client.receiver_results.put_nowait(
                    remote_close(4401)
                )

                await asyncio.wait_for(
                    task,
                    timeout=2.0
                )

            else:

                client.receiver_results.put_nowait(
                    remote_close(1008)
                )

                with pytest.raises(WebSocketClosedError):

                    await asyncio.wait_for(
                        task,
                        timeout=2.0
                    )

            with pytest.raises(WebSocketTransportStateError):

                await asyncio.wait_for(
                    waiter,
                    timeout=2.0
                )

            assert not supervisor.is_connected

        finally:

            if waiter is not None:

                waiter.cancel()

                await asyncio.gather(
                    waiter,
                    return_exceptions=True
                )

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_connection_waiter_cancellation_is_independent(
    notification_factory
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        task = asyncio.create_task(
            supervisor.run()
        )

        try:

            await notification_receiver_started(client)

            generation = supervisor.connection_generation

            waiter = asyncio.create_task(
                supervisor.wait_for_connection(
                    after_generation=generation
                )
            )

            await asyncio.sleep(0)

            waiter.cancel()

            with pytest.raises(asyncio.CancelledError):

                await waiter

            assert supervisor.is_connected

            assert supervisor.is_current_generation(generation)

            assert not task.done()

            assert client.active_receivers == 1

        finally:

            await notification_stop(supervisor, task)

    asyncio.run(scenario())


def test_notification_interface_has_no_storage_or_orphan_tasks(
    notification_factory,
    tmp_path
):

    async def scenario():

        supervisor, client, _ = notification_factory()

        original_tasks = set(
            asyncio.all_tasks()
        )

        task = asyncio.create_task(
            supervisor.run()
        )

        try:

            await notification_receiver_started(client)

            generation = supervisor.connection_generation

            for _ in range(100):

                client.notify()

                await supervisor.wait_for_sync(generation)

                assert supervisor.take_pending_sync(generation)

        finally:

            await notification_stop(supervisor, task)

        await asyncio.sleep(0)

        assert asyncio.all_tasks() <= original_tasks

        assert not list(tmp_path.iterdir())

        assert not supervisor.is_connected

    asyncio.run(scenario())
