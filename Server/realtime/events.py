from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4


class EventType(StrEnum):

    CONNECTION_ESTABLISHED = "connection.established"

    MESSAGE_CREATED = "message.created"
    MESSAGE_DELIVERED = "message.delivered"
    MESSAGE_READ = "message.read"
    MESSAGE_DELETED = "message.deleted"

    PING = "ping"
    PONG = "pong"

    ERROR = "error"


def create_event(
    event_type: EventType,
    data: dict[str, Any] | None = None
) -> dict[str, Any]:

    return {
        "type": event_type.value,
        "event_id": str(uuid4()),
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),
        "data": data if data is not None else {}
    }
