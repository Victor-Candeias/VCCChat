from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pydantic import ValidationError

from Server.schemas.sync import (
    SyncCheckpointResponse,
    SyncChangeResponse,
    SyncChangesResponse
)


VALID_CURSOR = "A" * 71


EVENT_TYPES = [
    "conversation.created",
    "conversation.member_added",
    "conversation.member_removed",
    "message.created",
    "message.delivered",
    "message.read",
    "message.deleted"
]


def make_change(**overrides):

    data = {
        "event_type": "message.created",
        "conversation_id": str(uuid4()),
        "message_id": str(uuid4()),
        "subject_user_id": str(uuid4()),
        "created_at": datetime.now(timezone.utc)
    }

    data.update(overrides)

    return data


@pytest.mark.parametrize(
    "event_type",
    EVENT_TYPES
)
def test_supported_event_types(event_type):

    change = SyncChangeResponse(
        **make_change(event_type=event_type)
    )

    assert change.event_type == event_type


def test_unknown_event_type_is_rejected():

    with pytest.raises(ValidationError):

        SyncChangeResponse(
            **make_change(
                event_type="unknown.event"
            )
        )


@pytest.mark.parametrize(
    "field",
    [
        "conversation_id",
        "message_id",
        "subject_user_id"
    ]
)
def test_invalid_uuid_is_rejected(field):

    with pytest.raises(ValidationError):

        SyncChangeResponse(
            **make_change(
                **{field: "invalid-uuid"}
            )
        )


def test_nullable_identifiers():

    change = SyncChangeResponse(
        **make_change(
            message_id=None,
            subject_user_id=None
        )
    )

    assert change.message_id is None

    assert change.subject_user_id is None


def test_naive_datetime_is_normalized_to_utc():

    value = datetime(2026, 12, 8, 12, 0, 0)

    change = SyncChangeResponse(
        **make_change(created_at=value)
    )

    assert change.created_at == value.replace(
        tzinfo=timezone.utc
    )

    assert change.created_at.tzinfo == timezone.utc


def test_timezone_aware_datetime_is_normalized():

    value = datetime(
        2026,
        12,
        8,
        14,
        0,
        0,
        tzinfo=timezone(timedelta(hours=2))
    )

    change = SyncChangeResponse(
        **make_change(created_at=value)
    )

    assert change.created_at.hour == 12

    assert change.created_at.tzinfo == timezone.utc


def test_utc_datetime_is_preserved():

    value = datetime.now(timezone.utc)

    change = SyncChangeResponse(
        **make_change(created_at=value)
    )

    assert change.created_at == value


def test_internal_fields_are_not_exposed():

    data = make_change()

    data.update({
        "sequence_id": 12345,
        "user_id": str(uuid4()),
        "content": "Private message"
    })

    change = SyncChangeResponse.model_validate(
        SimpleNamespace(**data)
    )

    result = change.model_dump(mode="json")

    assert set(result) == {
        "event_type",
        "conversation_id",
        "message_id",
        "subject_user_id",
        "created_at"
    }

    assert "sequence_id" not in result

    assert "user_id" not in result

    assert "content" not in result


def test_checkpoint_response():

    response = SyncCheckpointResponse(
        cursor=VALID_CURSOR
    )

    assert response.model_dump() == {
        "cursor": VALID_CURSOR
    }


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "A" * 70,
        "A" * 72,
        "!" * 71,
        "=" * 71
    ]
)
def test_invalid_checkpoint_cursor(cursor):

    with pytest.raises(ValidationError):

        SyncCheckpointResponse(
            cursor=cursor
        )


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "A" * 70,
        "A" * 72,
        "!" * 71,
        "=" * 71
    ]
)
def test_invalid_next_cursor(cursor):

    with pytest.raises(ValidationError):

        SyncChangesResponse(
            items=[],
            next_cursor=cursor,
            has_more=False
        )


def test_empty_changes_response():

    response = SyncChangesResponse(
        items=[],
        next_cursor=VALID_CURSOR,
        has_more=False
    )

    assert response.items == []

    assert response.next_cursor == VALID_CURSOR

    assert response.has_more is False


def test_changes_response_with_items():

    change = SyncChangeResponse(
        **make_change()
    )

    response = SyncChangesResponse(
        items=[change],
        next_cursor=VALID_CURSOR,
        has_more=True
    )

    assert len(response.items) == 1

    assert response.items[0] == change

    assert response.has_more is True


def test_next_cursor_is_required():

    with pytest.raises(ValidationError):

        SyncChangesResponse(
            items=[],
            has_more=False
        )


def test_next_cursor_cannot_be_null():

    with pytest.raises(ValidationError):

        SyncChangesResponse(
            items=[],
            next_cursor=None,
            has_more=False
        )
