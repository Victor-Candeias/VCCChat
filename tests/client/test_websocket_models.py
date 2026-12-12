"""Unit tests for client WebSocket event models."""

import json

from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from Client.websocket_models import (
    KNOWN_EVENT_TYPES,
    MAX_INCOMING_MESSAGE_SIZE,
    MAX_OUTGOING_MESSAGE_SIZE,
    WebSocketEvent,
    WebSocketEventType,
    WebSocketProtocolError,
    encode_ping,
    encode_pong,
    parse_server_event
)


TIMESTAMP = "2026-12-10T02:00:00+00:00"


def new_id():

    return str(uuid4())


def event_payload(
    event_type="connection.established",
    data=None
):

    if data is None:

        data = {
            "connection_id": new_id(),
            "user_id": new_id()
        }

    return {
        "type": event_type,
        "event_id": new_id(),
        "timestamp": TIMESTAMP,
        "data": data
    }


def parse_payload(payload):

    return parse_server_event(
        json.dumps(payload)
    )


def message_payload(*, deleted=False):

    return {
        "id": new_id(),
        "conversation_id": new_id(),
        "sender_id": new_id(),
        "client_message_id": new_id(),
        "content": (
            None
            if deleted
            else "Example message"
        ),
        "message_type": "text",
        "created_at": TIMESTAMP,
        "deleted_at": (
            TIMESTAMP
            if deleted
            else None
        )
    }


def status_payload(status="delivered"):

    return {
        "id": new_id(),
        "message_id": new_id(),
        "user_id": new_id(),
        "delivered_at": (
            TIMESTAMP
            if status in ("delivered", "read")
            else None
        ),
        "read_at": (
            TIMESTAMP
            if status == "read"
            else None
        ),
        "status": status
    }


def test_known_event_types():

    assert KNOWN_EVENT_TYPES == {
        "connection.established",
        "message.created",
        "message.delivered",
        "message.read",
        "message.deleted",
        "ping",
        "pong",
        "error"
    }

    assert len(WebSocketEventType) == 8


def test_connection_event():

    payload = event_payload()

    result = parse_payload(payload)

    assert isinstance(
        result,
        WebSocketEvent
    )

    assert result.type == (
        "connection.established"
    )

    assert result.event_id == payload["event_id"]

    assert result.timestamp == TIMESTAMP

    assert result.data == payload["data"]

    assert result.is_known

    assert not result.requires_sync


@pytest.mark.parametrize(
    "field",
    [
        "type",
        "event_id",
        "timestamp",
        "data"
    ]
)
def test_missing_envelope_field(field):

    payload = event_payload()

    del payload[field]

    with pytest.raises(WebSocketProtocolError):
        parse_payload(payload)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{",
        "[]",
        "null",
        "true",
        "123",
        '"text"',
        b"{}",
        bytearray(b"{}"),
        None,
        123
    ]
)
def test_invalid_raw_messages(raw):

    with pytest.raises(WebSocketProtocolError):
        parse_server_event(raw)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        " ",
        1,
        True,
        [],
        {},
        " ping",
        "ping "
    ]
)
def test_invalid_event_type(value):

    payload = event_payload()

    payload["type"] = value

    with pytest.raises(WebSocketProtocolError):
        parse_payload(payload)


@pytest.mark.parametrize(
    "value",
    [
        None,
        123,
        "",
        "invalid",
        "00000000-0000-0000-0000-000000000000",
        "123456781234423482341234567890ab",
        "{12345678-1234-4234-8234-1234567890ab}"
    ]
)
def test_invalid_event_id(value):

    payload = event_payload()

    payload["event_id"] = value

    with pytest.raises(WebSocketProtocolError):
        parse_payload(payload)


@pytest.mark.parametrize(
    "value",
    [
        None,
        123,
        "",
        "invalid",
        "2026-12-10",
        "2026-12-10T02:00:00",
        "2026-12-10 02:00:00+00:00",
        "2026-12-10T02:00:00+01:00",
        "2026-12-10T02:00:00-03:00",
        "2026-02-30T02:00:00+00:00"
    ]
)
def test_invalid_timestamp(value):

    payload = event_payload()

    payload["timestamp"] = value

    with pytest.raises(WebSocketProtocolError):
        parse_payload(payload)


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-10T02:00:00Z",
        "2026-12-10T02:00:00+00:00",
        "2026-12-10T02:00:00.123456+00:00"
    ]
)
def test_valid_utc_timestamp(value):

    payload = event_payload()

    payload["timestamp"] = value

    assert parse_payload(payload).timestamp == value


