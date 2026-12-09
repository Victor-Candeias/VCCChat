"""Authenticated REST synchronization operations."""

from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID

from Client.auth import (
    AuthClient,
    AuthStateError
)

from Client.storage import SyncCheckpoint

from Client.rest import (
    RestClient,
    RestProtocolError
)

from Client.sync_models import (
    SyncPage,
    parse_checkpoint,
    parse_conversation,
    parse_message_item
)


@dataclass(frozen=True, slots=True)
class FullSnapshot:
    """Collected REST data awaiting atomic persistence."""

    checkpoint_cursor: str = field(repr=False)

    snapshots: list[dict] = field(repr=False)


class SyncClient:
    """REST synchronization client independent of storage."""

    def __init__(
        self,
        rest: RestClient
    ):

        self._rest = rest

    async def get_checkpoint(
        self,
        *,
        access_token: str
    ) -> str:
        """Retrieve and validate an opaque server checkpoint."""

        if (
            not isinstance(access_token, str)
            or not access_token
        ):

            raise ValueError(
                "Access token required"
            )

        response = await self._rest.get(
            "/sync/checkpoint",
            access_token=access_token
        )

        return parse_checkpoint(response)


    async def list_conversations(
        self,
        *,
        access_token: str
    ) -> list[dict]:
        """Retrieve and validate every conversation page."""

        if (
            not isinstance(access_token, str)
            or not access_token
        ):

            raise ValueError(
                "Access token required"
            )

        limit = self._rest.config.page_size

        conversations = []

        cursor = None

        last_id = None

        while True:

            params = {
                "limit": limit
            }

            if cursor is not None:

                params["cursor"] = cursor

            response = await self._rest.get(
                "/sync/conversations",
                access_token=access_token,
                params=params
            )

            page = SyncPage.from_response(
                response,
                limit=limit
            )

            for raw_item in page.items:

                conversation = parse_conversation(
                    raw_item
                )

                conversation_id = conversation["id"]

                if (
                    last_id is not None
                    and conversation_id <= last_id
                ):

                    raise RestProtocolError(
                        "Conversation pagination did not advance"
                    )

                conversations.append(conversation)

                last_id = conversation_id

            if not page.has_more:

                return conversations

            if len(page.items) != limit:

                raise RestProtocolError(
                    "Incomplete conversation continuation page"
                )

            if page.next_cursor != last_id:

                raise RestProtocolError(
                    "Conversation pagination cursor mismatch"
                )

            cursor = page.next_cursor


    async def list_messages(
        self,
        *,
        conversation_id: str,
        access_token: str
    ) -> list[dict]:
        """Retrieve every message and status page."""

        if (
            not isinstance(access_token, str)
            or not access_token
        ):

            raise ValueError(
                "Access token required"
            )

        if not isinstance(conversation_id, str):

            raise ValueError(
                "Invalid conversation ID"
            )

        try:

            normalized_id = str(UUID(conversation_id))

        except ValueError:

            raise ValueError(
                "Invalid conversation ID"
            ) from None

        if conversation_id.lower() != normalized_id:

            raise ValueError(
                "Invalid conversation ID"
            )

        conversation_id = normalized_id

        path = (
            f"/sync/conversations/"
            f"{conversation_id}/messages"
        )

        limit = self._rest.config.page_size

        messages = []

        seen_message_ids = set()

        cursor = None

        last_key = None

        last_message_id = None

        while True:

            params = {
                "limit": limit
            }

            if cursor is not None:

                params["cursor"] = cursor

            response = await self._rest.get(
                path,
                access_token=access_token,
                params=params
            )

            page = SyncPage.from_response(
                response,
                limit=limit
            )

            for raw_item in page.items:

                item = parse_message_item(
                    raw_item,
                    conversation_id=conversation_id
                )

                message = item["message"]

                message_id = message["id"]

                if message_id in seen_message_ids:

                    raise RestProtocolError(
                        "Duplicate synchronization message ID"
                    )

                try:

                    timestamp = datetime.fromisoformat(
                        message["created_at"]
                    )

                    if timestamp.tzinfo is None:

                        timestamp = timestamp.replace(
                            tzinfo=timezone.utc
                        )

                    else:

                        timestamp = timestamp.astimezone(
                            timezone.utc
                        )

                except (ValueError, OverflowError):

                    raise RestProtocolError(
                        "Invalid message pagination timestamp"
                    ) from None

                key = (
                    timestamp,
                    message_id
                )

                if (
                    last_key is not None
                    and key >= last_key
                ):

                    raise RestProtocolError(
                        "Message pagination did not advance"
                    )

                seen_message_ids.add(message_id)

                messages.append(item)

                last_key = key

                last_message_id = message_id

            if not page.has_more:

                return messages

            if len(page.items) != limit:

                raise RestProtocolError(
                    "Incomplete message continuation page"
                )

            expected_cursor = urlsafe_b64encode(
                last_message_id.encode("ascii")
            ).decode("ascii").rstrip("=")

            if page.next_cursor != expected_cursor:

                raise RestProtocolError(
                    "Message pagination cursor mismatch"
                )

            cursor = page.next_cursor


    async def collect_snapshot(
        self,
        *,
        access_token: str
    ) -> FullSnapshot:
        """Collect a complete REST synchronization snapshot."""

        checkpoint_cursor = await self.get_checkpoint(
            access_token=access_token
        )

        conversations = await self.list_conversations(
            access_token=access_token
        )

        snapshots = []

        seen_message_ids = set()

        seen_status_ids = set()

        for conversation in conversations:

            messages = await self.list_messages(
                conversation_id=conversation["id"],
                access_token=access_token
            )

            for item in messages:

                message_id = item["message"]["id"]

                if message_id in seen_message_ids:

                    raise RestProtocolError(
                        "Duplicate message ID in full snapshot"
                    )

                seen_message_ids.add(message_id)

                for status in item["statuses"]:

                    status_id = status["id"]

                    if status_id in seen_status_ids:

                        raise RestProtocolError(
                            "Duplicate status ID in full snapshot"
                        )

                    seen_status_ids.add(status_id)

            snapshots.append(
                {
                    "conversation": conversation,
                    "messages": messages
                }
            )

        return FullSnapshot(
            checkpoint_cursor=checkpoint_cursor,
            snapshots=snapshots
        )


class SyncEngine:
    """Coordinate authenticated synchronization and local storage."""

    def __init__(
        self,
        rest: RestClient,
        auth: AuthClient
    ):

        self._rest = rest

        self._auth = auth

        self._sync = SyncClient(rest)

    async def full_sync(self) -> SyncCheckpoint:
        """Collect and atomically persist a full account snapshot."""

        async with self._auth.local_session(
            rest=self._rest
        ) as (session, storage):

            account_id = session.account_id

            if (
                await storage.get_account_id(
                    session.user.id
                )
                != account_id
            ):

                raise AuthStateError(
                    "Authenticated local account mismatch"
                )

            expected = await storage.get_checkpoint(
                account_id
            )

            snapshot = await self._sync.collect_snapshot(
                access_token=session.tokens.access_token
            )

            if (
                await storage.get_account_id(
                    session.user.id
                )
                != account_id
            ):

                raise AuthStateError(
                    "Authenticated local account changed"
                )

            if session.tokens.is_expired():

                raise AuthStateError(
                    "Session expired during synchronization"
                )

            return await storage.apply_full_snapshot(
                account_id,
                expected=expected,
                checkpoint_cursor=snapshot.checkpoint_cursor,
                snapshots=snapshot.snapshots
            )
