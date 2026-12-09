import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from sqlalchemy.exc import SQLAlchemyError


logger = logging.getLogger(__name__)


async def database_exception_handler(
    request: Request,
    exc: SQLAlchemyError
) -> JSONResponse:

    # This handler is intended for HTTP requests.
    # Preserve the existing WebSocket error handling.

    if request.scope["type"] != "http":

        raise exc

    # Do not log SQL parameters, credentials,
    # message content or synchronization cursors.

    logger.error(
        "Database request failed: exception=%s",
        type(exc).__name__
    )

    return JSONResponse(
        status_code=500,
        content={
            "detail": "Internal database error"
        },
        headers={
            "Cache-Control": "no-store"
        }
    )


def register_exception_handlers(
    app: FastAPI
) -> None:

    app.add_exception_handler(
        SQLAlchemyError,
        database_exception_handler
    )