@pytest.mark.parametrize(
    "value",
    [None, [], "", 123, True]
)
def test_invalid_data_object(value):

    payload = event_payload()

    payload["data"] = value

    with pytest.raises(WebSocketProtocolError):
        parse_payload(payload)


@pytest.mark.parametrize(
    "field",
    ["connection_id", "user_id"]
)
def test_missing_connection_field(field):

    payload = event_payload()

    del payload["data"][field]

    with pytest.raises(WebSocketProtocolError):
        parse_payload(payload)


@pytest.mark.parametrize(
    "field",
    ["connection_id", "user_id"]
)
@pytest.mark.parametrize(
    "value",
    [None, "", "invalid", 123]
)
def test_invalid_connection_uuid(field, value):

    payload = event_payload()

    payload["data"][field] = value

    with pytest.raises(WebSocketProtocolError):
        parse_payload(payload)


def test_created_message():

    message = message_payload()

    result = parse_payload(
        event_payload(
            "message.created",
            message
        )
    )

    assert result.data == message

    assert result.is_known

    assert result.requires_sync


def test_deleted_message():

    message = message_payload(
        deleted=True
    )

    result = parse_payload(
        event_payload(
            "message.deleted",
            message
        )
    )

    assert result.data == message

    assert result.data["content"] is None

    assert result.requires_sync


def test_created_event_with_deleted_message():

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "message.created",
                message_payload(deleted=True)
            )
        )


def test_deleted_event_with_active_message():

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "message.deleted",
                message_payload()
            )
        )


def test_deleted_message_with_content():

    message = message_payload(
        deleted=True
    )

    message["content"] = "Unexpected content"

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "message.deleted",
                message
            )
        )


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "conversation_id",
        "sender_id",
        "client_message_id",
        "content",
        "message_type",
        "created_at",
        "deleted_at"
    ]
)
def test_missing_message_field(field):

    message = message_payload()

    del message[field]

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "message.created",
                message
            )
        )


@pytest.mark.parametrize(
    "content",
    [
        None,
        "",
        " ",
        123,
        [],
        "x" * 10001
    ]
)
def test_invalid_message_content(content):

    message = message_payload()

    message["content"] = content

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "message.created",
                message
            )
        )


def test_maximum_message_content():

    message = message_payload()

    message["content"] = "x" * 10000

    result = parse_payload(
        event_payload(
            "message.created",
            message
        )
    )

    assert len(result.data["content"]) == 10000


def test_unicode_message():

    message = message_payload()

    message["content"] = (
        "Ol\u00e1, mensagem de teste \U0001f600"
    )

    result = parse_payload(
        event_payload(
            "message.created",
            message
        )
    )

    assert result.data == message


@pytest.mark.parametrize(
    ("event_type", "status"),
    [
        ("message.delivered", "delivered"),
        ("message.delivered", "read"),
        ("message.read", "read")
    ]
)
def test_message_status(event_type, status):

    data = status_payload(status)

    result = parse_payload(
        event_payload(
            event_type,
            data
        )
    )

    assert result.data == data

    assert result.requires_sync


@pytest.mark.parametrize(
    ("event_type", "status"),
    [
        ("message.delivered", "sent"),
        ("message.read", "sent"),
        ("message.read", "delivered")
    ]
)
def test_incompatible_event_status(
    event_type,
    status
):

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                event_type,
                status_payload(status)
            )
        )


def test_inconsistent_status_payload():

    data = status_payload("delivered")

    data["status"] = "read"

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "message.read",
                data
            )
        )


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "message_id",
        "user_id",
        "delivered_at",
        "read_at",
        "status"
    ]
)
def test_missing_status_field(field):

    data = status_payload()

    del data[field]

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "message.delivered",
                data
            )
        )


