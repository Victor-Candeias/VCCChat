"""Client-side validation of synchronization responses."""

import re

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from Client.rest import RestProtocolError


CHECKPOINT_PATTERN = re.compile(
    r"[A-Za-z0-9_-]{71}"
)


def parse_checkpoint(payload: dict) -> str:
    """Validate an opaque V2 synchronization checkpoint."""

    if not isinstance(payload, dict):

        raise RestProtocolError(
            "Invalid synchronization checkpoint response"
        )

    cursor = payload.get("cursor")

    if (
        not isinstance(cursor, str)
        or CHECKPOINT_PATTERN.fullmatch(cursor) is None
    ):

        raise RestProtocolError(
            "Invalid synchronization checkpoint cursor"
        )

    return cursor


@dataclass(frozen=True, slots=True)
class SyncPage:
    """Validated envelope of a REST pagination response."""

    items: tuple[dict, ...] = field(repr=False)

    next_cursor: str | None = field(repr=False)

    has_more: bool

    @classmethod
    def from_response(
        cls,
        payload: dict,
        *,
        limit: int
    ) -> "SyncPage":

        if type(limit) is not int or not 1 <= limit <= 100:

            raise ValueError(
                "Invalid synchronization page size"
            )

        if not isinstance(payload, dict):

            raise RestProtocolError(
                "Invalid synchronization page response"
            )

        if not all(
            key in payload
            for key in (
                "items",
                "next_cursor",
                "has_more"
            )
        ):

            raise RestProtocolError(
                "Missing synchronization page fields"
            )

        items = payload["items"]

        next_cursor = payload["next_cursor"]

        has_more = payload["has_more"]

        if not isinstance(items, list):

            raise RestProtocolError(
                "Invalid synchronization page items"
            )

        if len(items) > limit:

            raise RestProtocolError(
                "Synchronization page exceeds requested limit"
            )

        if any(
            not isinstance(item, dict)
            for item in items
        ):

            raise RestProtocolError(
                "Invalid synchronization page item"
            )

        if type(has_more) is not bool:

            raise RestProtocolError(
                "Invalid synchronization pagination flag"
            )

        if has_more:

            if not items:

                raise RestProtocolError(
                    "Empty synchronization continuation page"
                )

            if (
                not isinstance(next_cursor, str)
                or not next_cursor.strip()
                or len(next_cursor) > 128
            ):

                raise RestProtocolError(
                    "Invalid synchronization pagination cursor"
                )

        elif next_cursor is not None:

            raise RestProtocolError(
                "Unexpected cursor on final synchronization page"
            )

        return cls(
            items=tuple(items),
            next_cursor=next_cursor,
            has_more=has_more
        )


def _parse_uuid(value, field_name: str) -> str:
    """Validate and normalize a canonical UUID."""

    if not isinstance(value, str):

        raise RestProtocolError(
            f"Invalid {field_name}"
        )

    try:

        normalized = str(UUID(value))

    except ValueError:

        raise RestProtocolError(
            f"Invalid {field_name}"
        ) from None

    if value.lower() != normalized:

        raise RestProtocolError(
            f"Invalid {field_name}"
        )

    return normalized


def _parse_timestamp(value, field_name: str) -> str:
    """Validate an ISO datetime without changing its value."""

    if (
        not isinstance(value, str)
        or len(value) < 19
        or value[10] != "T"
    ):

        raise RestProtocolError(
            f"Invalid {field_name}"
        )

    try:

        datetime.fromisoformat(value)

    except ValueError:

        raise RestProtocolError(
            f"Invalid {field_name}"
        ) from None

    return value


def parse_conversation(payload: dict) -> dict:
    """Validate a conversation returned by the REST API."""

    if not isinstance(payload, dict):

        raise RestProtocolError(
            "Invalid conversation response"
        )

    required_fields = (
        "id",
        "type",
        "name",
        "created_by",
        "created_at"
    )

    if not all(
        key in payload
        for key in required_fields
    ):

        raise RestProtocolError(
            "Missing conversation response fields"
        )

    conversation_id = _parse_uuid(
        payload["id"],
        "conversation ID"
    )

    conversation_type = payload["type"]

    if (
        not isinstance(conversation_type, str)
        or conversation_type not in ("private", "group")
    ):

        raise RestProtocolError(
            "Unsupported conversation type"
        )

    name = payload["name"]

    if name is not None and not isinstance(name, str):

        raise RestProtocolError(
            "Invalid conversation name"
        )

    created_by = _parse_uuid(
        payload["created_by"],
        "conversation creator ID"
    )

    created_at = _parse_timestamp(
        payload["created_at"],
        "conversation creation timestamp"
    )

    return {
        "id": conversation_id,
        "type": conversation_type,
        "name": name,
        "created_by": created_by,
        "created_at": created_at
    }


