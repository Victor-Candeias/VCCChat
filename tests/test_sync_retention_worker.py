import asyncio

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from fastapi import FastAPI

from Server.services import sync_retention_worker

from Server.services.sync_retention_worker import (
    SyncRetentionSettings,
    run_cleanup_cycle,
    run_retention_worker
)

from tests.test_sync_retention import (
    run_case,
    snapshot,
    NOW,
    OLD,
    RECENT
)


ENV_NAMES = [
    "VCCCHAT_SYNC_RETENTION_ENABLED",
    "VCCCHAT_SYNC_RETENTION_DAYS",
    "VCCCHAT_SYNC_CLEANUP_INTERVAL_SECONDS",
    "VCCCHAT_SYNC_CLEANUP_BATCH_SIZE",
    "VCCCHAT_SYNC_CLEANUP_MAX_BATCHES"
]


@pytest.fixture(autouse=True)
def clean_retention_environment(monkeypatch):

    for name in ENV_NAMES:

        monkeypatch.delenv(
            name,
            raising=False
        )


def test_retention_settings_defaults():

    settings = SyncRetentionSettings.from_env()

    assert settings.enabled is True

    assert settings.retention_days == 30

    assert settings.interval_seconds == 3600

    assert settings.batch_size == 1000

    assert settings.max_batches == 10


def test_retention_settings_environment(monkeypatch):

    values = [
        "false",
        "60",
        "1800",
        "500",
        "5"
    ]

    for name, value in zip(
        ENV_NAMES,
        values
    ):

        monkeypatch.setenv(
            name,
            value
        )

    settings = SyncRetentionSettings.from_env()

    assert settings.enabled is False

    assert settings.retention_days == 60

    assert settings.interval_seconds == 1800

    assert settings.batch_size == 500

    assert settings.max_batches == 5


@pytest.mark.parametrize(
    "name,value",
    [
        (ENV_NAMES[0], "invalid"),
        (ENV_NAMES[1], "0"),
        (ENV_NAMES[1], "invalid"),
        (ENV_NAMES[2], "0"),
        (ENV_NAMES[3], "1001"),
        (ENV_NAMES[4], "0"),
        (ENV_NAMES[4], "101")
    ]
)
def test_retention_settings_invalid(
    monkeypatch,
    name,
    value
):

    monkeypatch.setenv(
        name,
        value
    )

    with pytest.raises(ValueError):

        SyncRetentionSettings.from_env()


def test_cleanup_cycle_max_batches(tmp_path):

    async def case(sessions):

        settings = SyncRetentionSettings(
            batch_size=2,
            max_batches=2
        )

        deleted = await run_cleanup_cycle(
            settings,
            sessions,
            asyncio.Event(),
            now=NOW
        )

        assert deleted == 4

        async with sessions() as db:

            assert await snapshot(db) == (
                6,
                4,
                [5, 6]
            )

    run_case(
        tmp_path,
        [OLD] * 5 + [RECENT],
        case
    )


def test_cleanup_cycle_stops_at_recent_events(tmp_path):

    async def case(sessions):

        settings = SyncRetentionSettings(
            batch_size=2,
            max_batches=10
        )

        deleted = await run_cleanup_cycle(
            settings,
            sessions,
            asyncio.Event(),
            now=NOW
        )

        assert deleted == 3

        async with sessions() as db:

            assert await snapshot(db) == (
                4,
                3,
                [4]
            )

    run_case(
        tmp_path,
        [OLD, OLD, OLD, RECENT],
        case
    )


def test_cleanup_cycle_disabled(tmp_path):

    async def case(sessions):

        settings = SyncRetentionSettings(
            enabled=False
        )

        deleted = await run_cleanup_cycle(
            settings,
            sessions,
            asyncio.Event(),
            now=NOW
        )

        assert deleted == 0

        async with sessions() as db:

            assert await snapshot(db) == (
                2,
                0,
                [1, 2]
            )

    run_case(
        tmp_path,
        [OLD, OLD],
        case
    )


def test_cleanup_cycle_stop_requested(tmp_path):

    async def case(sessions):

        stop = asyncio.Event()

        stop.set()

        deleted = await run_cleanup_cycle(
            SyncRetentionSettings(),
            sessions,
            stop,
            now=NOW
        )

        assert deleted == 0

        async with sessions() as db:

            assert await snapshot(db) == (
                2,
                0,
                [1, 2]
            )

    run_case(
        tmp_path,
        [OLD, OLD],
        case
    )


def test_worker_shutdown_during_wait(monkeypatch):

    async def run():

        cleanup = AsyncMock()

        monkeypatch.setattr(
            sync_retention_worker,
            "run_cleanup_cycle",
            cleanup
        )

        stop = asyncio.Event()

        task = asyncio.create_task(
            run_retention_worker(
                SyncRetentionSettings(
                    interval_seconds=3600
                ),
                stop,
                None
            )
        )

        await asyncio.sleep(0)

        stop.set()

        await asyncio.wait_for(
            task,
            timeout=5
        )

        cleanup.assert_not_awaited()

    asyncio.run(run())


def test_worker_recovers_after_failure(monkeypatch):

    async def run():

        stop = asyncio.Event()

        calls = 0

        async def cleanup(*args, **kwargs):

            nonlocal calls

            calls += 1

            if calls == 1:

                raise RuntimeError(
                    "Injected cleanup failure"
                )

            stop.set()

            return 0

        monkeypatch.setattr(
            sync_retention_worker,
            "run_cleanup_cycle",
            cleanup
        )

        await asyncio.wait_for(
            run_retention_worker(
                SyncRetentionSettings(
                    interval_seconds=1
                ),
                stop,
                None
            ),
            timeout=10
        )

        assert calls == 2

    asyncio.run(run())


@pytest.mark.parametrize(
    "enabled",
    [True, False]
)
def test_retention_fastapi_lifecycle(
    monkeypatch,
    enabled
):

    from Server import main

    async def run():

        order = []

        started = asyncio.Event()

        async def init_db():

            order.append("database.started")

        async def close_db():

            order.append("database.stopped")

        async def shutdown():

            order.append("websocket.stopped")

        async def worker(
            settings,
            stop,
            sessions
        ):

            assert settings.enabled

            order.append("worker.started")

            started.set()

            await stop.wait()

            order.append("worker.stopped")

        monkeypatch.setenv(
            ENV_NAMES[0],
            str(enabled).lower()
        )

        monkeypatch.setattr(
            main,
            "init_db",
            init_db
        )

        monkeypatch.setattr(
            main,
            "close_db",
            close_db
        )

        monkeypatch.setattr(
            main,
            "ConnectionManager",
            lambda: SimpleNamespace(
                shutdown=shutdown
            )
        )

        monkeypatch.setattr(
            main,
            "run_retention_worker",
            worker
        )

        app = FastAPI()

        async with main.lifespan(app):

            if enabled:

                await asyncio.wait_for(
                    started.wait(),
                    timeout=5
                )

        expected = ["database.started"]

        if enabled:

            expected.extend([
                "worker.started",
                "worker.stopped"
            ])

        expected.extend([
            "websocket.stopped",
            "database.stopped"
        ])

        assert order == expected

    asyncio.run(run())