def test_server_ping():

    ping_id = new_id()

    result = parse_payload(
        event_payload(
            "ping",
            {"ping_id": ping_id}
        )
    )

    assert result.data["ping_id"] == ping_id

    assert not result.requires_sync

    response = json.loads(
        encode_pong(result.data["ping_id"])
    )

    assert response == {
        "type": "pong",
        "data": {
            "ping_id": ping_id
        }
    }


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"ping_id": None},
        {"ping_id": ""},
        {"ping_id": 123},
        {"ping_id": "invalid"},
        {
            "ping_id":
                "00000000-0000-0000-0000-000000000000"
        }
    ]
)
def test_invalid_server_ping(data):

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload("ping", data)
        )


def test_heartbeat_preserves_exact_id():

    ping_id = (
        "ABCDEF12-1234-4234-8234-1234567890AB"
    )

    result = parse_payload(
        event_payload(
            "ping",
            {"ping_id": ping_id}
        )
    )

    assert result.data["ping_id"] == ping_id

    assert json.loads(
        encode_pong(ping_id)
    )["data"]["ping_id"] == ping_id


@pytest.mark.parametrize(
    "ping_id",
    [new_id(), "client-probe-1", ""]
)
def test_server_pong(ping_id):

    result = parse_payload(
        event_payload(
            "pong",
            {"ping_id": ping_id}
        )
    )

    assert result.data["ping_id"] == ping_id

    assert not result.requires_sync


def test_server_pong_without_id():

    result = parse_payload(
        event_payload("pong", {})
    )

    assert result.data == {}

    assert not result.requires_sync


@pytest.mark.parametrize(
    "value",
    [None, 123, True, [], {}]
)
def test_invalid_pong_id(value):

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload(
                "pong",
                {"ping_id": value}
            )
        )


@pytest.mark.parametrize(
    "code",
    [
        "invalid_json",
        "invalid_pong",
        "unsupported_event",
        "future_error"
    ]
)
def test_error_event(code):

    data = {
        "code": code,
        "message": "Protocol error"
    }

    result = parse_payload(
        event_payload("error", data)
    )

    assert result.data == data

    assert result.is_known

    assert not result.requires_sync


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"code": "invalid_json"},
        {"message": "Error"},
        {"code": None, "message": "Error"},
        {"code": "", "message": "Error"},
        {"code": "invalid_json", "message": 123},
        {"code": "invalid_json", "message": ""}
    ]
)
def test_invalid_error_event(data):

    with pytest.raises(WebSocketProtocolError):

        parse_payload(
            event_payload("error", data)
        )


def test_unknown_event():

    data = {
        "future_field": "example"
    }

    result = parse_payload(
        event_payload(
            "future.notification",
            data
        )
    )

    assert not result.is_known

    assert result.requires_sync

    assert result.data == data


def test_additional_envelope_fields():

    payload = event_payload()

    payload["future_field"] = True

    assert parse_payload(payload).is_known


def test_additional_connection_fields():

    payload = event_payload()

    payload["data"]["future_field"] = True

    result = parse_payload(payload)

    assert "future_field" not in result.data


@pytest.mark.parametrize(
    "raw",
    [
        '{"type":"ping","type":"pong"}',
        '{"data":{"ping_id":"a","ping_id":"b"}}',
        '{"data":{"nested":{"x":1,"x":2}}}'
    ]
)
def test_duplicate_json_keys(raw):

    with pytest.raises(
        WebSocketProtocolError,
        match="Invalid WebSocket JSON"
    ):
        parse_server_event(raw)


@pytest.mark.parametrize(
    "constant",
    ["NaN", "Infinity", "-Infinity", "1e999"]
)
def test_non_finite_json_numbers(constant):

    raw = (
        '{"value":'
        + constant
        + '}'
    )

    with pytest.raises(
        WebSocketProtocolError,
        match="Invalid WebSocket JSON"
    ):
        parse_server_event(raw)


def test_receive_size_limit():

    raw = "x" * (
        MAX_INCOMING_MESSAGE_SIZE + 1
    )

    with pytest.raises(
        WebSocketProtocolError,
        match="receive limit"
    ):
        parse_server_event(raw)


