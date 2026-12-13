import asyncio
import logging
import os

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from Server.services.sync_retention import (
    cleanup_sync_changes,
    DEFAULT_RETENTION_DAYS,
    DEFAULT_CLEANUP_INTERVAL_SECONDS,
    MAX_CLEANUP_BATCH_SIZE
)


logger = logging.getLogger(__name__)


def read_bool(name: str, default: bool) -> bool:

    value = os.getenv(
        name,
        str(default)
    ).strip().lower()

    if value in ("true", "1", "yes", "on"):

        return True

    if value in ("false", "0", "no", "off"):

        return False

    raise ValueError(
        f"Invalid boolean value for {name}"
    )


@dataclass(frozen=True, slots=True)
class SyncRetentionSettings:

    enabled: bool = True

    retention_days: int = DEFAULT_RETENTION_DAYS

    interval_seconds: int = (
        DEFAULT_CLEANUP_INTERVAL_SECONDS
    )

    batch_size: int = MAX_CLEANUP_BATCH_SIZE

    max_batches: int = 10

    def __post_init__(self):

        if not 1 <= self.retention_days <= 3650:

            raise ValueError(
                "Invalid retention days"
            )

        if self.interval_seconds < 1:

            raise ValueError(
                "Invalid cleanup interval"
            )

        if not 1 <= self.batch_size <= MAX_CLEANUP_BATCH_SIZE:

            raise ValueError(
                "Invalid cleanup batch size"
            )

        if not 1 <= self.max_batches <= 100:

            raise ValueError(
                "Invalid maximum cleanup batches"
            )

    @classmethod
    def from_env(cls):

        return cls(

            enabled=read_bool(
                "VCCCHAT_SYNC_RETENTION_ENABLED",
                True
            ),

            retention_days=int(
                os.getenv(
                    "VCCCHAT_SYNC_RETENTION_DAYS",
                    str(DEFAULT_RETENTION_DAYS)
                )
            ),

            interval_seconds=int(
                os.getenv(
                    "VCCCHAT_SYNC_CLEANUP_INTERVAL_SECONDS",
                    str(DEFAULT_CLEANUP_INTERVAL_SECONDS)
                )
            ),

            batch_size=int(
                os.getenv(
                    "VCCCHAT_SYNC_CLEANUP_BATCH_SIZE",
                    str(MAX_CLEANUP_BATCH_SIZE)
                )
            ),

            max_batches=int(
                os.getenv(
                    "VCCCHAT_SYNC_CLEANUP_MAX_BATCHES",
                    "10"
                )
            )
        )


async def run_cleanup_cycle(
    settings: SyncRetentionSettings,
    sessions,
    stop: asyncio.Event,
    now: datetime | None = None
) -> int:

    if not settings.enabled:

        return 0

    if now is None:

        now = datetime.now(timezone.utc)

    cutoff = now - timedelta(
        days=settings.retention_days
    )

    deleted_count = 0

    for _ in range(settings.max_batches):

        if stop.is_set():

            break

        async with sessions.begin() as db:

            result = await cleanup_sync_changes(
                db,
                cutoff,
                batch_size=settings.batch_size
            )

        deleted_count += result.deleted_count

        if result.deleted_count < settings.batch_size:

            break

        await asyncio.sleep(0)

    return deleted_count


async def run_retention_worker(
    settings: SyncRetentionSettings,
    stop: asyncio.Event,
    sessions
) -> None:

    if not settings.enabled:

        return

    logger.info(
        "Sync retention worker started"
    )

    try:

        while not stop.is_set():

            try:

                await asyncio.wait_for(
                    stop.wait(),
                    timeout=settings.interval_seconds
                )

                break

            except TimeoutError:

                pass

            if stop.is_set():

                break

            try:

                deleted_count = await run_cleanup_cycle(
                    settings,
                    sessions,
                    stop
                )

                if deleted_count:

                    logger.info(
                        "Sync retention removed %s events",
                        deleted_count
                    )

            except Exception:

                logger.exception(
                    "Sync retention cleanup failed"
                )

    finally:

        logger.info(
            "Sync retention worker stopped"
        )
