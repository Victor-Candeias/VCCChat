"""Validation tests for incremental synchronization models."""

from dataclasses import FrozenInstanceError, fields

import pytest

from Client.rest import RestProtocolError

from Client.sync_models import (
    SyncChange,
    SyncChangesPage,
    SYNC_EVENT_TYPES,
    parse_sync_change
)


CONVERSATION_ID = "550e8400-e29b-41d4-a716-446655440000"

MESSAGE_ID = "660e8400-e29b-41d4-a716-446655440001"

SUBJECT_ID = "770e8400-e29b-41d4-a716-446655440002"

TIMESTAMP = "2026-12-09T23:55:00Z"


EVENT_CASES = (
    ("conversation.created", None, None),
    ("conversation.member_added", None, SUBJECT_ID),
    ("conversation.member_removed", None, SUBJECT_ID),
    ("message.created", MESSAGE_ID, None),
    ("message.delivered", MESSAGE_ID, SUBJECT_ID),
    ("message.read", MESSAGE_ID, SUBJECT_ID),
    ("message.deleted", MESSAGE_ID, None)
)


def event_payload(
    event_type="message.created",
    message_id=MESSAGE_ID,
    subject_user_id=None
):

    return {
        "event_type": event_type,
        "conversation_id": CONVERSATION_ID,
        "message_id": message_id,
        "subject_user_id": subject_user_id,
        "created_at": TIMESTAMP
    }


@pytest.mark.parametrize(
    "event_type,message_id,subject_user_id",
    EVENT_CASES
)
def test_valid_sync_change(
    event_type,
    message_id,
    subject_user_id
):

    payload = event_payload(
        event_type,
        message_id,
        subject_user_id
    )

    result = parse_sync_change(payload)

    assert isinstance(result, SyncChange)

    assert result.event_type == event_type

    assert result.conversation_id == CONVERSATION_ID

    assert result.message_id == message_id

    assert result.subject_user_id == subject_user_id

    assert result.created_at == TIMESTAMP


def test_supported_event_types():

    assert SYNC_EVENT_TYPES == {
        case[0]
        for case in EVENT_CASES
    }


@pytest.mark.parametrize(
    "payload",
    [None, [], "invalid", 42, {}]
)
def test_invalid_sync_change_object(payload):

    with pytest.raises(RestProtocolError):

        parse_sync_change(payload)


@pytest.mark.parametrize(
    "field_name",
    [
        "event_type",
        "conversation_id",
        "message_id",
        "subject_user_id",
        "created_at"
    ]
)
def test_missing_sync_change_field(field_name):

    payload = event_payload()

    del payload[field_name]

    with pytest.raises(RestProtocolError):

        parse_sync_change(payload)


@pytest.mark.parametrize(
    "field_name,value",
    [
        ("event_type", None),
        ("event_type", ""),
        ("event_type", "message.updated"),
        ("event_type", "conversation.deleted"),
        ("event_type", []),
        ("event_type", {}),
        ("event_type", 42),
        ("conversation_id", None),
        ("conversation_id", "invalid-uuid"),
        ("conversation_id", 42),
        ("message_id", "invalid-uuid"),
        ("message_id", []),
        ("message_id", 42),
        ("subject_user_id", "invalid-uuid"),
        ("subject_user_id", {}),
        ("subject_user_id", 42),
        ("created_at", None),
        ("created_at", ""),
        ("created_at", "invalid-timestamp"),
        ("created_at", "2026-12-09"),
        ("created_at", "2026-13-09T23:55:00Z"),
        ("created_at", 42)
    ]
)
def test_invalid_sync_change_field(
    field_name,
    value
):

    payload = event_payload()

    payload[field_name] = value

    with pytest.raises(RestProtocolError):

        parse_sync_change(payload)


@pytest.mark.parametrize(
    "event_type",
    [
        "message.created",
        "message.delivered",
        "message.read",
        "message.deleted"
    ]
)
def test_message_event_requires_message_id(
    event_type
):

    payload = event_payload(
        event_type=event_type,
        message_id=None,
        subject_user_id=SUBJECT_ID
    )

    with pytest.raises(
        RestProtocolError,
        match="Message event requires a message ID"
    ):

        parse_sync_change(payload)


@pytest.mark.parametrize(
    "event_type",
    [
        "conversation.created",
        "conversation.member_added",
        "conversation.member_removed"
    ]
)
def test_conversation_event_rejects_message_id(
    event_type
):

    payload = event_payload(
        event_type=event_type,
        message_id=MESSAGE_ID,
        subject_user_id=SUBJECT_ID
    )

    with pytest.raises(
        RestProtocolError,
        match="Conversation event contains a message ID"
    ):

        parse_sync_change(payload)


