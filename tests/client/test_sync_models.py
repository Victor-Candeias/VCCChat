import pytest

from Client.rest import RestProtocolError

from Client.sync_models import (
    SyncPage,
    parse_checkpoint,
    parse_conversation,
    parse_message,
    parse_message_status,
    parse_message_item
)


VALID_CHECKPOINT = "Ab_-0123456789" * 5 + "A"


def test_valid_checkpoint():

    assert len(VALID_CHECKPOINT) == 71

    assert parse_checkpoint(
        {"cursor": VALID_CHECKPOINT}
    ) == VALID_CHECKPOINT


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"cursor": None},
        {"cursor": 42},
        {"cursor": ""},
        {"cursor": "a" * 70},
        {"cursor": "a" * 72},
        {"cursor": "/" * 71}
    ]
)
def test_invalid_checkpoint(payload):

    with pytest.raises(RestProtocolError):

        parse_checkpoint(payload)


@pytest.mark.parametrize(
    "items,next_cursor,has_more",
    [
        ([], None, False),
        ([{"id": "item-1"}], None, False),
        ([{"id": "item-1"}], "cursor-1", True)
    ]
)
def test_valid_page(
    items,
    next_cursor,
    has_more
):

    page = SyncPage.from_response(
        {
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more
        },
        limit=1
    )

    assert page.items == tuple(items)

    assert page.next_cursor == next_cursor

    assert page.has_more is has_more


@pytest.mark.parametrize(
    "payload",
    [
        None,

        {},

        {
            "items": [],
            "has_more": False
        },

        {
            "items": [],
            "next_cursor": None,
            "has_more": 0
        },

        {
            "items": {},
            "next_cursor": None,
            "has_more": False
        },

        {
            "items": ["invalid"],
            "next_cursor": None,
            "has_more": False
        },

        {
            "items": [{}, {}],
            "next_cursor": None,
            "has_more": False
        },

        {
            "items": [{}],
            "next_cursor": None,
            "has_more": True
        },

        {
            "items": [],
            "next_cursor": "next",
            "has_more": True
        },

        {
            "items": [{}],
            "next_cursor": " ",
            "has_more": True
        },

        {
            "items": [{}],
            "next_cursor": "a" * 129,
            "has_more": True
        },

        {
            "items": [{}],
            "next_cursor": "unexpected",
            "has_more": False
        }
    ]
)
def test_invalid_page(payload):

    with pytest.raises(RestProtocolError):

        SyncPage.from_response(
            payload,
            limit=1
        )


@pytest.mark.parametrize(
    "limit",
    [0, 101, True, 1.5]
)
def test_invalid_page_limit(limit):

    with pytest.raises(ValueError):

        SyncPage.from_response(
            {
                "items": [],
                "next_cursor": None,
                "has_more": False
            },
            limit=limit
        )


def test_sensitive_page_representation():

    page = SyncPage.from_response(
        {
            "items": [
                {
                    "content": "private-message-content"
                }
            ],
            "next_cursor": "private-pagination-cursor",
            "has_more": True
        },
        limit=1
    )

    assert "private-message-content" not in repr(page)

    assert "private-pagination-cursor" not in repr(page)

    assert "has_more=True" in repr(page)


CONVERSATION_ID = "550e8400-e29b-41d4-a716-446655440000"

CREATOR_ID = "660e8400-e29b-41d4-a716-446655440001"


def conversation_payload():

    return {
        "id": CONVERSATION_ID,
        "type": "group",
        "name": "Test conversation",
        "created_by": CREATOR_ID,
        "created_at": "2026-12-09T20:00:00Z"
    }


@pytest.mark.parametrize(
    "conversation_type,name,created_at",
    [
        (
            "private",
            None,
            "2026-12-09T20:00:00"
        ),
        (
            "group",
            "Test group",
            "2026-12-09T20:00:00Z"
        ),
        (
            "group",
            None,
            "2026-12-09T20:00:00+00:00"
        ),
        (
            "private",
            "",
            "2026-12-09T20:00:00+01:00"
        )
    ]
)
def test_valid_conversation(
    conversation_type,
    name,
    created_at
):

    payload = conversation_payload()

    payload["type"] = conversation_type
    payload["name"] = name
    payload["created_at"] = created_at

    parsed = parse_conversation(payload)

    assert parsed == payload

    assert parsed is not payload


