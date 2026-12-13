from fastapi import (
    APIRouter,
    HTTPException,
    Response,
    Depends,
    Query
)

from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import get_db
from Server.models.user import User
from Server.models.sync_state import SyncState
from Server.security.auth import get_current_user
from Server.security.sync_cursor import encode_sync_cursor

from Server.schemas.sync import (
    SyncCheckpointResponse,
    SyncChangesResponse,
    SyncConversationPage,
    SyncMessagePage
)

from Server.services.sync import (
    sync_conversations,
    sync_messages
)


from Server.services.sync_feed import (
    get_incremental_changes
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


@router.get(
    "/checkpoint",
    response_model=SyncCheckpointResponse
)
async def get_sync_checkpoint(

    response: Response,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    state = await db.get(
        SyncState,
        1
    )

    if state is None:

        raise HTTPException(
            status_code=500,
            detail="Synchronization state unavailable"
        )

    cursor = encode_sync_cursor(
        current_user.id,
        state.last_sequence_id,
        generation_id=state.generation_id
    )

    response.headers["Cache-Control"] = "no-store"

    return SyncCheckpointResponse(
        cursor=cursor
    )


@router.get(
    "/changes",
    response_model=SyncChangesResponse
)
async def synchronize_changes(

    response: Response,

    cursor: str = Query(...),

    limit: int = Query(
        default=50,
        ge=1,
        le=100
    ),

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    result = await get_incremental_changes(
        db,
        current_user.id,
        cursor,
        limit
    )

    response.headers["Cache-Control"] = "no-store"

    return result
