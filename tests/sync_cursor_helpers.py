import hmac
import struct

from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from Server.security.sync_cursor import (
    CURSOR_VERSION,
    CURSOR_LENGTH,
    CURSOR_BINARY_SIZE,
    CURSOR_KEY_CONTEXT,
    CURSOR_FORMAT,
    CURSOR_AAD,
    NONCE_SIZE,
    decode_base64,
    validate_sequence_id
)


def bind_isolated_cursor_key(client, environment):

    secret = environment["JWT_SECRET_KEY"].encode(
        "utf-8"
    )

    assert secret

    client._test_sync_cursor_key = hmac.digest(
        secret,
        CURSOR_KEY_CONTEXT,
        "sha256"
    )


def isolated_cursor_sequence(
    client,
    user,
    cursor
):

    assert isinstance(cursor, str)

    assert len(cursor) == CURSOR_LENGTH

    decoded = decode_base64(cursor)

    assert len(decoded) == CURSOR_BINARY_SIZE

    assert decoded[0] == CURSOR_VERSION

    nonce = decoded[
        1:1 + NONCE_SIZE
    ]

    encrypted = decoded[
        1 + NONCE_SIZE:
    ]

    key = client._test_sync_cursor_key

    payload = AESGCM(key).decrypt(
        nonce,
        encrypted,
        CURSOR_AAD
    )

    cursor_user, sequence_id = struct.unpack(
        CURSOR_FORMAT,
        payload
    )

    assert hmac.compare_digest(
        cursor_user,
        UUID(user["user_id"]).bytes
    )

    validate_sequence_id(sequence_id)

    return sequence_id