def _require_fields(
    payload,
    fields: tuple[str, ...],
    entity: str
):
    """Validate an object and its required fields."""

    if not isinstance(payload, dict):

        raise RestProtocolError(
            f"Invalid {entity} response"
        )

    if not all(key in payload for key in fields):

        raise RestProtocolError(
            f"Missing {entity} response fields"
        )


def _parse_optional_timestamp(
    value,
    field_name: str
) -> str | None:

    if value is None:

        return None

    return _parse_timestamp(value, field_name)


def parse_message(payload: dict) -> dict:
    """Validate a message returned by the REST API."""

    _require_fields(
        payload,
        (
            "id",
            "conversation_id",
            "sender_id",
            "client_message_id",
            "content",
            "message_type",
            "created_at",
            "deleted_at"
        ),
        "message"
    )

    message_id = _parse_uuid(
        payload["id"],
        "message ID"
    )

    conversation_id = _parse_uuid(
        payload["conversation_id"],
        "message conversation ID"
    )

    sender_id = _parse_uuid(
        payload["sender_id"],
        "message sender ID"
    )

    client_message_id = _parse_uuid(
        payload["client_message_id"],
        "client message ID"
    )

    message_type = payload["message_type"]

    if message_type != "text":

        raise RestProtocolError(
            "Unsupported message type"
        )

    created_at = _parse_timestamp(
        payload["created_at"],
        "message creation timestamp"
    )

    deleted_at = _parse_optional_timestamp(
        payload["deleted_at"],
        "message deletion timestamp"
    )

    content = payload["content"]

    if deleted_at is not None:

        if content is not None:

            raise RestProtocolError(
                "Deleted message contains unexpected content"
            )

    elif (
        not isinstance(content, str)
        or not content.strip()
        or len(content) > 10000
    ):

        raise RestProtocolError(
            "Invalid message content"
        )

    return {
        "id": message_id,
        "conversation_id": conversation_id,
        "sender_id": sender_id,
        "client_message_id": client_message_id,
        "content": content,
        "message_type": message_type,
        "created_at": created_at,
        "deleted_at": deleted_at
    }


def parse_message_status(payload: dict) -> dict:
    """Validate a message delivery or read status."""

    _require_fields(
        payload,
        (
            "id",
            "message_id",
            "user_id",
            "delivered_at",
            "read_at",
            "status"
        ),
        "message status"
    )

    status_id = _parse_uuid(
        payload["id"],
        "message status ID"
    )

    message_id = _parse_uuid(
        payload["message_id"],
        "status message ID"
    )

    user_id = _parse_uuid(
        payload["user_id"],
        "status user ID"
    )

    delivered_at = _parse_optional_timestamp(
        payload["delivered_at"],
        "delivery timestamp"
    )

    read_at = _parse_optional_timestamp(
        payload["read_at"],
        "read timestamp"
    )

    expected_status = (
        "read"
        if read_at is not None
        else "delivered"
        if delivered_at is not None
        else "sent"
    )

    if payload["status"] != expected_status:

        raise RestProtocolError(
            "Inconsistent message status"
        )

    return {
        "id": status_id,
        "message_id": message_id,
        "user_id": user_id,
        "delivered_at": delivered_at,
        "read_at": read_at,
        "status": expected_status
    }


def parse_message_item(
    payload: dict,
    *,
    conversation_id: str
) -> dict:
    """Validate a message and its associated statuses."""

    conversation_id = _parse_uuid(
        conversation_id,
        "expected conversation ID"
    )

    _require_fields(
        payload,
        ("message", "statuses"),
        "synchronization message item"
    )

    message = parse_message(
        payload["message"]
    )

    if message["conversation_id"] != conversation_id:

        raise RestProtocolError(
            "Message conversation mismatch"
        )

    raw_statuses = payload["statuses"]

    if not isinstance(raw_statuses, list):

        raise RestProtocolError(
            "Invalid message status list"
        )

    statuses = []

    status_ids = set()

    user_ids = set()

    for raw_status in raw_statuses:

        status = parse_message_status(
            raw_status
        )

        if status["message_id"] != message["id"]:

            raise RestProtocolError(
                "Status message ID mismatch"
            )

        if status["id"] in status_ids:

            raise RestProtocolError(
                "Duplicate message status ID"
            )

        if status["user_id"] in user_ids:

            raise RestProtocolError(
                "Duplicate message status user"
            )

        status_ids.add(status["id"])

        user_ids.add(status["user_id"])

        statuses.append(status)

    return {
        "message": message,
        "statuses": statuses
    }


