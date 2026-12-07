import asyncio
import json
import logging
import time

from fastapi import (
    APIRouter,
    HTTPException,
    WebSocket,
    WebSocketDisconnect
)

from Server.database.connection import (
    AsyncSessionLocal
)

from Server.security.auth import (
    authenticate_access_token,
    decode_access_token
)

from Server.realtime import (
    ConnectionLimitError,
    ManagerClosedError,
    EventType,
    create_event
)


logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/v1",
    tags=["WebSocket"]
)


AUTH_CHECK_INTERVAL = 30.0

MAX_CLIENT_MESSAGE_SIZE = 4096


def extract_access_token(
    websocket: WebSocket
) -> str | None:

    authorization = websocket.headers.get(
        "authorization", ""
    )

    parts = authorization.split()

    if len(parts) != 2:
        return None

    scheme, token = parts

    if scheme.lower() != "bearer":
        return None

    return token


async def validate_authentication(
    token: str
) -> tuple[str, str, float]:

    payload = decode_access_token(token)

    async with AsyncSessionLocal() as db:

        session = await authenticate_access_token(
            token,
            db
        )

        return (
            session.user_id,
            session.id,
            min(
                float(payload["exp"]),
                float(session.expires_at)
            )
        )


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket
):

    manager = (
        websocket.app.state.connection_manager
    )

    connection_id = None

    token = extract_access_token(websocket)

    if not token:

        await websocket.close(code=1008)

        return

    try:

        user_id, session_id, expires_at = (
            await validate_authentication(token)
        )

    except HTTPException:

        await websocket.close(code=1008)

        return

    try:

        connection_id = await manager.connect(
            user_id,
            websocket,
            session_id=session_id,
            expires_at=expires_at
        )

    except (
        ConnectionLimitError,
        ManagerClosedError
    ):

        await websocket.close(code=1013)

        return

    except Exception:

        logger.exception(
            "WebSocket connection failed"
        )

        return

    close_code = None

    try:

        connected = await manager.send_to_connection(
            connection_id,
            create_event(
                EventType.CONNECTION_ESTABLISHED,
                {
                    "connection_id": connection_id,
                    "user_id": user_id
                }
            )
        )

        if not connected:
            return

        next_auth_check = (
            time.monotonic() + AUTH_CHECK_INTERVAL
        )

        while True:

            remaining = expires_at - time.time()

            if remaining <= 0:

                close_code = 4401

                break

            auth_remaining = (
                next_auth_check - time.monotonic()
            )

            if auth_remaining <= 0:

                try:

                    await validate_authentication(
                        token
                    )

                except HTTPException:

                    close_code = 4401

                    break

                next_auth_check = (
                    time.monotonic()
                    + AUTH_CHECK_INTERVAL
                )

                continue

            timeout = min(
                remaining,
                auth_remaining
            )

            try:

                incoming = await asyncio.wait_for(
                    websocket.receive(),
                    timeout=timeout
                )

            except asyncio.TimeoutError:

                continue

            if (
                incoming["type"]
                == "websocket.disconnect"
            ):
                break

            if time.time() >= expires_at:

                close_code = 4401

                break

            if time.monotonic() >= next_auth_check:

                try:

                    await validate_authentication(
                        token
                    )

                except HTTPException:

                    close_code = 4401

                    break

                next_auth_check = (
                    time.monotonic()
                    + AUTH_CHECK_INTERVAL
                )

            raw = incoming.get("text")

            if raw is None:

                close_code = 1003

                break

            if (
                len(raw.encode("utf-8"))
                > MAX_CLIENT_MESSAGE_SIZE
            ):

                close_code = 1009

                break

            try:

                data = json.loads(raw)

                if not isinstance(data, dict):
                    raise ValueError()

            except (ValueError, RecursionError):

                response = create_event(
                    EventType.ERROR,
                    {
                        "code": "invalid_json",
                        "message": "Invalid JSON object"
                    }
                )

            else:

                if data.get("type") == "ping":

                    response = create_event(
                        EventType.PONG
                    )

                else:

                    response = create_event(
                        EventType.ERROR,
                        {
                            "code": "unsupported_event",
                            "message": "Unsupported event type"
                        }
                    )

            sent = await manager.send_to_connection(
                connection_id,
                response
            )

            if not sent:
                break

    except WebSocketDisconnect:

        pass

    except asyncio.CancelledError:

        close_code = 1001

        raise

    except Exception:

        close_code = 1011

        logger.exception(
            "WebSocket communication failed"
        )

    finally:

        await manager.disconnect(
            connection_id,
            close=close_code is not None,
            code=close_code or 1000
        )
