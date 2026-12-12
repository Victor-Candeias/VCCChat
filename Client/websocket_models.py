"""Client-side validation of VCCChat WebSocket events."""

import json
import math

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

from Client.rest import RestProtocolError
from Client.sync_models import (
    parse_message,
    parse_message_status
)


MAX_INCOMING_MESSAGE_SIZE = 1024 * 1024

MAX_OUTGOING_MESSAGE_SIZE = 4096


class WebSocketProtocolError(RuntimeError):
    """Invalid or unsupported WebSocket protocol data."""


class WebSocketEventType(StrEnum):

    CONNECTION_ESTABLISHED = "connection.established"

    MESSAGE_CREATED = "message.created"
    MESSAGE_DELIVERED = "message.delivered"
    MESSAGE_READ = "message.read"
    MESSAGE_DELETED = "message.deleted"

    PING = "ping"
    PONG = "pong"

    ERROR = "error"


KNOWN_EVENT_TYPES = frozenset(
    event.value
    for event in WebSocketEventType
)


MESSAGE_NOTIFICATION_TYPES = frozenset({
    WebSocketEventType.MESSAGE_CREATED,
    WebSocketEventType.MESSAGE_DELIVERED,
    WebSocketEventType.MESSAGE_READ,
    WebSocketEventType.MESSAGE_DELETED
})


@dataclass(frozen=True, slots=True)
class WebSocketEvent:
    """Validated server event.

    Events are notifications, not persistent sync changes.
    """

    type: str

    event_id: str

    timestamp: str

    data: dict[str, Any] = field(repr=False)

    @property
    def is_known(self) -> bool:

        return self.type in KNOWN_EVENT_TYPES

    @property
    def requires_sync(self) -> bool:
        """Signal synchronization without changing local data."""

        return (
            self.type in MESSAGE_NOTIFICATION_TYPES
            or not self.is_known
        )


def _require_string(
    value,
    field_name: str
) -> str:

    if (
        not isinstance(value, str)
        or not value.strip()
    ):
        raise WebSocketProtocolError(
            f"Invalid {field_name}"
        )

    return value


def _parse_uuid(
    value,
    field_name: str,
    *,
    require_v4: bool = False
) -> str:

    value = _require_string(
        value,
        field_name
    )

    try:
        parsed = UUID(value)

    except ValueError:
        raise WebSocketProtocolError(
            f"Invalid {field_name}"
        ) from None

    normalized = str(parsed)

    if value.lower() != normalized:
        raise WebSocketProtocolError(
            f"Invalid {field_name}"
        )

    if require_v4 and parsed.version != 4:
        raise WebSocketProtocolError(
            f"Invalid {field_name} version"
        )

    return normalized


def _parse_utc_timestamp(value) -> str:

    if (
        not isinstance(value, str)
        or len(value) < 19
        or value[10] != "T"
    ):
        raise WebSocketProtocolError(
            "Invalid event timestamp"
        )

    try:
        parsed = datetime.fromisoformat(value)

    except ValueError:
        raise WebSocketProtocolError(
            "Invalid event timestamp"
        ) from None

    if parsed.utcoffset() != timedelta(0):
        raise WebSocketProtocolError(
            "Event timestamp must be UTC"
        )

    return value


def _reject_json_constant(value):

    raise ValueError(
        "Non-finite JSON constant"
    )


def _parse_json_float(value):

    result = float(value)

    if not math.isfinite(result):
        raise ValueError(
            "Non-finite JSON number"
        )

    return result


def _reject_duplicate_keys(pairs):

    result = {}

    for key, value in pairs:

        if key in result:
            raise ValueError(
                "Duplicate JSON object key"
            )

        result[key] = value

    return result


def _decode_json(raw: str) -> dict:

    if not isinstance(raw, str):
        raise WebSocketProtocolError(
            "WebSocket message must be text"
        )

    try:
        size = len(raw.encode("utf-8"))

    except UnicodeError:
        raise WebSocketProtocolError(
            "Invalid WebSocket text encoding"
        ) from None

    if size > MAX_INCOMING_MESSAGE_SIZE:
        raise WebSocketProtocolError(
            "WebSocket message exceeds receive limit"
        )

    try:
        payload = json.loads(
            raw,
            parse_constant=_reject_json_constant,
            parse_float=_parse_json_float,
            object_pairs_hook=_reject_duplicate_keys
        )

    except (ValueError, RecursionError):
        raise WebSocketProtocolError(
            "Invalid WebSocket JSON"
        ) from None

    if not isinstance(payload, dict):
        raise WebSocketProtocolError(
            "WebSocket JSON must be an object"
        )

    return payload


def _parse_connection_data(data: dict) -> dict:

    return {
        "connection_id": _parse_uuid(
            data.get("connection_id"),
            "connection ID",
            require_v4=True
        ),
        "user_id": _parse_uuid(
            data.get("user_id"),
            "connection user ID"
        )
    }


