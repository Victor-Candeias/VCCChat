from fastapi import HTTPException

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from Server.models.conversation import Conversation
from Server.models.conversation_member import ConversationMember


async def require_membership(
    db: AsyncSession,
    conversation_id: str,
    user_id: str
) -> ConversationMember:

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
            detail="Conversation not found"
        )

    return member


async def require_conversation(
    db: AsyncSession,
    conversation_id: str,
    user_id: str
) -> Conversation:

    await require_membership(
        db,
        conversation_id,
        user_id
    )

    conversation = await db.get(
        Conversation,
        conversation_id
    )

    if conversation is None:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found"
        )

    return conversation


async def require_group_admin(
    db: AsyncSession,
    conversation_id: str,
    user_id: str
):

    conversation = await require_conversation(
        db,
        conversation_id,
        user_id
    )

    if conversation.type != "group":
        raise HTTPException(
            status_code=400,
            detail="Private conversation members cannot be changed"
        )

    member = await require_membership(
        db,
        conversation_id,
        user_id
    )

    if member.role not in ("owner", "admin"):
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions"
        )

    return conversation, member
