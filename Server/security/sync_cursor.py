import base64
import binascii
import hmac
import os
import re
import struct

from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fastapi import HTTPException

from Server.security.auth import settings


CURSOR_VERSION = 3

CURSOR_MAX_LENGTH = 256

CURSOR_LENGTH = 71

MAX_SEQUENCE_ID = (2 ** 63) - 1

CURSOR_KEY_CONTEXT = b"VCCChat:sync-cursor:v3:key"

CURSOR_FORMAT = ">16sQ"

CURSOR_PAYLOAD_SIZE = struct.calcsize(
    CURSOR_FORMAT
)

NONCE_SIZE = 12

AUTH_TAG_SIZE = 16

CURSOR_BINARY_SIZE = (
    1
    + NONCE_SIZE
    + CURSOR_PAYLOAD_SIZE
    + AUTH_TAG_SIZE
)

CURSOR_AAD = (
    b"VCCChat:sync-cursor:v3:"
    + bytes([CURSOR_VERSION])
)

BASE64_PATTERN = re.compile(
    r"^[A-Za-z0-9_-]+$"
)


def invalid_cursor():

    return HTTPException(
        status_code=400,
        detail="Invalid synchronization cursor"
    )


def generation_context(generation_id: str) -> bytes:
    """Return canonical bytes for a persistent history generation."""

    if not isinstance(generation_id, str):
        raise RuntimeError(
            "Invalid synchronization history generation"
        )

    try:
        generation = UUID(generation_id)

    except ValueError:
        raise RuntimeError(
            "Invalid synchronization history generation"
        ) from None

    if (
        generation.version != 4
        or str(generation) != generation_id
    ):
        raise RuntimeError(
            "Invalid synchronization history generation"
        )

    return generation.bytes


def get_encryption_key(generation_id: str) -> bytes:

    secret = settings.JWT_SECRET_KEY.encode(
        "utf-8"
    )

    if not secret:

        raise RuntimeError(
            "JWT_SECRET_KEY cannot be empty"
        )

    return hmac.digest(
        secret,
        CURSOR_KEY_CONTEXT
        + b"\x00"
        + generation_context(generation_id),
        "sha256"
    )


def validate_sequence_id(
    sequence_id: int
) -> None:

    if (
        type(sequence_id) is not int
        or sequence_id < 0
        or sequence_id > MAX_SEQUENCE_ID
    ):

        raise ValueError(
            "Invalid synchronization sequence"
        )


def encode_base64(value: bytes) -> str:

    return (
        base64.urlsafe_b64encode(value)
        .decode("ascii")
        .rstrip("=")
    )


def decode_base64(value: str) -> bytes:

    if not BASE64_PATTERN.fullmatch(value):

        raise ValueError(
            "Invalid base64 encoding"
        )

    padding = "=" * (-len(value) % 4)

    decoded = base64.b64decode(
        value + padding,
        altchars=b"-_",
        validate=True
    )

    if encode_base64(decoded) != value:

        raise ValueError(
            "Non-canonical base64 encoding"
        )

    return decoded


def encode_sync_cursor(
    user_id: str,
    sequence_id: int,
    *,
    generation_id: str
) -> str:

    validate_sequence_id(sequence_id)

    user_uuid = UUID(user_id)

    payload = struct.pack(
        CURSOR_FORMAT,
        user_uuid.bytes,
        sequence_id
    )

    nonce = os.urandom(NONCE_SIZE)

    cipher = AESGCM(
        get_encryption_key(generation_id)
    )

    encrypted = cipher.encrypt(
        nonce,
        payload,
        CURSOR_AAD
    )

    return encode_base64(
        bytes([CURSOR_VERSION])
        + nonce
        + encrypted
    )


def decode_sync_cursor(
    cursor: str,
    user_id: str,
    *,
    generation_id: str
) -> int:

    try:

        if (
            not isinstance(cursor, str)
            or len(cursor) > CURSOR_MAX_LENGTH
            or len(cursor) != CURSOR_LENGTH
        ):

            raise ValueError(
                "Invalid cursor length"
            )

        decoded = decode_base64(cursor)

        if len(decoded) != CURSOR_BINARY_SIZE:

            raise ValueError(
                "Invalid cursor size"
            )

        version = decoded[0]

        if version != CURSOR_VERSION:

            raise ValueError(
                "Unsupported cursor version"
            )

        nonce = decoded[
            1:1 + NONCE_SIZE
        ]

        encrypted = decoded[
            1 + NONCE_SIZE:
        ]

        cipher = AESGCM(
            get_encryption_key(generation_id)
        )

        payload = cipher.decrypt(
            nonce,
            encrypted,
            CURSOR_AAD
        )

        cursor_user, sequence_id = struct.unpack(
            CURSOR_FORMAT,
            payload
        )

        if not isinstance(user_id, str):

            raise ValueError(
                "Invalid authenticated user"
            )

        if not hmac.compare_digest(
            cursor_user,
            UUID(user_id).bytes
        ):

            raise ValueError(
                "Cursor belongs to another user"
            )

        validate_sequence_id(sequence_id)

        return sequence_id

    except (
        InvalidTag,
        ValueError,
        TypeError,
        UnicodeError,
        binascii.Error,
        struct.error
    ):

        raise invalid_cursor() from None
