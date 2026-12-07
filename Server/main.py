from fastapi import FastAPI
from datetime import datetime, timezone
import platform
import socket

APP_NAME = "VCCChat Server"
APP_VERSION = "0.0.1"

app = FastAPI(
    title=APP_NAME,
    description="VCCChat Messaging Server API",
    version=APP_VERSION
)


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