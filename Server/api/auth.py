import time
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from Server.database.connection import get_db

from Server.models.user import User
from Server.models.session import UserSession

from Server.schemas.auth import (
    UserRegister,
    UserLogin,
    UserResponse,
    TokenResponse,
    RefreshRequest
)

from Server.security.auth import (
    settings,
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    hash_refresh_token,
    get_current_session,
    unauthorized
)


router = APIRouter(
    prefix="/api/v1/auth",
    tags=["Authentication"]
)


def token_response(user_id, session_id, refresh_token):

    return TokenResponse(
        access_token=create_access_token(
            user_id,
            session_id
        ),
        refresh_token=refresh_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    )


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=201
)
async def register(
    data: UserRegister,
    db: AsyncSession = Depends(get_db)
):

    username = data.username.lower()
    email = str(data.email).lower()
    display_name = data.display_name.strip()

    if not display_name:
        raise HTTPException(
            status_code=422,
            detail="Display name is required"
        )

    result = await db.execute(
        select(User).where(
            or_(
                User.username == username,
                User.email == email
            )
        )
    )

    if result.scalars().first() is not None:
        raise HTTPException(
            status_code=409,
            detail="Username or email already exists"
        )

    password_hash = await run_in_threadpool(
        hash_password,
        data.password
    )

    user = User(
        username=username,
        email=email,
        password_hash=password_hash,
        display_name=display_name,
        is_active=True
    )

    db.add(user)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Username or email already exists"
        )

    await db.refresh(user)

    return user


@router.post("/login", response_model=TokenResponse)
async def login(
    data: UserLogin,
    db: AsyncSession = Depends(get_db)
):

    result = await db.execute(
        select(User).where(
            User.username == data.username.lower()
        )
    )

    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        raise unauthorized()

    valid = await run_in_threadpool(
        verify_password,
        data.password,
        user.password_hash
    )

    if not valid:
        raise unauthorized()

    now = int(time.time())

    refresh_token = create_refresh_token()

    session = UserSession(
        id=str(uuid4()),
        user_id=user.id,
        refresh_token_hash=hash_refresh_token(refresh_token),
        created_at=now,
        expires_at=now + settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    )

    db.add(session)
    await db.commit()

    return token_response(
        user.id,
        session.id,
        refresh_token
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    data: RefreshRequest,
    db: AsyncSession = Depends(get_db)
):

    token_hash = hash_refresh_token(data.refresh_token)

    result = await db.execute(
        select(UserSession).where(
            UserSession.refresh_token_hash == token_hash
        )
    )

    session = result.scalar_one_or_none()

    now = int(time.time())

    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= now
    ):
        raise unauthorized()

    user = await db.get(User, session.user_id)

    if user is None or not user.is_active:
        raise unauthorized()

    new_refresh_token = create_refresh_token()

    result = await db.execute(
        update(UserSession)
        .where(
            UserSession.id == session.id,
            UserSession.refresh_token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now
        )
        .values(
            refresh_token_hash=hash_refresh_token(
                new_refresh_token
            )
        )
    )

    if result.rowcount != 1:
        await db.rollback()
        raise unauthorized()

    await db.commit()

    return token_response(
        user.id,
        session.id,
        new_refresh_token
    )


@router.post("/logout")
async def logout(
    session: UserSession = Depends(get_current_session),
    db: AsyncSession = Depends(get_db)
):

    session.revoked_at = int(time.time())

    await db.commit()

    return {"status": "logged_out"}
