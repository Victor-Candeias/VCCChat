from contextlib import asynccontextmanager
from datetime import datetime, timezone

import asyncio
import platform
import socket

from fastapi import FastAPI, Depends

from Server.api.error_handlers import (
    register_exception_handlers
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import (
    AsyncSessionLocal,
    init_db,
    close_db,
    get_db
)

from Server.api.auth import router as auth_router
from Server.api.users import router as users_router
from Server.api.conversations import router as conversations_router
from Server.api.messages import router as messages_router
from Server.api.websocket import router as websocket_router
from Server.api.sync import router as sync_router
from Server.realtime import ConnectionManager
from Server.realtime.heartbeat import HeartbeatSettings

from Server.services.sync_retention_worker import (
    SyncRetentionSettings,
    run_retention_worker
)

APP_NAME = "VCCChat Server"
APP_VERSION = "0.0.4.1"


@asynccontextmanager
async def lifespan(app: FastAPI):

    app.state.heartbeat_settings = (
        HeartbeatSettings.from_env()
    )

    app.state.sync_retention_settings = (
        SyncRetentionSettings.from_env()
    )

    await init_db()

    app.state.connection_manager = ConnectionManager()

    retention_stop = asyncio.Event()

    retention_task = None

    try:

        if app.state.sync_retention_settings.enabled:

            retention_task = asyncio.create_task(
                run_retention_worker(
                    app.state.sync_retention_settings,
                    retention_stop,
                    AsyncSessionLocal
                ),
                name="sync-retention-worker"
            )

        yield

    finally:

        retention_stop.set()

        try:

            if retention_task is not None:

                await retention_task

        finally:

            try:

                await app.state.connection_manager.shutdown()

            finally:

                await close_db()


app = FastAPI(
    title=APP_NAME,
    description="VCCChat Messaging Server API",
    version=APP_VERSION,
    lifespan=lifespan
)


register_exception_handlers(app)


app.include_router(auth_router)
app.include_router(users_router)
app.include_router(conversations_router)
app.include_router(messages_router)
app.include_router(websocket_router)
app.include_router(sync_router)

@app.get("/")
async def root():

    return {
        "application": APP_NAME,
        "version": APP_VERSION,
        "status": "running"
    }


@app.get("/api/v1/health")
async def health():

    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@app.get("/api/v1/health/database")
async def database_health(
    db: AsyncSession = Depends(get_db)
):

    await db.execute(text("SELECT 1"))

    return {
        "status": "healthy",
        "database": "SQLite"
    }


@app.get("/api/v1/server/info")
async def server_info():

    return {
        "application": APP_NAME,
        "version": APP_VERSION,
        "hostname": socket.gethostname(),
        "platform": platform.system(),
        "architecture": platform.machine(),
        "python_version": platform.python_version()
    }