def test_conversation_uuid_normalization():

    payload = conversation_payload()

    payload["id"] = CONVERSATION_ID.upper()

    payload["created_by"] = CREATOR_ID.upper()

    result = parse_conversation(payload)

    assert result["id"] == CONVERSATION_ID

    assert result["created_by"] == CREATOR_ID

    assert payload["id"] == CONVERSATION_ID.upper()

    assert payload["created_by"] == CREATOR_ID.upper()


def test_conversation_unknown_fields():

    payload = conversation_payload()

    payload["future_field"] = {
        "future_value": True
    }

    result = parse_conversation(payload)

    assert result == conversation_payload()

    assert "future_field" in payload

    assert "future_field" not in result


@pytest.mark.parametrize(
    "payload",
    [None, [], "invalid"]
)
def test_invalid_conversation_response(payload):

    with pytest.raises(RestProtocolError):

        parse_conversation(payload)


@pytest.mark.parametrize(
    "missing_field",
    [
        "id",
        "type",
        "name",
        "created_by",
        "created_at"
    ]
)
def test_missing_conversation_field(missing_field):

    payload = conversation_payload()

    del payload[missing_field]

    with pytest.raises(
        RestProtocolError,
        match="Missing conversation response fields"
    ):

        parse_conversation(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", None),
        ("id", "invalid-uuid"),
        ("id", 42),
        ("type", "channel"),
        ("type", []),
        ("name", 42),
        ("created_by", None),
        ("created_by", "invalid-uuid"),
        ("created_at", None),
        ("created_at", "2026-12-09"),
        ("created_at", "2026-13-09T20:00:00"),
        ("created_at", "2026-12-09T20:00:00Z garbage")
    ]
)
def test_invalid_conversation_field(field, value):

    payload = conversation_payload()

    payload[field] = value

    with pytest.raises(RestProtocolError):

        parse_conversation(payload)


MESSAGE_ID = "770e8400-e29b-41d4-a716-446655440002"

CLIENT_MESSAGE_ID = "880e8400-e29b-41d4-a716-446655440003"

STATUS_ID = "990e8400-e29b-41d4-a716-446655440004"

RECIPIENT_ID = "aa0e8400-e29b-41d4-a716-446655440005"

MESSAGE_TIMESTAMP = "2026-12-09T20:00:00Z"


def message_payload():

    return {
        "id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": CREATOR_ID,
        "client_message_id": CLIENT_MESSAGE_ID,
        "content": "Test message",
        "message_type": "text",
        "created_at": MESSAGE_TIMESTAMP,
        "deleted_at": None
    }


def status_payload():

    return {
        "id": STATUS_ID,
        "message_id": MESSAGE_ID,
        "user_id": RECIPIENT_ID,
        "delivered_at": None,
        "read_at": None,
        "status": "sent"
    }


def message_item_payload():

    return {
        "message": message_payload(),
        "statuses": [status_payload()]
    }


@pytest.mark.parametrize(
    "deleted",
    [False, True]
)
def test_valid_message(deleted):

    payload = message_payload()

    if deleted:

        payload["content"] = None

        payload["deleted_at"] = MESSAGE_TIMESTAMP

    result = parse_message(payload)

    assert result == payload

    assert result is not payload


@pytest.mark.parametrize(
    "delivered_at,read_at,status",
    [
        (None, None, "sent"),

        (MESSAGE_TIMESTAMP, None, "delivered"),

        (
            MESSAGE_TIMESTAMP,
            MESSAGE_TIMESTAMP,
            "read"
        ),

        (
            None,
            MESSAGE_TIMESTAMP,
            "read"
        )
    ]
)
def test_valid_message_status(
    delivered_at,
    read_at,
    status
):

    payload = status_payload()

    payload["delivered_at"] = delivered_at

    payload["read_at"] = read_at

    payload["status"] = status

    assert parse_message_status(payload) == payload


