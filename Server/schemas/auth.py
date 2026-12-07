from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserRegister(BaseModel):

    username: str = Field(
        min_length=3,
        max_length=50,
        pattern=r"^[a-zA-Z0-9._-]+$"
    )

    email: EmailStr

    password: str = Field(
        min_length=12,
        max_length=128
    )

    display_name: str = Field(
        min_length=1,
        max_length=100
    )


class UserLogin(BaseModel):

    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):

    refresh_token: str = Field(
        min_length=32,
        max_length=512
    )


class TokenResponse(BaseModel):

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class UserResponse(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    email: EmailStr
    display_name: str
    is_active: bool
    created_at: datetime


class UserPublic(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    display_name: str


class UserUpdate(BaseModel):

    display_name: str = Field(
        min_length=1,
        max_length=100
    )
