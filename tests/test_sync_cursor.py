import base64
import hmac
import os
import struct

from uuid import UUID, uuid4

import pytest

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fastapi import HTTPException

from Server.security.auth import settings

from Server.security.sync_cursor import (
    CURSOR_FORMAT,
    CURSOR_MAX_LENGTH,
    CURSOR_LENGTH,
    CURSOR_VERSION,
    CURSOR_BINARY_SIZE,
    CURSOR_AAD,
    NONCE_SIZE,
    MAX_SEQUENCE_ID,
    encode_sync_cursor,
    decode_sync_cursor,
    get_encryption_key
)


USER_ID = str(uuid4())

OTHER_USER_ID = str(uuid4())


def assert_invalid(cursor, user_id=USER_ID):

    with pytest.raises(HTTPException) as error:

        decode_sync_cursor(cursor, user_id, generation_id=TEST_GENERATION)

    assert error.value.status_code == 400

    assert error.value.detail == (
        "Invalid synchronization cursor"
    )


def encode_raw(value):

    return (
        base64.urlsafe_b64encode(value)
        .decode("ascii")
        .rstrip("=")
    )


def decode_raw(cursor):

    return base64.urlsafe_b64decode(
        cursor + "=" * (-len(cursor) % 4)
    )


def tamper_cursor(cursor, position):

    decoded = bytearray(
        decode_raw(cursor)
    )

    decoded[position] ^= 1

    return encode_raw(decoded)


def create_authenticated_cursor(
    sequence_id,
    version=CURSOR_VERSION,
    aad=CURSOR_AAD
):

    payload = struct.pack(
        CURSOR_FORMAT,
        UUID(USER_ID).bytes,
        sequence_id
    )

    nonce = os.urandom(NONCE_SIZE)

    encrypted = AESGCM(
        get_encryption_key(generation_id=TEST_GENERATION)
    ).encrypt(
        nonce,
        payload,
        aad
    )

    return encode_raw(
        bytes([version])
        + nonce
        + encrypted
    )


@pytest.mark.parametrize(
    "sequence_id",
    [
        0,
        1,
        1000,
        MAX_SEQUENCE_ID
    ]
)
def test_cursor_roundtrip(sequence_id):

    cursor = encode_sync_cursor(USER_ID, sequence_id, generation_id=TEST_GENERATION)

    assert decode_sync_cursor(cursor, USER_ID, generation_id=TEST_GENERATION) == sequence_id


def test_cursor_url_safe():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert len(cursor) == 71

    assert len(cursor) == CURSOR_LENGTH

    assert len(decode_raw(cursor)) == (
        CURSOR_BINARY_SIZE
    )

    assert "+" not in cursor

    assert "/" not in cursor

    assert "=" not in cursor


def test_cursor_same_user_same_sequence():

    first = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    second = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert first != second

    assert decode_sync_cursor(first, USER_ID, generation_id=TEST_GENERATION) == 125

    assert decode_sync_cursor(second, USER_ID, generation_id=TEST_GENERATION) == 125

    assert decode_raw(first)[1:13] != (
        decode_raw(second)[1:13]
    )


def test_cursor_different_users():

    first = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    second = encode_sync_cursor(OTHER_USER_ID, 125, generation_id=TEST_GENERATION)

    assert first != second

    assert decode_sync_cursor(first, USER_ID, generation_id=TEST_GENERATION) == 125

    assert decode_sync_cursor(second, OTHER_USER_ID, generation_id=TEST_GENERATION) == 125

    assert_invalid(first, OTHER_USER_ID)

    assert_invalid(second, USER_ID)


def test_cursor_different_sequences():

    first = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    second = encode_sync_cursor(USER_ID, 126, generation_id=TEST_GENERATION)

    assert first != second

    assert decode_sync_cursor(first, USER_ID, generation_id=TEST_GENERATION) == 125

    assert decode_sync_cursor(second, USER_ID, generation_id=TEST_GENERATION) == 126


