from contextlib import asynccontextmanager
from datetime import datetime, timezone

import platform
import socket

from fastapi import FastAPI, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import (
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

APP_NAME = "VCCChat Server"
APP_VERSION = "0.0.4.1"


@asynccontextmanager
async def lifespan(app: FastAPI):

    app.state.heartbeat_settings = (
        HeartbeatSettings.from_env()
    )

    await init_db()

    app.state.connection_manager = ConnectionManager()

    try:
        yield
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
