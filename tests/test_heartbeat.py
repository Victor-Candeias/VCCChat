import pytest

from uuid import UUID

from Server.realtime.heartbeat import (
    HeartbeatSettings,
    HeartbeatState
)


class FakeClock:

    def __init__(self):

        self.now = 100.0

    def __call__(self):

        return self.now

    def advance(self, seconds):

        self.now += seconds


@pytest.fixture
def clock():

    return FakeClock()


@pytest.fixture
def heartbeat(clock):

    return HeartbeatState(
        HeartbeatSettings(
            interval=30,
            timeout=10
        ),
        clock=clock
    )


@pytest.mark.parametrize(
    "interval,timeout",
    [
        (0, 10),
        (-1, 10),
        (30, 0),
        (30, -1),
        (float("inf"), 10),
        (30, float("nan"))
    ]
)
def test_hb01_invalid_configuration(
    interval, timeout
):

    with pytest.raises(ValueError):

        HeartbeatSettings(
            interval=interval,
            timeout=timeout
        )


def test_hb02_default_configuration():

    settings = HeartbeatSettings()

    assert settings.interval == 30

    assert settings.timeout == 10


def test_hb03_environment_configuration(
    monkeypatch
):

    monkeypatch.setenv(
        "VCCCHAT_HEARTBEAT_INTERVAL",
        "5"
    )

    monkeypatch.setenv(
        "VCCCHAT_HEARTBEAT_TIMEOUT",
        "2"
    )

    settings = HeartbeatSettings.from_env()

    assert settings.interval == 5

    assert settings.timeout == 2


def test_hb04_initial_state(heartbeat):

    assert heartbeat.pending_ping_id is None

    assert not heartbeat.is_ping_due()

    assert not heartbeat.has_timed_out()

    assert heartbeat.last_rtt_ms is None

    assert heartbeat.successful_pongs == 0

    assert heartbeat.seconds_until_action() == 30


def test_hb05_ping_due(clock, heartbeat):

    clock.advance(29)

    assert not heartbeat.is_ping_due()

    clock.advance(1)

    assert heartbeat.is_ping_due()

    event = heartbeat.create_ping()

    assert event["type"] == "ping"

    UUID(event["event_id"])

    UUID(event["data"]["ping_id"])

    assert (
        heartbeat.pending_ping_id
        == event["data"]["ping_id"]
    )

    assert not heartbeat.is_ping_due()

    with pytest.raises(RuntimeError):

        heartbeat.create_ping()


def test_hb06_unique_ping_ids(clock, heartbeat):

    clock.advance(30)

    first = heartbeat.create_ping()

    assert heartbeat.accept_pong(
        first["data"]["ping_id"]
    )

    clock.advance(30)

    second = heartbeat.create_ping()

    assert (
        first["data"]["ping_id"]
        != second["data"]["ping_id"]
    )


def test_hb07_timeout(clock, heartbeat):

    clock.advance(30)

    heartbeat.create_ping()

    heartbeat.mark_ping_sent()

    clock.advance(9)

    assert not heartbeat.has_timed_out()

    assert heartbeat.seconds_until_action() == 1

    clock.advance(1)

    assert heartbeat.has_timed_out()

    assert heartbeat.seconds_until_action() == 0


def test_hb08_valid_pong_and_latency(
    clock, heartbeat
):

    clock.advance(30)

    event = heartbeat.create_ping()

    heartbeat.mark_ping_sent()

    clock.advance(0.125)

    assert heartbeat.accept_pong(
        event["data"]["ping_id"]
    )

    assert heartbeat.pending_ping_id is None

    assert heartbeat.successful_pongs == 1

    assert heartbeat.last_rtt_ms == pytest.approx(125)

    assert heartbeat.last_pong_at == clock.now


def test_hb09_invalid_pong(clock, heartbeat):

    clock.advance(30)

    event = heartbeat.create_ping()

    assert not heartbeat.accept_pong("invalid")

    assert not heartbeat.accept_pong(None)

    assert (
        heartbeat.pending_ping_id
        == event["data"]["ping_id"]
    )

    assert heartbeat.successful_pongs == 0


def test_hb10_duplicate_pong(clock, heartbeat):

    clock.advance(30)

    event = heartbeat.create_ping()

    ping_id = event["data"]["ping_id"]

    assert heartbeat.accept_pong(ping_id)

    assert not heartbeat.accept_pong(ping_id)

    assert heartbeat.successful_pongs == 1


def test_hb11_late_pong(clock, heartbeat):

    clock.advance(30)

    event = heartbeat.create_ping()

    clock.advance(10)

    assert not heartbeat.accept_pong(
        event["data"]["ping_id"]
    )

    assert heartbeat.has_timed_out()
