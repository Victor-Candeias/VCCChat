"""Identification of affected incremental conversations."""

from copy import deepcopy
from uuid import UUID

import pytest

from Client.sync import affected_conversation_ids

from Client.sync_models import (
    SyncChangesPage,
    SYNC_EVENT_TYPES
)


CURSOR = "A" * 71

TIMESTAMP = "2026-12-10T01:00:00Z"


def entity_id(number):

    return str(UUID(int=number))


def event(
    number,
    event_type="message.created"
):

    message_id = (
        entity_id(1000 + number)
        if event_type.startswith("message.")
        else None
    )

    subject_user_id = (
        entity_id(2000)
        if event_type in {
            "conversation.member_added",
            "conversation.member_removed",
            "message.delivered",
            "message.read"
        }
        else None
    )

    return {
        "event_type": event_type,
        "conversation_id": entity_id(number),
        "message_id": message_id,
        "subject_user_id": subject_user_id,
        "created_at": TIMESTAMP
    }


def page(items, *, has_more=False, limit=100):

    return SyncChangesPage.from_response(
        {
            "items": items,
            "next_cursor": CURSOR,
            "has_more": has_more
        },
        limit=limit
    )


def test_affected_empty_page():

    result = affected_conversation_ids(
        page([])
    )

    assert result == ()

    assert isinstance(result, tuple)


@pytest.mark.parametrize(
    "event_type",
    sorted(SYNC_EVENT_TYPES)
)
def test_affected_all_event_types(event_type):

    result = affected_conversation_ids(
        page([
            event(1, event_type)
        ])
    )

    assert result == (
        entity_id(1),
    )


def test_affected_unique_conversations_in_event_order():

    changes = page([
        event(9, "message.created"),
        event(2, "message.created"),
        event(9, "message.delivered"),
        event(1, "conversation.created"),
        event(2, "message.deleted"),
        event(9, "message.read")
    ])

    result = affected_conversation_ids(
        changes
    )

    assert result == (
        entity_id(9),
        entity_id(2),
        entity_id(1)
    )

    assert len(changes.items) == 6


def test_affected_removal_and_readmission():

    changes = page([
        event(1, "conversation.member_removed"),
        event(1, "conversation.member_added"),
        event(1, "message.created"),
        event(1, "conversation.member_removed")
    ])

    result = affected_conversation_ids(
        changes
    )

    assert result == (
        entity_id(1),
    )

    assert [
        item.event_type
        for item in changes.items
    ] == [
        "conversation.member_removed",
        "conversation.member_added",
        "message.created",
        "conversation.member_removed"
    ]


def test_affected_conversations_are_page_scoped():

    first = page(
        [
            event(1),
            event(2)
        ],
        has_more=True,
        limit=2
    )

    second = page([
        event(2, "message.read"),
        event(3)
    ])

    assert affected_conversation_ids(first) == (
        entity_id(1),
        entity_id(2)
    )

    assert affected_conversation_ids(second) == (
        entity_id(2),
        entity_id(3)
    )


def test_affected_preserves_original_data():

    items = [
        event(1),
        event(1, "message.delivered"),
        event(2)
    ]

    original = deepcopy(items)

    changes = page(items)

    original_events = changes.items

    first = affected_conversation_ids(changes)

    second = affected_conversation_ids(changes)

    assert first == second

    assert items == original

    assert changes.items is original_events

    assert changes.next_cursor == CURSOR

    assert changes.has_more is False


@pytest.mark.parametrize(
    "invalid_page",
    [None, {}, []]
)
def test_affected_requires_validated_page(invalid_page):

    with pytest.raises(
        TypeError,
        match="Validated incremental page required"
    ):

        affected_conversation_ids(
            invalid_page
        )