def test_message_item_normalization():

    payload = message_item_payload()

    payload["message"]["id"] = MESSAGE_ID.upper()

    payload["message"]["future_field"] = True

    payload["statuses"][0]["message_id"] = (
        MESSAGE_ID.upper()
    )

    payload["statuses"][0]["user_id"] = (
        RECIPIENT_ID.upper()
    )

    payload["statuses"][0]["future_field"] = True

    payload["future_field"] = True

    result = parse_message_item(
        payload,
        conversation_id=CONVERSATION_ID.upper()
    )

    assert result == message_item_payload()

    assert result is not payload

    assert payload["message"]["id"] == MESSAGE_ID.upper()

    assert "future_field" in payload["message"]


@pytest.mark.parametrize(
    "missing_field",
    tuple(message_payload())
)
def test_missing_message_field(missing_field):

    payload = message_payload()

    del payload[missing_field]

    with pytest.raises(RestProtocolError):

        parse_message(payload)


@pytest.mark.parametrize(
    "missing_field",
    tuple(status_payload())
)
def test_missing_message_status_field(missing_field):

    payload = status_payload()

    del payload[missing_field]

    with pytest.raises(RestProtocolError):

        parse_message_status(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", None),

        ("conversation_id", "invalid-uuid"),

        ("sender_id", 42),

        ("client_message_id", "invalid-uuid"),

        ("content", None),

        ("content", 42),

        ("content", " "),

        ("content", "a" * 10001),

        ("message_type", "image"),

        ("created_at", "invalid-timestamp"),

        ("deleted_at", "invalid-timestamp"),

        ("deleted_at", MESSAGE_TIMESTAMP)
    ]
)
def test_invalid_message_field(field, value):

    payload = message_payload()

    payload[field] = value

    with pytest.raises(RestProtocolError):

        parse_message(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", None),

        ("message_id", "invalid-uuid"),

        ("user_id", 42),

        ("delivered_at", "invalid-timestamp"),

        ("read_at", "invalid-timestamp"),

        ("status", "unknown"),

        ("status", "delivered")
    ]
)
def test_invalid_message_status_field(
    field,
    value
):

    payload = status_payload()

    payload[field] = value

    with pytest.raises(RestProtocolError):

        parse_message_status(payload)


@pytest.mark.parametrize(
    "parser",
    [
        parse_message,
        parse_message_status
    ]
)
def test_invalid_message_object(parser):

    with pytest.raises(RestProtocolError):

        parser(None)


@pytest.mark.parametrize(
    "invalid_case",
    [
        "invalid_object",
        "missing_message",
        "invalid_status_list",
        "wrong_conversation",
        "wrong_status_message",
        "duplicate_status_user",
        "duplicate_status_id"
    ]
)
def test_invalid_message_item(invalid_case):

    payload = message_item_payload()

    if invalid_case == "invalid_object":

        payload = None

    elif invalid_case == "missing_message":

        del payload["message"]

    elif invalid_case == "invalid_status_list":

        payload["statuses"] = {}

    elif invalid_case == "wrong_conversation":

        payload["message"]["conversation_id"] = (
            CREATOR_ID
        )

    elif invalid_case == "wrong_status_message":

        payload["statuses"][0]["message_id"] = (
            CREATOR_ID
        )

    elif invalid_case == "duplicate_status_user":

        second_status = status_payload()

        second_status["id"] = CLIENT_MESSAGE_ID

        payload["statuses"].append(second_status)

    elif invalid_case == "duplicate_status_id":

        second_status = status_payload()

        second_status["user_id"] = CREATOR_ID

        payload["statuses"].append(second_status)

    with pytest.raises(RestProtocolError):

        parse_message_item(
            payload,
            conversation_id=CONVERSATION_ID
        )