def test_receive_size_exact_boundary():

    payload = event_payload(
        "future.event",
        {"padding": ""}
    )

    raw = json.dumps(
        payload,
        separators=(",", ":")
    )

    remaining = (
        MAX_INCOMING_MESSAGE_SIZE
        - len(raw.encode("utf-8"))
    )

    payload["data"]["padding"] = (
        "x" * remaining
    )

    raw = json.dumps(
        payload,
        separators=(",", ":")
    )

    assert len(raw.encode("utf-8")) == (
        MAX_INCOMING_MESSAGE_SIZE
    )

    assert parse_server_event(raw).requires_sync


def test_receive_limit_uses_utf8_bytes():

    raw = "\U0001f600" * (
        MAX_INCOMING_MESSAGE_SIZE // 4 + 1
    )

    with pytest.raises(
        WebSocketProtocolError,
        match="receive limit"
    ):
        parse_server_event(raw)


@pytest.mark.parametrize(
    ("encoder", "event_type"),
    [
        (encode_ping, "ping"),
        (encode_pong, "pong")
    ]
)
def test_encode_heartbeat(
    encoder,
    event_type
):

    ping_id = new_id()

    raw = encoder(ping_id)

    assert isinstance(raw, str)

    assert json.loads(raw) == {
        "type": event_type,
        "data": {
            "ping_id": ping_id
        }
    }


@pytest.mark.parametrize(
    "encoder",
    [encode_ping, encode_pong]
)
@pytest.mark.parametrize(
    "value",
    [None, "", " ", 123, True, [], {}]
)
def test_invalid_outgoing_heartbeat(
    encoder,
    value
):

    with pytest.raises(WebSocketProtocolError):
        encoder(value)


@pytest.mark.parametrize(
    "encoder",
    [encode_ping, encode_pong]
)
def test_send_size_exact_boundary(encoder):

    overhead = (
        len(encoder("x").encode("utf-8"))
        - 1
    )

    ping_id = "x" * (
        MAX_OUTGOING_MESSAGE_SIZE
        - overhead
    )

    raw = encoder(ping_id)

    assert len(raw.encode("utf-8")) == (
        MAX_OUTGOING_MESSAGE_SIZE
    )

    with pytest.raises(
        WebSocketProtocolError,
        match="send limit"
    ):
        encoder(ping_id + "x")


def test_send_limit_uses_utf8_bytes():

    ping_id = "\U0001f600" * 1024

    with pytest.raises(
        WebSocketProtocolError,
        match="send limit"
    ):
        encode_ping(ping_id)


def test_invalid_unicode_text():

    with pytest.raises(
        WebSocketProtocolError,
        match="text encoding"
    ):
        parse_server_event("\ud800")


def test_invalid_outgoing_unicode():

    with pytest.raises(WebSocketProtocolError):
        encode_ping("\ud800")


def test_event_fields_are_frozen():

    result = parse_payload(
        event_payload()
    )

    with pytest.raises(FrozenInstanceError):
        result.type = "ping"


def test_event_repr_excludes_payload():

    message = message_payload()

    secret = "PRIVATE-MESSAGE-CONTENT"

    message["content"] = secret

    result = parse_payload(
        event_payload(
            "message.created",
            message
        )
    )

    assert secret not in repr(result)


def test_protocol_error_excludes_payload():

    message = message_payload()

    secret = "PRIVATE-MESSAGE-CONTENT"

    message["content"] = secret

    message["id"] = "invalid"

    with pytest.raises(
        WebSocketProtocolError
    ) as captured:

        parse_payload(
            event_payload(
                "message.created",
                message
            )
        )

    assert secret not in str(captured.value)

    assert secret not in repr(captured.value)


def test_event_id_is_not_a_sync_cursor():

    result = parse_payload(
        event_payload(
            "message.created",
            message_payload()
        )
    )

    assert result.requires_sync

    assert not hasattr(result, "cursor")

    assert not hasattr(result, "next_cursor")


def test_excessively_nested_json():

    raw = (
        "[" * 10000
        + "0"
        + "]" * 10000
    )

    with pytest.raises(WebSocketProtocolError):
        parse_server_event(raw)
