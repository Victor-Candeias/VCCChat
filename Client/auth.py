import asyncio

from contextlib import asynccontextmanager
import math
import re
import time

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from Client.storage import LocalStorage

from Client.rest import (
    RestClient,
    RestError,
    RestProtocolError
)


ACCESS_TOKEN_PATTERN = re.compile(
    r"[A-Za-z0-9._~-]+"
)


@dataclass(frozen=True, slots=True)
class SessionTokens:

    access_token: str = field(repr=False)

    refresh_token: str = field(repr=False)

    token_type: str

    expires_in: int

    expires_at: float

    @classmethod
    def from_response(
        cls,
        payload: dict,
        *,
        request_started_at: float
    ):

        if not isinstance(payload, dict):

            raise RestProtocolError(
                "Invalid authentication response"
            )

        access_token = payload.get(
            "access_token"
        )

        refresh_token = payload.get(
            "refresh_token"
        )

        token_type = payload.get(
            "token_type"
        )

        expires_in = payload.get(
            "expires_in"
        )

        if (
            not isinstance(access_token, str)
            or ACCESS_TOKEN_PATTERN.fullmatch(
                access_token
            ) is None
        ):

            raise RestProtocolError(
                "Invalid access token response"
            )

        if (
            not isinstance(refresh_token, str)
            or not 32 <= len(refresh_token) <= 512
        ):

            raise RestProtocolError(
                "Invalid refresh token response"
            )

        if token_type != "bearer":

            raise RestProtocolError(
                "Unsupported authentication token type"
            )

        if (
            type(expires_in) is not int
            or expires_in <= 0
        ):

            raise RestProtocolError(
                "Invalid token expiration"
            )

        if (
            isinstance(request_started_at, bool)
            or not isinstance(
                request_started_at,
                (int, float)
            )
        ):

            raise ValueError(
                "Invalid monotonic timestamp"
            )

        try:

            expires_at = float(
                request_started_at + expires_in
            )

        except (OverflowError, ValueError):

            raise RestProtocolError(
                "Invalid token expiration"
            ) from None

        if (
            not math.isfinite(expires_at)
            or expires_at <= request_started_at
        ):

            raise RestProtocolError(
                "Invalid token expiration"
            )

        return cls(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type=token_type,
            expires_in=expires_in,
            expires_at=expires_at
        )

    def is_expired(
        self,
        *,
        now: float | None = None
    ) -> bool:

        if now is None:

            now = time.monotonic()

        return now >= self.expires_at


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:

    id: str

    username: str

    email: str = field(repr=False)

    display_name: str

    is_active: bool

    created_at: datetime

    @classmethod
    def from_response(
        cls,
        payload: dict
    ):

        if not isinstance(payload, dict):

            raise RestProtocolError(
                "Invalid authenticated user response"
            )

        user_id = payload.get("id")

        username = payload.get("username")

        email = payload.get("email")

        display_name = payload.get(
            "display_name"
        )

        is_active = payload.get(
            "is_active"
        )

        created_at = payload.get(
            "created_at"
        )

        if not isinstance(user_id, str):

            raise RestProtocolError(
                "Invalid authenticated user identity"
            )

        try:

            user_id = str(UUID(user_id))

        except (ValueError, AttributeError):

            raise RestProtocolError(
                "Invalid authenticated user identity"
            ) from None

        if (
            not isinstance(username, str)
            or not username.strip()
            or len(username) > 50
        ):

            raise RestProtocolError(
                "Invalid authenticated username"
            )

        if (
            not isinstance(email, str)
            or not email.strip()
        ):

            raise RestProtocolError(
                "Invalid authenticated user email"
            )

        if (
            not isinstance(display_name, str)
            or not display_name.strip()
            or len(display_name) > 100
        ):

            raise RestProtocolError(
                "Invalid authenticated display name"
            )

        if is_active is not True:

            raise RestProtocolError(
                "Authenticated user is not active"
            )

        if (
            not isinstance(created_at, str)
            or "T" not in created_at
        ):

            raise RestProtocolError(
                "Invalid user creation timestamp"
            )

        try:

            created_at = datetime.fromisoformat(
                created_at
            )

        except ValueError:

            raise RestProtocolError(
                "Invalid user creation timestamp"
            ) from None

        return cls(
            id=user_id,
            username=username,
            email=email,
            display_name=display_name,
            is_active=is_active,
            created_at=created_at
        )


@dataclass(frozen=True, slots=True)
class AuthSession:

    server_url: str

    user: AuthenticatedUser = field(
        repr=False
    )

    tokens: SessionTokens = field(
        repr=False
    )

    account_id: int | None = None