def _parse_message_data(
    event_type: str,
    data: dict
) -> dict:

    try:
        message = parse_message(data)

    except RestProtocolError:
        raise WebSocketProtocolError(
            "Invalid WebSocket message payload"
        ) from None

    if (
        event_type
        == WebSocketEventType.MESSAGE_CREATED
        and message["deleted_at"] is not None
    ):
        raise WebSocketProtocolError(
            "Created event contains a deleted message"
        )

    if (
        event_type
        == WebSocketEventType.MESSAGE_DELETED
        and message["deleted_at"] is None
    ):
        raise WebSocketProtocolError(
            "Deletion event requires a deleted message"
        )

    return message


def _parse_status_data(
    event_type: str,
    data: dict
) -> dict:

    try:
        status = parse_message_status(data)

    except RestProtocolError:
        raise WebSocketProtocolError(
            "Invalid WebSocket status payload"
        ) from None

    if (
        event_type
        == WebSocketEventType.MESSAGE_DELIVERED
        and status["status"] not in (
            "delivered",
            "read"
        )
    ):
        raise WebSocketProtocolError(
            "Invalid delivery event status"
        )

    if (
        event_type
        == WebSocketEventType.MESSAGE_READ
        and status["status"] != "read"
    ):
        raise WebSocketProtocolError(
            "Invalid read event status"
        )

    return status


def _parse_ping_data(data: dict) -> dict:

    ping_id = data.get("ping_id")

    _parse_uuid(
        ping_id,
        "heartbeat ping ID",
        require_v4=True
    )

    # Preserve the exact received ID for the pong.
    return {
        "ping_id": ping_id
    }


def _parse_pong_data(data: dict) -> dict:

    if "ping_id" not in data:
        return {}

    ping_id = data["ping_id"]

    if not isinstance(ping_id, str):
        raise WebSocketProtocolError(
            "Invalid pong ID"
        )

    return {
        "ping_id": ping_id
    }


def _parse_error_data(data: dict) -> dict:

    return {
        "code": _require_string(
            data.get("code"),
            "error code"
        ),
        "message": _require_string(
            data.get("message"),
            "error message"
        )
    }


def _parse_event_data(
    event_type: str,
    data: dict
) -> dict:

    if (
        event_type
        == WebSocketEventType.CONNECTION_ESTABLISHED
    ):
        return _parse_connection_data(data)

    if event_type in (
        WebSocketEventType.MESSAGE_CREATED,
        WebSocketEventType.MESSAGE_DELETED
    ):
        return _parse_message_data(
            event_type,
            data
        )

    if event_type in (
        WebSocketEventType.MESSAGE_DELIVERED,
        WebSocketEventType.MESSAGE_READ
    ):
        return _parse_status_data(
            event_type,
            data
        )

    if event_type == WebSocketEventType.PING:
        return _parse_ping_data(data)

    if event_type == WebSocketEventType.PONG:
        return _parse_pong_data(data)

    if event_type == WebSocketEventType.ERROR:
        return _parse_error_data(data)

    # Unknown events are forward-compatible notifications.
    # Their contents must not be applied directly to storage.
    return data


def parse_server_event(raw: str) -> WebSocketEvent:
    """Decode and validate a server WebSocket event."""

    payload = _decode_json(raw)

    required_fields = (
        "type",
        "event_id",
        "timestamp",
        "data"
    )

    if not all(
        key in payload
        for key in required_fields
    ):
        raise WebSocketProtocolError(
            "Missing WebSocket event fields"
        )

    event_type = _require_string(
        payload["type"],
        "event type"
    )

    if event_type != event_type.strip():
        raise WebSocketProtocolError(
            "Invalid event type"
        )

    event_id = _parse_uuid(
        payload["event_id"],
        "event ID",
        require_v4=True
    )

    timestamp = _parse_utc_timestamp(
        payload["timestamp"]
    )

    data = payload["data"]

    if not isinstance(data, dict):
        raise WebSocketProtocolError(
            "Invalid WebSocket event data"
        )

    validated_data = _parse_event_data(
        event_type,
        data
    )

    return WebSocketEvent(
        type=event_type,
        event_id=event_id,
        timestamp=timestamp,
        data=validated_data
    )


def _encode_heartbeat(
    event_type: WebSocketEventType,
    ping_id: str
) -> str:

    ping_id = _require_string(
        ping_id,
        "heartbeat ID"
    )

    payload = {
        "type": event_type.value,
        "data": {
            "ping_id": ping_id
        }
    }

    try:
        raw = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":")
        )

        size = len(raw.encode("utf-8"))

    except (ValueError, UnicodeError):
        raise WebSocketProtocolError(
            "Invalid heartbeat encoding"
        ) from None

    if size > MAX_OUTGOING_MESSAGE_SIZE:
        raise WebSocketProtocolError(
            "WebSocket message exceeds send limit"
        )

    return raw


def encode_ping(ping_id: str) -> str:
    """Encode a client application heartbeat request."""

    return _encode_heartbeat(
        WebSocketEventType.PING,
        ping_id
    )


def encode_pong(ping_id: str) -> str:
    """Encode a heartbeat response preserving the ID."""

    return _encode_heartbeat(
        WebSocketEventType.PONG,
        ping_id
    )
