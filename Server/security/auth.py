from pathlib import Path
from datetime import datetime, timezone
from typing import Annotated
import hashlib
import secrets
import time

import jwt

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from pydantic_settings import BaseSettings, SettingsConfigDict

from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import get_db
from Server.models.user import User
from Server.models.session import UserSession


class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        extra="ignore"
    )

    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"

    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30


settings = Settings()

password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=1
)

bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:

    try:
        return password_hasher.verify(
            password_hash,
            password
        )
    except (VerificationError, InvalidHashError):
        return False


def create_access_token(user_id: str, session_id: str) -> str:

    now = int(time.time())

    payload = {
        "sub": user_id,
        "sid": session_id,
        "type": "access",
        "iss": "VCCChat",
        "aud": "VCCChat",
        "iat": now,
        "exp": now + settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    }

    return jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM
    )


def create_refresh_token() -> str:
    return secrets.token_urlsafe(64)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def unauthorized():

    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication",
        headers={"WWW-Authenticate": "Bearer"}
    )


def decode_access_token(token: str) -> dict:

    try:

        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            issuer="VCCChat",
            audience="VCCChat",
            options={
                "require": ["sub", "sid", "exp", "iat", "type"]
            }
        )

        if payload["type"] != "access":
            raise unauthorized()

        if not isinstance(payload["sid"], str):
            raise unauthorized()

        if not isinstance(payload["sub"], str):
            raise unauthorized()

        return payload

    except jwt.InvalidTokenError:
        raise unauthorized()


async def authenticate_access_token(
    token: str,
    db: AsyncSession
) -> UserSession:

    payload = decode_access_token(token)

    session = await db.get(
        UserSession,
        payload["sid"]
    )

    if (
        session is None
        or session.user_id != payload["sub"]
        or session.revoked_at is not None
        or session.expires_at <= int(time.time())
    ):
        raise unauthorized()

    user = await db.get(
        User,
        session.user_id
    )

    if user is None or not user.is_active:
        raise unauthorized()

    return session


async def get_current_session(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme)
    ],
    db: AsyncSession = Depends(get_db)
) -> UserSession:

    if credentials is None:
        raise unauthorized()

    return await authenticate_access_token(
        credentials.credentials,
        db
    )


async def get_current_user(
    session: UserSession = Depends(get_current_session),
    db: AsyncSession = Depends(get_db)
) -> User:

    return await db.get(User, session.user_id)
