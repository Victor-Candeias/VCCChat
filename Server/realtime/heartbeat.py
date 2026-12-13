import math
import os
import time

from dataclasses import dataclass, field
from typing import Callable
from uuid import uuid4

from Server.realtime.events import (
    EventType,
    create_event
)


HEARTBEAT_TIMEOUT_CODE = 4408


@dataclass(frozen=True, slots=True)
class HeartbeatSettings:

    interval: float = 30.0
    timeout: float = 10.0

    def __post_init__(self):

        for value in (self.interval, self.timeout):

            if not math.isfinite(value) or value <= 0:

                raise ValueError(
                    "Heartbeat values must be finite and positive"
                )

    @classmethod
    def from_env(cls):

        return cls(
            interval=float(
                os.getenv(
                    "VCCCHAT_HEARTBEAT_INTERVAL",
                    "30"
                )
            ),
            timeout=float(
                os.getenv(
                    "VCCCHAT_HEARTBEAT_TIMEOUT",
                    "10"
                )
            )
        )


@dataclass(slots=True)
class HeartbeatState:

    settings: HeartbeatSettings

    clock: Callable[[], float] = time.monotonic

    pending_ping_id: str | None = None

    last_ping_at: float | None = None

    last_pong_at: float | None = None

    last_rtt_ms: float | None = None

    successful_pongs: int = 0

    next_ping_at: float = field(init=False)

    def __post_init__(self):

        self.next_ping_at = (
            self.clock() + self.settings.interval
        )

    def is_ping_due(self) -> bool:

        return (
            self.pending_ping_id is None
            and self.clock() >= self.next_ping_at
        )

    def has_timed_out(self) -> bool:

        if (
            self.pending_ping_id is None
            or self.last_ping_at is None
        ):
            return False

        return (
            self.clock()
            >= self.last_ping_at + self.settings.timeout
        )

    def seconds_until_action(self) -> float:

        if self.pending_ping_id is not None:

            deadline = (
                self.last_ping_at
                + self.settings.timeout
            )

        else:

            deadline = self.next_ping_at

        return max(
            0.0,
            deadline - self.clock()
        )

    def create_ping(self) -> dict:

        if not self.is_ping_due():

            raise RuntimeError(
                "Heartbeat ping is not due"
            )

        now = self.clock()

        self.pending_ping_id = str(uuid4())

        self.last_ping_at = now

        self.next_ping_at = (
            now + self.settings.interval
        )

        return create_event(
            EventType.PING,
            {
                "ping_id": self.pending_ping_id
            }
        )

    def mark_ping_sent(self) -> None:

        if self.pending_ping_id is None:

            raise RuntimeError(
                "No heartbeat ping pending"
            )

        self.last_ping_at = self.clock()

    def accept_pong(self, ping_id: str) -> bool:

        if not isinstance(ping_id, str):
            return False

        if (
            self.pending_ping_id is None
            or self.last_ping_at is None
            or ping_id != self.pending_ping_id
            or self.has_timed_out()
        ):
            return False

        now = self.clock()

        self.last_rtt_ms = (
            now - self.last_ping_at
        ) * 1000

        self.last_pong_at = now

        self.successful_pongs += 1

        self.pending_ping_id = None

        return True