@pytest.mark.parametrize(
    "event_type",
    [
        "conversation.member_added",
        "conversation.member_removed",
        "message.delivered",
        "message.read"
    ]
)
def test_event_requires_subject_user_id(
    event_type
):

    message_id = (
        MESSAGE_ID
        if event_type.startswith("message.")
        else None
    )

    payload = event_payload(
        event_type=event_type,
        message_id=message_id,
        subject_user_id=None
    )

    with pytest.raises(
        RestProtocolError,
        match="requires a subject user ID"
    ):

        parse_sync_change(payload)


@pytest.mark.parametrize(
    "event_type,message_id",
    [
        ("conversation.created", None),
        ("message.created", MESSAGE_ID),
        ("message.deleted", MESSAGE_ID)
    ]
)
def test_optional_subject_user_id(
    event_type,
    message_id
):

    result = parse_sync_change(
        event_payload(
            event_type=event_type,
            message_id=message_id,
            subject_user_id=SUBJECT_ID
        )
    )

    assert result.subject_user_id == SUBJECT_ID


def test_sync_change_uuid_normalization():

    payload = event_payload(
        subject_user_id=SUBJECT_ID.upper()
    )

    payload["conversation_id"] = (
        CONVERSATION_ID.upper()
    )

    payload["message_id"] = MESSAGE_ID.upper()

    result = parse_sync_change(payload)

    assert result.conversation_id == CONVERSATION_ID

    assert result.message_id == MESSAGE_ID

    assert result.subject_user_id == SUBJECT_ID


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-12-09T23:55:00",
        "2026-12-09T23:55:00Z",
        "2026-12-09T23:55:00+00:00",
        "2026-12-09T23:55:00+01:00",
        "2026-12-09T23:55:00.123456Z"
    ]
)
def test_sync_change_timestamp(timestamp):

    payload = event_payload()

    payload["created_at"] = timestamp

    result = parse_sync_change(payload)

    assert result.created_at == timestamp


def test_sync_change_unknown_fields_ignored():

    payload = event_payload()

    payload["sequence_id"] = 123

    payload["content"] = "Unexpected content"

    result = parse_sync_change(payload)

    assert not hasattr(result, "sequence_id")

    assert not hasattr(result, "content")


def test_sync_change_immutable():

    result = parse_sync_change(
        event_payload()
    )

    with pytest.raises(FrozenInstanceError):

        result.event_type = "message.deleted"


def test_sync_change_sensitive_repr():

    result = parse_sync_change(
        event_payload(
            subject_user_id=SUBJECT_ID
        )
    )

    representation = repr(result)

    assert CONVERSATION_ID not in representation

    assert MESSAGE_ID not in representation

    assert SUBJECT_ID not in representation

    model_fields = {
        field.name: field
        for field in fields(SyncChange)
    }

    for name in (
        "conversation_id",
        "message_id",
        "subject_user_id"
    ):

        assert not model_fields[name].repr


def test_sync_change_does_not_modify_payload():

    payload = event_payload()

    payload["conversation_id"] = (
        CONVERSATION_ID.upper()
    )

    original = payload.copy()

    parse_sync_change(payload)

    assert payload == original


VALID_NEXT_CURSOR = "Ab_-0123456789" * 5 + "A"


def changes_payload(
    items=None,
    *,
    next_cursor=VALID_NEXT_CURSOR,
    has_more=False
):

    return {
        "items": [] if items is None else items,
        "next_cursor": next_cursor,
        "has_more": has_more
    }


@pytest.mark.parametrize(
    "count,has_more",
    [
        (0, False),
        (1, False),
        (2, False),
        (2, True)
    ],
    ids=[
        "empty-final",
        "short-final",
        "full-final",
        "continuation"
    ]
)
def test_valid_changes_page(count, has_more):

    items = [
        event_payload()
        for _ in range(count)
    ]

    payload = changes_payload(
        items,
        has_more=has_more
    )

    page = SyncChangesPage.from_response(
        payload,
        limit=2
    )

    assert isinstance(page, SyncChangesPage)

    assert isinstance(page.items, tuple)

    assert page.items == tuple(
        parse_sync_change(item)
        for item in items
    )

    assert page.next_cursor == VALID_NEXT_CURSOR

    assert page.has_more is has_more


def test_changes_page_preserves_order_and_duplicates():

    removed = event_payload(
        event_type="conversation.member_removed",
        message_id=None,
        subject_user_id=SUBJECT_ID
    )

    added = event_payload(
        event_type="conversation.member_added",
        message_id=None,
        subject_user_id=SUBJECT_ID
    )

    removed["created_at"] = (
        "2026-12-09T23:59:00Z"
    )

    added["created_at"] = (
        "2026-12-09T23:58:00Z"
    )

    items = [
        removed,
        added,
        removed.copy()
    ]

    page = SyncChangesPage.from_response(
        changes_payload(items),
        limit=3
    )

    assert page.items == tuple(
        parse_sync_change(item)
        for item in items
    )

    assert page.items[0] == page.items[2]

    assert len(page.items) == 3


