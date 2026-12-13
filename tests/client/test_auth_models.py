from dataclasses import FrozenInstanceError
from datetime import datetime

import pytest

from Client.auth import (
    SessionTokens,
    AuthenticatedUser,
    AuthSession
)

from Client.rest import RestProtocolError


@pytest.fixture
def token_payload():

    return {
        "access_token": "test-access-token",
        "refresh_token": "r" * 64,
        "token_type": "bearer",
        "expires_in": 900
    }


@pytest.fixture
def user_payload():

    return {
        "id": "550E8400-E29B-41D4-A716-446655440000",
        "username": "test-user",
        "email": "test@example.com",
        "display_name": "Test User",
        "is_active": True,
        "created_at": "2026-12-09T12:00:00"
    }


def test_valid_token_response(token_payload):

    tokens = SessionTokens.from_response(
        token_payload,
        request_started_at=100.0
    )

    assert tokens.access_token == \
        token_payload["access_token"]

    assert tokens.refresh_token == \
        token_payload["refresh_token"]

    assert tokens.token_type == "bearer"

    assert tokens.expires_in == 900

    assert tokens.expires_at == 1000.0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("access_token", None),
        ("access_token", ""),
        ("access_token", "invalid token"),
        ("access_token", "token\r\nheader"),
        ("refresh_token", "r" * 31),
        ("refresh_token", "r" * 513),
        ("token_type", None),
        ("token_type", "basic"),
        ("expires_in", 0),
        ("expires_in", True),
        ("expires_in", 1.5),
        ("expires_in", 10 ** 400)
    ]
)
def test_invalid_token_response(
    token_payload,
    field,
    value
):

    token_payload[field] = value

    with pytest.raises(RestProtocolError):

        SessionTokens.from_response(
            token_payload,
            request_started_at=100.0
        )


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-12-09T12:00:00",
        "2026-12-09T12:00:00+00:00"
    ]
)
def test_authenticated_user(
    user_payload,
    timestamp
):

    user_payload["created_at"] = timestamp

    user = AuthenticatedUser.from_response(
        user_payload
    )

    assert user.id == \
        "550e8400-e29b-41d4-a716-446655440000"

    assert user.username == "test-user"

    assert user.email == "test@example.com"

    assert user.display_name == "Test User"

    assert user.is_active is True

    assert user.created_at == \
        datetime.fromisoformat(timestamp)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", None),
        ("id", "invalid-uuid"),
        ("username", ""),
        ("email", None),
        ("display_name", " "),
        ("is_active", False),
        ("is_active", 1),
        ("created_at", "invalid-timestamp")
    ]
)
def test_invalid_authenticated_user(
    user_payload,
    field,
    value
):

    user_payload[field] = value

    with pytest.raises(RestProtocolError):

        AuthenticatedUser.from_response(
            user_payload
        )


def test_token_expiration(token_payload):

    tokens = SessionTokens.from_response(
        token_payload,
        request_started_at=100.0
    )

    assert not tokens.is_expired(
        now=999.99
    )

    assert tokens.is_expired(
        now=1000.0
    )

    assert tokens.is_expired(
        now=1001.0
    )


def test_session_immutability_and_repr(
    token_payload,
    user_payload
):

    tokens = SessionTokens.from_response(
        token_payload,
        request_started_at=100.0
    )

    user = AuthenticatedUser.from_response(
        user_payload
    )

    session = AuthSession(
        server_url="http://127.0.0.1:8001",
        user=user,
        tokens=tokens
    )

    assert session.user == user

    assert session.tokens == tokens

    for representation in (
        repr(tokens),
        repr(session),
        str(session)
    ):

        assert tokens.access_token not in \
            representation

        assert tokens.refresh_token not in \
            representation

    assert user.email not in repr(user)

    assert user.email not in repr(session)

    with pytest.raises(FrozenInstanceError):

        session.server_url = \
            "https://external.example.com"

    with pytest.raises(FrozenInstanceError):

        tokens.access_token = "replacement"

    with pytest.raises(FrozenInstanceError):

        user.username = "replacement"
