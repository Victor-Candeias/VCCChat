"""SEC-001 history generation cryptographic regression tests."""

import base64
import hmac
import struct
from uuid import UUID

import pytest

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException

from Server.security.auth import settings
from Server.security.sync_cursor import (
    CURSOR_VERSION,
    CURSOR_LENGTH,
    CURSOR_BINARY_SIZE,
    MAX_SEQUENCE_ID,
    encode_sync_cursor,
    decode_sync_cursor,
    get_encryption_key,
)


USER = "00000000-0000-4000-8000-000000000001"
GENERATION_A = "e0d473ea-67f7-4bc6-a8a7-bcd9d032a273"
GENERATION_B = "0c150617-7fb2-4740-b3c9-e102e76e60f3"

INVALID_GENERATIONS = (
    None,
    "",
    "invalid-generation",
    GENERATION_A.upper(),
    GENERATION_A.replace("-", ""),
    "00000000-0000-0000-0000-000000000000",
)


@pytest.fixture(autouse=True)
def synthetic_secret(monkeypatch):
    monkeypatch.setattr(
        settings,
        "JWT_SECRET_KEY",
        "SEC-001-independent-cryptographic-test-secret"
    )


def reject_cursor(cursor, generation):
    with pytest.raises(HTTPException) as error:
        decode_sync_cursor(
            cursor, USER, generation_id=generation
        )

    assert error.value.status_code == 400
    assert error.value.detail == "Invalid synchronization cursor"


def raw_encode(value):
    return base64.urlsafe_b64encode(
        value
    ).decode("ascii").rstrip("=")


def raw_decode(value):
    return base64.urlsafe_b64decode(
        value + "=" * (-len(value) % 4)
    )


@pytest.mark.parametrize(
    "sequence",
    [0, 1, 125, MAX_SEQUENCE_ID]
)
@pytest.mark.parametrize(
    "source,target",
    [
        (GENERATION_A, GENERATION_B),
        (GENERATION_B, GENERATION_A),
    ]
)
def test_generation_isolation(source, target, sequence):
    cursor = encode_sync_cursor(
        USER, sequence, generation_id=source
    )

    assert len(cursor) == 71

    assert decode_sync_cursor(
        cursor, USER, generation_id=source
    ) == sequence

    reject_cursor(cursor, target)

    fresh = encode_sync_cursor(
        USER, sequence, generation_id=target
    )

    assert decode_sync_cursor(
        fresh, USER, generation_id=target
    ) == sequence

    reject_cursor(fresh, source)


def test_independent_v3_cryptographic_contract():
    secret = settings.JWT_SECRET_KEY.encode("utf-8")

    expected = hmac.digest(
        secret,
        b"VCCChat:sync-cursor:v3:key"
        + b"\x00"
        + UUID(GENERATION_A).bytes,
        "sha256"
    )

    key = get_encryption_key(GENERATION_A)

    assert len(key) == 32
    assert key == expected
    assert key == get_encryption_key(GENERATION_A)
    assert key != get_encryption_key(GENERATION_B)

    cursor = encode_sync_cursor(
        USER, 125, generation_id=GENERATION_A
    )

    raw = raw_decode(cursor)

    assert CURSOR_VERSION == 3
    assert CURSOR_LENGTH == 71
    assert CURSOR_BINARY_SIZE == 53

    assert len(cursor) == 71
    assert len(raw) == 53
    assert raw[0] == 3

    nonce = raw[1:13]
    encrypted = raw[13:]

    assert len(nonce) == 12
    assert len(encrypted) == 40

    aad = b"VCCChat:sync-cursor:v3:" + b"\x03"

    payload = AESGCM(expected).decrypt(
        nonce, encrypted, aad
    )

    assert len(payload) == 24

    assert struct.unpack(">16sQ", payload) == (
        UUID(USER).bytes, 125
    )

    independent_nonce = bytes(range(12))

    independent_payload = struct.pack(
        ">16sQ", UUID(USER).bytes, 126
    )

    independent_encrypted = AESGCM(expected).encrypt(
        independent_nonce, independent_payload, aad
    )

    independent_cursor = raw_encode(
        b"\x03"
        + independent_nonce
        + independent_encrypted
    )

    assert decode_sync_cursor(
        independent_cursor,
        USER,
        generation_id=GENERATION_A
    ) == 126


@pytest.mark.parametrize("relabel", [False, True])
def test_legacy_v2_cursor_rejected(relabel):
    secret = settings.JWT_SECRET_KEY.encode("utf-8")

    legacy_key = hmac.digest(
        secret,
        b"VCCChat:sync-cursor:v2:key",
        "sha256"
    )

    nonce = bytes(range(12))

    payload = struct.pack(
        ">16sQ", UUID(USER).bytes, 125
    )

    aad = b"VCCChat:sync-cursor:v2:" + b"\x02"

    encrypted = AESGCM(legacy_key).encrypt(
        nonce, payload, aad
    )

    assert AESGCM(legacy_key).decrypt(
        nonce, encrypted, aad
    ) == payload

    version = b"\x03" if relabel else b"\x02"

    cursor = raw_encode(version + nonce + encrypted)

    assert len(cursor) == 71

    reject_cursor(cursor, GENERATION_A)


@pytest.mark.parametrize("generation", INVALID_GENERATIONS)
def test_invalid_generation_encoding(generation):
    with pytest.raises(
        RuntimeError,
        match="Invalid synchronization history generation"
    ):
        encode_sync_cursor(
            USER, 125, generation_id=generation
        )


@pytest.mark.parametrize("generation", INVALID_GENERATIONS)
def test_invalid_generation_decoding(generation):
    cursor = encode_sync_cursor(
        USER, 125, generation_id=GENERATION_A
    )

    with pytest.raises(
        RuntimeError,
        match="Invalid synchronization history generation"
    ):
        decode_sync_cursor(
            cursor, USER, generation_id=generation
        )


def test_generation_argument_is_required():
    cursor = encode_sync_cursor(
        USER, 125, generation_id=GENERATION_A
    )

    with pytest.raises(TypeError):
        encode_sync_cursor(USER, 125)

    with pytest.raises(TypeError):
        decode_sync_cursor(cursor, USER)

    with pytest.raises(TypeError):
        get_encryption_key()
