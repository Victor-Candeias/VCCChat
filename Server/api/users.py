from fastapi import APIRouter, Depends, HTTPException, Query

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import get_db
from Server.models.user import User

from Server.schemas.auth import (
    UserResponse,
    UserPublic,
    UserUpdate
)

from Server.security.auth import get_current_user


router = APIRouter(
    prefix="/api/v1/users",
    tags=["Users"]
)


@router.get("/me", response_model=UserResponse)
async def get_me(
    current_user: User = Depends(get_current_user)
):

    return current_user


@router.put("/me", response_model=UserResponse)
async def update_me(
    data: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    display_name = data.display_name.strip()

    if not display_name:
        raise HTTPException(
            status_code=422,
            detail="Display name is required"
        )

    current_user.display_name = display_name

    await db.commit()
    await db.refresh(current_user)

    return current_user


@router.get("", response_model=list[UserPublic])
async def search_users(
    q: str = Query(min_length=2, max_length=50),
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    statement = (
        select(User)
        .where(
            User.is_active.is_(True),
            User.id != current_user.id,
            User.username.contains(
                q.lower(),
                autoescape=True
            )
        )
        .order_by(User.username)
        .limit(limit)
    )

    result = await db.execute(statement)

    return result.scalars().all()