def test_cursor_other_user_rejected():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(
        cursor,
        OTHER_USER_ID
    )


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "invalid",
        "%%%%",
        "abc def",
        "a" * (CURSOR_MAX_LENGTH + 1),
        None,
        123
    ]
)
def test_malformed_cursor(cursor):

    assert_invalid(cursor)


def test_cursor_tampered_payload():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(
        tamper_cursor(
            cursor,
            1 + NONCE_SIZE
        )
    )


def test_cursor_tampered_auth_tag():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(
        tamper_cursor(cursor, -1)
    )


def test_cursor_truncated():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(cursor[:-4])


def test_cursor_extra_data():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(cursor + "AAAA")


def test_cursor_invalid_padding():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(cursor + "=")


@pytest.mark.parametrize(
    "sequence_id",
    [
        -1,
        MAX_SEQUENCE_ID + 1,
        True,
        1.5,
        "125",
        None
    ]
)
def test_invalid_sequence_encoding(sequence_id):

    with pytest.raises(ValueError):

        encode_sync_cursor(USER_ID, sequence_id, generation_id=TEST_GENERATION)


def test_cursor_invalid_user():

    with pytest.raises(ValueError):

        encode_sync_cursor('invalid-user', 125, generation_id=TEST_GENERATION)


def test_cursor_invalid_authenticated_user():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(
        cursor,
        "invalid-user"
    )


def test_cursor_unsupported_version():

    cursor = create_authenticated_cursor(
        sequence_id=125,
        version=CURSOR_VERSION + 1
    )

    assert_invalid(cursor)


def test_cursor_authenticated_invalid_sequence():

    cursor = create_authenticated_cursor(
        sequence_id=MAX_SEQUENCE_ID + 1
    )

    assert_invalid(cursor)


def test_cursor_secret_rotation(monkeypatch):

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    monkeypatch.setattr(
        settings,
        "JWT_SECRET_KEY",
        settings.JWT_SECRET_KEY + "-rotated"
    )

    assert_invalid(cursor)

    new_cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert decode_sync_cursor(new_cursor, USER_ID, generation_id=TEST_GENERATION) == 125


def test_cursor_encryption_key_separation():

    jwt_secret = settings.JWT_SECRET_KEY.encode(
        "utf-8"
    )

    key = get_encryption_key(generation_id=TEST_GENERATION)

    assert key != jwt_secret

    assert len(key) == 32

    old_signing_key = hmac.digest(
        jwt_secret,
        b"VCCChat:sync-cursor:v1",
        "sha256"
    )

    assert key != old_signing_key


def test_cursor_tampered_nonce():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(
        tamper_cursor(cursor, 1)
    )


def test_cursor_tampered_version():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    assert_invalid(
        tamper_cursor(cursor, 0)
    )


def test_cursor_invalid_associated_data():

    cursor = create_authenticated_cursor(
        sequence_id=125,
        aad=b"invalid-context"
    )

    assert_invalid(cursor)


def test_cursor_v1_rejected():

    payload = struct.pack(
        ">B16sQ",
        1,
        UUID(USER_ID).bytes,
        125
    )

    key = hmac.digest(
        settings.JWT_SECRET_KEY.encode("utf-8"),
        b"VCCChat:sync-cursor:v1",
        "sha256"
    )

    signature = hmac.digest(
        key,
        payload,
        "sha256"
    )

    cursor = encode_raw(
        payload + signature
    )

    assert len(cursor) == 76

    assert_invalid(cursor)


def test_cursor_noncanonical_base64():

    cursor = encode_sync_cursor(USER_ID, 125, generation_id=TEST_GENERATION)

    alphabet = (
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz"
        "0123456789-_"
    )

    index = alphabet.index(cursor[-1])

    assert index % 4 == 0

    noncanonical = (
        cursor[:-1]
        + alphabet[index + 1]
    )

    assert noncanonical != cursor

    assert decode_raw(noncanonical) == (
        decode_raw(cursor)
    )

    assert_invalid(noncanonical)


TEST_GENERATION = 'e0d473ea-67f7-4bc6-a8a7-bcd9d032a273'