SYNC_EVENT_TYPES = frozenset({
    "conversation.created",
    "conversation.member_added",
    "conversation.member_removed",
    "message.created",
    "message.delivered",
    "message.read",
    "message.deleted"
})


SYNC_MESSAGE_EVENTS = frozenset({
    "message.created",
    "message.delivered",
    "message.read",
    "message.deleted"
})


SYNC_SUBJECT_REQUIRED_EVENTS = frozenset({
    "conversation.member_added",
    "conversation.member_removed",
    "message.delivered",
    "message.read"
})


@dataclass(frozen=True, slots=True)
class SyncChange:
    """Validated incremental synchronization event."""

    event_type: str

    conversation_id: str = field(repr=False)

    message_id: str | None = field(repr=False)

    subject_user_id: str | None = field(repr=False)

    created_at: str


def parse_sync_change(payload: dict) -> SyncChange:
    """Validate an incremental synchronization event."""

    _require_fields(
        payload,
        (
            "event_type",
            "conversation_id",
            "message_id",
            "subject_user_id",
            "created_at"
        ),
        "incremental synchronization event"
    )

    event_type = payload["event_type"]

    if (
        not isinstance(event_type, str)
        or event_type not in SYNC_EVENT_TYPES
    ):

        raise RestProtocolError(
            "Unsupported synchronization event type"
        )

    conversation_id = _parse_uuid(
        payload["conversation_id"],
        "event conversation ID"
    )

    message_id = payload["message_id"]

    if message_id is not None:

        message_id = _parse_uuid(
            message_id,
            "event message ID"
        )

    subject_user_id = payload["subject_user_id"]

    if subject_user_id is not None:

        subject_user_id = _parse_uuid(
            subject_user_id,
            "event subject user ID"
        )

    if event_type in SYNC_MESSAGE_EVENTS:

        if message_id is None:

            raise RestProtocolError(
                "Message event requires a message ID"
            )

    elif message_id is not None:

        raise RestProtocolError(
            "Conversation event contains a message ID"
        )

    if (
        event_type in SYNC_SUBJECT_REQUIRED_EVENTS
        and subject_user_id is None
    ):

        raise RestProtocolError(
            "Synchronization event requires a subject user ID"
        )

    created_at = _parse_timestamp(
        payload["created_at"],
        "event creation timestamp"
    )

    return SyncChange(
        event_type=event_type,
        conversation_id=conversation_id,
        message_id=message_id,
        subject_user_id=subject_user_id,
        created_at=created_at
    )


@dataclass(frozen=True, slots=True)
class SyncChangesPage:
    """Validated page of persistent incremental changes."""

    items: tuple[SyncChange, ...] = field(repr=False)

    next_cursor: str = field(repr=False)

    has_more: bool

    @classmethod
    def from_response(
        cls,
        payload: dict,
        *,
        limit: int
    ) -> "SyncChangesPage":

        if type(limit) is not int or not 1 <= limit <= 100:

            raise ValueError(
                "Invalid synchronization page size"
            )

        _require_fields(
            payload,
            (
                "items",
                "next_cursor",
                "has_more"
            ),
            "incremental synchronization page"
        )

        items = payload["items"]

        has_more = payload["has_more"]

        if not isinstance(items, list):

            raise RestProtocolError(
                "Invalid incremental synchronization items"
            )

        if len(items) > limit:

            raise RestProtocolError(
                "Incremental page exceeds requested limit"
            )

        if type(has_more) is not bool:

            raise RestProtocolError(
                "Invalid incremental pagination flag"
            )

        next_cursor = parse_checkpoint({
            "cursor": payload["next_cursor"]
        })

        if has_more and len(items) != limit:

            raise RestProtocolError(
                "Incomplete incremental continuation page"
            )

        changes = tuple(
            parse_sync_change(item)
            for item in items
        )

        return cls(
            items=changes,
            next_cursor=next_cursor,
            has_more=has_more
        )
