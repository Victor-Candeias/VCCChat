import asyncio
import json
import os
import sqlite3
import time

from pathlib import Path
from uuid import uuid4

import httpx
import jwt
import pytest

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus


BASE_URL = os.environ.get("VCCCHAT_TEST_URL")

WS_URL = (
    BASE_URL.replace("http://", "ws://", 1)
    + "/api/v1/ws"
    if BASE_URL else None
)


@pytest.fixture(scope="module")
def client():

    assert BASE_URL == "http://127.0.0.1:8001"

    with httpx.Client(
        base_url=BASE_URL,
        timeout=30
    ) as instance:

        yield instance


def create_identity(client):

    suffix = uuid4().hex[:12]

    username = f"ws_{suffix}"
    password = f"Test!{uuid4().hex}"

    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": password,
            "display_name": "WebSocket Test"
        }
    )

    assert response.status_code == 201

    user_id = response.json()["id"]

    response = client.post(
        "/api/v1/auth/login",
        json={
            "username": username,
            "password": password
        }
    )

    assert response.status_code == 200

    return {
        **response.json(),
        "user_id": user_id
    }


@pytest.fixture(scope="module")
def identity(client):

    return create_identity(client)


def auth_headers(token):

    return {
        "Authorization": f"Bearer {token}"
    }


def open_socket(token=None, headers=None):

    return connect(
        WS_URL,
        additional_headers=(
            headers if headers is not None
            else auth_headers(token)
            if token is not None
            else None
        ),
        open_timeout=10,
        close_timeout=3,
        proxy=None
    )


async def receive_event(socket):

    raw = await asyncio.wait_for(
        socket.recv(),
        timeout=10
    )

    return json.loads(raw)


def assert_rejected(token=None, headers=None):

    async def run():

        with pytest.raises(InvalidStatus) as error:

            async with open_socket(
                token,
                headers
            ):

                pytest.fail(
                    "Unauthenticated connection accepted"
                )

        assert error.value.response.status_code == 403

    asyncio.run(run())


def modify_token(identity, changes, key=None):

    from Server.security.auth import settings

    payload = jwt.decode(
        identity["access_token"],
        options={
            "verify_signature": False
        }
    )

    payload.update(changes)

    return jwt.encode(
        payload,
        key or settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM
    )


def update_test_database(sql, parameters):

    from Server.database.connection import (
        DATABASE_PATH,
        DEFAULT_DATABASE_PATH
    )

    expected = Path(
        os.environ["VCCCHAT_DATABASE_PATH"]
    ).resolve()

    assert DATABASE_PATH == expected

    assert (
        DATABASE_PATH
        != DEFAULT_DATABASE_PATH.resolve()
    )

    assert str(DATABASE_PATH).startswith(
        "/tmp/vccchat-tests."
    )

    with sqlite3.connect(
        DATABASE_PATH,
        timeout=5
    ) as db:

        result = db.execute(sql, parameters)

        assert result.rowcount == 1

        db.commit()


def test_wa01_valid_access_token(identity):

    async def run():

        async with open_socket(
            identity["access_token"]
        ) as socket:

            event = await receive_event(socket)

            assert (
                event["type"]
                == "connection.established"
            )

            assert (
                event["data"]["user_id"]
                == identity["user_id"]
            )

    asyncio.run(run())


def test_wa02_missing_token():

    assert_rejected()


def test_wa03_invalid_token():

    assert_rejected("invalid-jwt")


def test_wa04_expired_token(identity):

    now = int(time.time())

    token = modify_token(
        identity,
        {
            "iat": now - 60,
            "exp": now - 1
        }
    )

    assert_rejected(token)


def test_wa05_invalid_signature(identity):

    token = modify_token(
        identity,
        {},
        key="invalid-test-key-" + uuid4().hex
    )

    assert_rejected(token)


def test_wa06_refresh_token(identity):

    assert_rejected(
        identity["refresh_token"]
    )


def test_wa07_unknown_user(identity):

    token = modify_token(
        identity,
        {"sub": str(uuid4())}
    )

    assert_rejected(token)


def test_wa08_inactive_user(client):

    user = create_identity(client)

    update_test_database(
        "UPDATE users SET is_active = 0 WHERE id = ?",
        (user["user_id"],)
    )

    assert_rejected(user["access_token"])


def test_wa09_revoked_session(client):

    user = create_identity(client)

    response = client.post(
        "/api/v1/auth/logout",
        headers=auth_headers(
            user["access_token"]
        )
    )

    assert response.status_code == 200

    assert_rejected(user["access_token"])


def test_wa10_expired_session(client):

    user = create_identity(client)

    payload = jwt.decode(
        user["access_token"],
        options={
            "verify_signature": False
        }
    )

    update_test_database(
        """
        UPDATE user_sessions
        SET expires_at = ?
        WHERE id = ?
        """,
        (
            int(time.time()) - 1,
            payload["sid"]
        )
    )

    assert_rejected(user["access_token"])


def test_wa11_invalid_token_type(identity):

    token = modify_token(
        identity,
        {"type": "refresh"}
    )

    assert_rejected(token)


def test_wa12_unknown_session(identity):

    token = modify_token(
        identity,
        {"sid": str(uuid4())}
    )

    assert_rejected(token)


def test_wa13_invalid_audience(identity):

    token = modify_token(
        identity,
        {"aud": "OtherApplication"}
    )

    assert_rejected(token)


def test_wa14_invalid_issuer(identity):

    token = modify_token(
        identity,
        {"iss": "OtherApplication"}
    )

    assert_rejected(token)


def test_wa15_invalid_authentication_scheme():

    assert_rejected(
        headers={
            "Authorization": "Basic invalid"
        }
    )