@pytest.mark.parametrize(
    "payload",
    [None, [], "invalid", 42, {}]
)
def test_invalid_changes_page_object(payload):

    with pytest.raises(RestProtocolError):

        SyncChangesPage.from_response(
            payload,
            limit=2
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "items",
        "next_cursor",
        "has_more"
    ]
)
def test_missing_changes_page_field(field_name):

    payload = changes_payload()

    del payload[field_name]

    with pytest.raises(RestProtocolError):

        SyncChangesPage.from_response(
            payload,
            limit=2
        )


@pytest.mark.parametrize(
    "cursor",
    [
        None,
        "",
        "A" * 70,
        "A" * 72,
        "!" * 71,
        "=" * 71,
        42,
        []
    ]
)
def test_invalid_changes_page_cursor(cursor):

    payload = changes_payload(
        next_cursor=cursor
    )

    with pytest.raises(RestProtocolError):

        SyncChangesPage.from_response(
            payload,
            limit=2
        )


@pytest.mark.parametrize(
    "items",
    [
        None,
        {},
        "invalid",
        42,
        [None]
    ]
)
def test_invalid_changes_page_items(items):

    payload = changes_payload()

    payload["items"] = items

    with pytest.raises(RestProtocolError):

        SyncChangesPage.from_response(
            payload,
            limit=2
        )


@pytest.mark.parametrize(
    "has_more",
    [None, 0, 1, "false", []]
)
def test_invalid_changes_page_flag(has_more):

    payload = changes_payload(
        has_more=has_more
    )

    with pytest.raises(RestProtocolError):

        SyncChangesPage.from_response(
            payload,
            limit=2
        )


@pytest.mark.parametrize(
    "limit",
    [0, 101, True, 1.5, "2"]
)
def test_invalid_changes_page_limit(limit):

    with pytest.raises(ValueError):

        SyncChangesPage.from_response(
            changes_payload(),
            limit=limit
        )


@pytest.mark.parametrize(
    "count,has_more",
    [
        (0, True),
        (1, True),
        (3, False),
        (3, True)
    ],
    ids=[
        "empty-continuation",
        "short-continuation",
        "oversized-final",
        "oversized-continuation"
    ]
)
def test_invalid_changes_page_size(
    count,
    has_more
):

    payload = changes_payload(
        [
            event_payload()
            for _ in range(count)
        ],
        has_more=has_more
    )

    with pytest.raises(RestProtocolError):

        SyncChangesPage.from_response(
            payload,
            limit=2
        )


def test_changes_page_rejects_malformed_event():

    valid = event_payload()

    invalid = event_payload(
        event_type="message.created",
        message_id=None
    )

    payload = changes_payload(
        [valid, invalid]
    )

    with pytest.raises(
        RestProtocolError,
        match="Message event requires a message ID"
    ):

        SyncChangesPage.from_response(
            payload,
            limit=2
        )


def test_changes_page_sensitive_repr():

    page = SyncChangesPage.from_response(
        changes_payload(
            [event_payload()]
        ),
        limit=2
    )

    representation = repr(page)

    assert VALID_NEXT_CURSOR not in representation

    assert CONVERSATION_ID not in representation

    assert MESSAGE_ID not in representation

    model_fields = {
        field.name: field
        for field in fields(SyncChangesPage)
    }

    assert not model_fields["items"].repr

    assert not model_fields["next_cursor"].repr


def test_changes_page_immutable():

    page = SyncChangesPage.from_response(
        changes_payload(),
        limit=2
    )

    with pytest.raises(FrozenInstanceError):

        page.has_more = True


def test_changes_page_unknown_fields_and_input_preservation():

    from copy import deepcopy

    payload = changes_payload(
        [event_payload()]
    )

    payload["sequence_id"] = 123

    payload["items"][0]["internal_data"] = "ignored"

    original = deepcopy(payload)

    page = SyncChangesPage.from_response(
        payload,
        limit=2
    )

    assert payload == original

    assert not hasattr(page, "sequence_id")

    assert not hasattr(
        page.items[0],
        "internal_data"
    )

    payload["items"][0]["event_type"] = (
        "message.deleted"
    )

    assert page.items[0].event_type == (
        "message.created"
    )


@pytest.mark.parametrize("limit", [1, 100])
def test_changes_page_limit_boundaries(limit):

    payload = changes_payload(
        [
            event_payload()
            for _ in range(limit)
        ],
        has_more=True
    )

    page = SyncChangesPage.from_response(
        payload,
        limit=limit
    )

    assert len(page.items) == limit

    assert page.has_more is True
