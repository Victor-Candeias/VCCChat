from fastapi import (
    APIRouter,
    Depends,
    Query
)

from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import get_db
from Server.models.user import User
from Server.security.auth import get_current_user

from Server.schemas.sync import (
    SyncConversationPage,
    SyncMessagePage
)

from Server.services.sync import (
    sync_conversations,
    sync_messages
)


router = APIRouter(
    prefix="/api/v1/sync",
    tags=["Synchronization"]
)


@router.get(
    "/conversations",
    response_model=SyncConversationPage
)
async def synchronize_conversations(

    limit: int = Query(
        default=50,
        ge=1,
        le=100
    ),

    cursor: str | None = Query(
        default=None,
        min_length=1,
        max_length=128
    ),

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await sync_conversations(
        db,
        current_user.id,
        limit,
        cursor
    )


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=SyncMessagePage
)
async def synchronize_messages(

    conversation_id: str,

    limit: int = Query(
        default=50,
        ge=1,
        le=100
    ),

    cursor: str | None = Query(
        default=None,
        min_length=1,
        max_length=128
    ),

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await sync_messages(
        db,
        conversation_id,
        current_user.id,
        limit,
        cursor
    )
