from fastapi import (
    APIRouter,
    Depends,
    Response
)

from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import get_db
from Server.models.user import User
from Server.security.auth import get_current_user

from Server.schemas.message import (
    MessageCreate,
    MessageResponse
)

from Server.services.message import (
    send_message
)


router = APIRouter(
    prefix="/api/v1",
    tags=["Messages"]
)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageResponse,
    status_code=201,
    responses={
        200: {
            "model": MessageResponse,
            "description": "Existing message"
        },
        409: {
            "description": "Client message ID conflict"
        }
    }
)
async def create_message(
    conversation_id: str,
    data: MessageCreate,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    message, created = await send_message(
        db,
        conversation_id,
        current_user.id,
        data
    )

    if not created:
        response.status_code = 200

    return message


from fastapi import Query

from Server.schemas.message import (
    MessagePageResponse
)

from Server.services.message import (
    get_message,
    list_messages
)


@router.get(
    "/messages/{message_id}",
    response_model=MessageResponse
)
async def read_message(
    message_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    return await get_message(
        db,
        message_id,
        current_user.id
    )


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=MessagePageResponse
)
async def read_messages(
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

    current_user: User = Depends(get_current_user),

    db: AsyncSession = Depends(get_db)
):

    return await list_messages(
        db,
        conversation_id,
        current_user.id,
        limit,
        cursor
    )


from Server.schemas.message import (
    MessageStatusResponse
)

from Server.services.message import (
    mark_message_delivered,
    mark_message_read,
    get_message_statuses
)


@router.post(
    "/messages/{message_id}/delivered",
    response_model=MessageStatusResponse
)
async def confirm_message_delivery(
    message_id: str,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await mark_message_delivered(
        db,
        message_id,
        current_user.id
    )


@router.post(
    "/messages/{message_id}/read",
    response_model=MessageStatusResponse
)
async def confirm_message_read(
    message_id: str,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await mark_message_read(
        db,
        message_id,
        current_user.id
    )


@router.get(
    "/messages/{message_id}/status",
    response_model=list[MessageStatusResponse]
)
async def read_message_status(
    message_id: str,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await get_message_statuses(
        db,
        message_id,
        current_user.id
    )


from Server.schemas.message import (
    MessageStatusResponse
)

from Server.services.message import (
    mark_message_delivered,
    mark_message_read,
    get_message_statuses
)


@router.post(
    "/messages/{message_id}/delivered",
    response_model=MessageStatusResponse
)
async def confirm_message_delivery(
    message_id: str,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await mark_message_delivered(
        db,
        message_id,
        current_user.id
    )


@router.post(
    "/messages/{message_id}/read",
    response_model=MessageStatusResponse
)
async def confirm_message_read(
    message_id: str,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await mark_message_read(
        db,
        message_id,
        current_user.id
    )


@router.get(
    "/messages/{message_id}/status",
    response_model=list[MessageStatusResponse]
)
async def read_message_status(
    message_id: str,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await get_message_statuses(
        db,
        message_id,
        current_user.id
    )


from Server.services.message import (
    delete_message
)


@router.delete(
    "/messages/{message_id}",
    response_model=MessageResponse
)
async def remove_message(
    message_id: str,

    current_user: User = Depends(
        get_current_user
    ),

    db: AsyncSession = Depends(get_db)
):

    return await delete_message(
        db,
        message_id,
        current_user.id
    )