class AuthStateError(RuntimeError):
    """Invalid authentication state."""


class AuthClient:

    def __init__(
        self,
        rest: RestClient,
        *,
        persist_local_account: bool = False
    ):

        if type(persist_local_account) is not bool:

            raise ValueError(
                "Invalid local account persistence option"
            )

        self._rest = rest

        self._storage = (
            LocalStorage(rest.config)
            if persist_local_account
            else None
        )

        self._session: AuthSession | None = None

        self._lock = asyncio.Lock()

    @property
    def session(self) -> AuthSession | None:

        return self._session

    @property
    def is_authenticated(self) -> bool:

        session = self._session

        return (
            session is not None
            and not session.tokens.is_expired()
        )

    @staticmethod
    def _validate_credentials(
        username: str,
        password: str
    ):

        if (
            not isinstance(username, str)
            or not username.strip()
            or len(username) > 50
        ):

            raise ValueError(
                "Invalid username"
            )

        if (
            not isinstance(password, str)
            or not 1 <= len(password) <= 128
        ):

            raise ValueError(
                "Invalid password"
            )

    async def _revoke(
        self,
        access_token: str
    ):

        response = await self._rest.post(
            "/auth/logout",
            payload={},
            access_token=access_token
        )

        if response.get("status") != "logged_out":

            raise RestProtocolError(
                "Invalid logout response"
            )

    async def login(
        self,
        username: str,
        password: str
    ) -> AuthSession:

        self._validate_credentials(
            username,
            password
        )

        async with self._lock:

            if self._session is not None:

                raise AuthStateError(
                    "An authentication session already exists"
                )

            request_started_at = time.monotonic()

            response = await self._rest.post(
                "/auth/login",
                payload={
                    "username": username,
                    "password": password
                }
            )

            cleanup_access_token = response.get(
                "access_token"
            )

            try:

                tokens = SessionTokens.from_response(
                    response,
                    request_started_at=request_started_at
                )

                if tokens.is_expired():

                    raise RestProtocolError(
                        "Access token already expired"
                    )

                response = await self._rest.get(
                    "/users/me",
                    access_token=tokens.access_token
                )

                user = AuthenticatedUser.from_response(
                    response
                )

                if user.username != username.lower():

                    raise RestProtocolError(
                        "Authenticated identity mismatch"
                    )

                if tokens.is_expired():

                    raise RestProtocolError(
                        "Access token expired during login"
                    )

                account_id = None

                if self._storage is not None:

                    await self._storage.initialize()

                    account_id = (
                        await self._storage.get_or_create_account(
                            user.id
                        )
                    )

                    if tokens.is_expired():

                        raise RestProtocolError(
                            "Access token expired during account binding"
                        )

                session = AuthSession(
                    server_url=self._rest.config.base_url,
                    user=user,
                    tokens=tokens,
                    account_id=account_id
                )

            except (Exception, asyncio.CancelledError):

                # The server may already have created a
                # session. Attempt to revoke it without
                # publishing an invalid local session.

                if (
                    isinstance(cleanup_access_token, str)
                    and ACCESS_TOKEN_PATTERN.fullmatch(
                        cleanup_access_token
                    ) is not None
                ):

                    try:

                        await self._revoke(
                            cleanup_access_token
                        )

                    except RestError:

                        # Preserve the original authentication
                        # failure if remote revocation fails.
                        pass

                raise

            self._session = session

            return session

    async def logout(self) -> bool:

        async with self._lock:

            session = self._session

            if session is None:

                return False

            # Always clear local authentication before
            # attempting remote session revocation.

            self._session = None

            await self._revoke(
                session.tokens.access_token
            )

            return True


    @asynccontextmanager
    async def local_session(
        self,
        *,
        rest: RestClient
    ):
        """Hold an authenticated local session during an operation.

        Bind the operation to the session present before
        waiting for the authentication lock.

        The caller must not invoke login or logout while
        holding this non-reentrant session scope.
        """

        if rest is not self._rest:

            raise AuthStateError(
                "Authentication transport mismatch"
            )

        requested_session = self._session

        async with self._lock:

            session = self._session

            if session is not requested_session:

                raise AuthStateError(
                    "Authentication session changed while waiting"
                )

            if (
                session is None
                or session.tokens.is_expired()
            ):

                raise AuthStateError(
                    "Valid authenticated session required"
                )

            if (
                self._storage is None
                or session.account_id is None
            ):

                raise AuthStateError(
                    "Authenticated local account required"
                )

            if session.server_url != rest.config.base_url:

                raise AuthStateError(
                    "Authentication server mismatch"
                )

            yield session, self._storage
