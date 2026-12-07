import json

from datetime import datetime, timedelta
from uuid import UUID

from Server.realtime import (
    EventType,
    create_event
)


def test_ev01_event_structure():

    event = create_event(
        EventType.MESSAGE_CREATED,
        {"message_id": "test-message"}
    )

    assert set(event.keys()) == {
        "type",
        "event_id",
        "timestamp",
        "data"
    }

    assert event["type"] == "message.created"

    assert event["data"]["message_id"] == "test-message"


def test_ev02_unique_event_ids():

    first = create_event(EventType.PING)
    second = create_event(EventType.PING)

    assert first["event_id"] != second["event_id"]

    UUID(first["event_id"])
    UUID(second["event_id"])


def test_ev03_utc_timestamp():

    event = create_event(EventType.PING)

    timestamp = datetime.fromisoformat(
        event["timestamp"]
    )

    assert timestamp.tzinfo is not None

    assert timestamp.utcoffset() == timedelta(0)


def test_ev04_json_serialization():

    event = create_event(
        EventType.MESSAGE_CREATED,
        {
            "message_id": "message1",
            "content": "Ola VCCChat!"
        }
    )

    serialized = json.dumps(event)

    restored = json.loads(serialized)

    assert restored == event


def test_ev05_default_data():

    first = create_event(EventType.PING)

    second = create_event(EventType.PONG)

    assert first["data"] == {}
    assert second["data"] == {}

    first["data"]["test"] = True

    assert second["data"] == {}


def test_ev06_all_event_types():

    expected = {
        "connection.established",
        "message.created",
        "message.delivered",
        "message.read",
        "message.deleted",
        "ping",
        "pong",
        "error"
    }

    assert {
        event.value
        for event in EventType
    } == expected
