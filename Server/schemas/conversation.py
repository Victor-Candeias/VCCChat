from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):

    type: Literal["private", "group"]

    name: str | None = Field(
        default=None,
        max_length=100
    )

    member_ids: list[UUID] = Field(
        min_length=1,
        max_length=100
    )


class ConversationResponse(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: str
    type: str
    name: str | None
    created_by: str
    created_at: datetime


class ConversationMemberCreate(BaseModel):

    user_id: UUID


class ConversationMemberResponse(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    user_id: str
    role: str
    joined_at: datetime
