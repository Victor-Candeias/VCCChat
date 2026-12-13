from uuid import uuid4

from fastapi import (
    APIRouter, Depends, HTTPException, Query
)

from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from Server.database.connection import get_db

from Server.models.user import User
from Server.models.conversation import Conversation
from Server.models.conversation_member import ConversationMember

from Server.schemas.conversation import (
    ConversationCreate,
    ConversationResponse,
    ConversationMemberCreate,
    ConversationMemberResponse
)

from Server.security.auth import get_current_user

from Server.services.sync_changes import (
    record_sync_changes,
    record_conversation_sync_change,
    acquire_sync_write_lock
)

from Server.services.conversation import (
    require_membership,
    require_conversation,
    require_group_admin
)


router = APIRouter(
    prefix="/api/v1/conversations",
    tags=["Conversations"]
)


@router.post(
    "",
    response_model=ConversationResponse,
    status_code=201
)
async def create_conversation(
    data: ConversationCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    current_user_id = current_user.id

    member_ids = set(
        str(member_id)
        for member_id in data.member_ids
    )

    member_ids.discard(current_user_id)

    if not member_ids:
        raise HTTPException(
            status_code=400,
            detail="At least one other member is required"
        )

    private_key = None
    name = None

    if data.type == "private":

        if len(member_ids) != 1:
            raise HTTPException(
                status_code=400,
                detail="Private conversations require exactly two users"
            )

        private_key = ":".join(
            sorted(member_ids | {current_user_id})
        )

        result = await db.execute(
            select(Conversation).where(
                Conversation.private_key == private_key
            )
        )

        existing = result.scalar_one_or_none()

        if existing is not None:

            await require_membership(
                db,
                existing.id,
                current_user_id
            )

            return existing

    else:

        name = (data.name or "").strip()

        if not name:
            raise HTTPException(
                status_code=422,
                detail="Group name is required"
            )

    result = await db.execute(
        select(User.id).where(
            User.id.in_(member_ids),
            User.is_active.is_(True)
        )
    )

    valid_ids = set(result.scalars().all())

    if valid_ids != member_ids:
        raise HTTPException(
            status_code=400,
            detail="One or more users are invalid or inactive"
        )

    conversation = Conversation(
        id=str(uuid4()),
        type=data.type,
        name=name,
        created_by=current_user_id,
        private_key=private_key
    )

    db.add(conversation)

    try:

        await db.flush()

        db.add(
            ConversationMember(
                conversation_id=conversation.id,
                user_id=current_user_id,
                role="owner" if data.type == "group" else "member"
            )
        )

        for member_id in member_ids:

            db.add(
                ConversationMember(
                    conversation_id=conversation.id,
                    user_id=member_id,
                    role="member"
                )
            )

        await record_sync_changes(
            db=db,
            event_type="conversation.created",
            conversation_id=conversation.id,
            recipient_ids=member_ids | {current_user_id},
            subject_user_id=current_user_id
        )

        await db.commit()

    except IntegrityError:

        await db.rollback()

        if private_key is not None:

            result = await db.execute(
                select(Conversation).where(
                    Conversation.private_key == private_key
                )
            )

            existing = result.scalar_one_or_none()

            if existing is not None:

                await require_membership(
                    db,
                    existing.id,
                    current_user_id
                )

                return existing

        raise HTTPException(
            status_code=409,
            detail="Conversation creation conflict"
        )

    await db.refresh(conversation)

    return conversation


@router.get(
    "",
    response_model=list[ConversationResponse]
)
async def list_conversations(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    statement = (
        select(Conversation)
        .join(
            ConversationMember,
            ConversationMember.conversation_id == Conversation.id
        )
        .where(
            ConversationMember.user_id == current_user.id
        )
        .order_by(
            Conversation.created_at.desc(),
            Conversation.id
        )
        .offset(offset)
        .limit(limit)
    )

    result = await db.execute(statement)

    return result.scalars().all()


@router.get(
    "/{conversation_id}",
    response_model=ConversationResponse
)
async def get_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    return await require_conversation(
        db,
        conversation_id,
        current_user.id
    )


@router.get(
    "/{conversation_id}/members",
    response_model=list[ConversationMemberResponse]
)
async def list_members(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    await require_membership(
        db,
        conversation_id,
        current_user.id
    )

    result = await db.execute(
        select(ConversationMember)
        .where(
            ConversationMember.conversation_id == conversation_id
        )
        .order_by(ConversationMember.joined_at)
    )

    return result.scalars().all()


@router.post(
    "/{conversation_id}/members",
    response_model=ConversationMemberResponse,
    status_code=201
)
async def add_member(
    conversation_id: str,
    data: ConversationMemberCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    await acquire_sync_write_lock(db)

    await require_group_admin(
        db,
        conversation_id,
        current_user.id
    )

    user_id = str(data.user_id)

    user = await db.get(User, user_id)

    if user is None or not user.is_active:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    result = await db.execute(
        select(ConversationMember).where(
            ConversationMember.conversation_id == conversation_id,
            ConversationMember.user_id == user_id
        )
    )

    if result.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=409,
            detail="User is already a member"
        )

    member = ConversationMember(
        conversation_id=conversation_id,
        user_id=user_id,
        role="member"
    )

    db.add(member)

    try:

        await db.flush()

        await record_conversation_sync_change(
            db=db,
            event_type="conversation.member_added",
            conversation_id=conversation_id,
            subject_user_id=user_id
        )

        await db.commit()

    except IntegrityError:
        await db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Membership conflict"
        )

    await db.refresh(member)

    return member


@router.delete(
    "/{conversation_id}/members/{user_id}"
)
async def remove_member(
    conversation_id: str,
    user_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):

    await acquire_sync_write_lock(db)

    _, current_member = await require_group_admin(
        db,
        conversation_id,
        current_user.id
    )

    result = await db.execute(
        select(ConversationMember).where(
            ConversationMember.conversation_id == conversation_id,
            ConversationMember.user_id == user_id
        )
    )

    member = result.scalar_one_or_none()

    if member is None:
        raise HTTPException(
            status_code=404,
            detail="Member not found"
        )

    if member.role == "owner":
        raise HTTPException(
            status_code=403,
            detail="Group owner cannot be removed"
        )

    if (
        current_member.role == "admin"
        and member.role == "admin"
    ):
        raise HTTPException(
            status_code=403,
            detail="Admins cannot remove other admins"
        )

    statement = (
        delete(ConversationMember)
        .where(
            ConversationMember.id == member.id
        )
        .returning(ConversationMember.id)
    )

    result = await db.execute(statement)

    removed_id = result.scalar_one_or_none()

    if removed_id is None:

        await db.rollback()

        raise HTTPException(
            status_code=404,
            detail="Member not found"
        )

    await record_conversation_sync_change(
        db=db,
        event_type="conversation.member_removed",
        conversation_id=conversation_id,
        additional_recipient_ids=[user_id],
        subject_user_id=user_id
    )

    await db.commit()

    return {
        "status": "removed",
        "user_id": user_id
    }
