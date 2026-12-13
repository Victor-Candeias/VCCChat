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
    RestHTTPError,
    RestProtocolError
)
from Client.rest import SyncCursorError

from Client.sync_models import (
    SyncChangesPage,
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


@dataclass(frozen=True, slots=True)
class ReconciledPage:
    """Resolved incremental page awaiting atomic persistence."""

    next_cursor: str = field(repr=False)

    has_more: bool

    snapshots: list[dict] = field(repr=False)

    removed_conversation_ids: list[str] = field(
        repr=False
    )


class SyncStateError(RuntimeError):
    """The local synchronization state cannot be used."""


class SyncPageLimitError(SyncStateError):
    """The incremental page budget was exhausted."""


@dataclass(frozen=True, slots=True)
class IncrementalPageResult:
    """One successfully persisted incremental page."""

    checkpoint: SyncCheckpoint = field(repr=False)

    has_more: bool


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


    async def get_changes(
        self,
        *,
        access_token: str,
        cursor: str
    ) -> SyncChangesPage:
        """Retrieve one validated incremental changes page."""

        if (
            not isinstance(access_token, str)
            or not access_token
        ):

            raise ValueError(
                "Access token required"
            )

        try:

            cursor = parse_checkpoint({
                "cursor": cursor
            })

        except RestProtocolError:

            raise ValueError(
                "Invalid incremental synchronization cursor"
            ) from None

        limit = self._rest.config.page_size

        response = await self._rest.get(
            "/sync/changes",
            access_token=access_token,
            params={
                "cursor": cursor,
                "limit": limit
            }
        )

        return SyncChangesPage.from_response(
            response,
            limit=limit
        )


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


    async def get_conversation(
        self,
        *,
        conversation_id: str,
        access_token: str
    ) -> dict:
        """Retrieve the current authorized conversation."""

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

        response = await self._rest.get(
            f"/conversations/{normalized_id}",
            access_token=access_token
        )

        conversation = parse_conversation(
            response
        )

        if conversation["id"] != normalized_id:

            raise RestProtocolError(
                "Conversation response ID mismatch"
            )

        return conversation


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


    async def collect_conversation_snapshot(
        self,
        *,
        conversation_id: str,
        access_token: str
    ) -> dict | None:
        """Collect the current authorized conversation snapshot.

        Return None when the conversation is no longer
        accessible. Never return partially collected data.
        """

        try:

            conversation = await self.get_conversation(
                conversation_id=conversation_id,
                access_token=access_token
            )

            messages = await self.list_messages(
                conversation_id=conversation["id"],
                access_token=access_token
            )

        except RestHTTPError as error:

            if error.status_code == 404:

                return None

            raise

        seen_status_ids = set()

        for item in messages:

            for status in item["statuses"]:

                status_id = status["id"]

                if status_id in seen_status_ids:

                    raise RestProtocolError(
                        "Duplicate status ID in conversation snapshot"
                    )

                seen_status_ids.add(status_id)

        return {
            "conversation": conversation,
            "messages": messages
        }


    async def reconcile_page(
        self,
        *,
        page: SyncChangesPage,
        access_token: str
    ) -> ReconciledPage:
        """Resolve affected conversations without modifying storage."""

        if not isinstance(page, SyncChangesPage):

            raise TypeError(
                "Validated incremental page required"
            )

        if (
            not isinstance(access_token, str)
            or not access_token
        ):

            raise ValueError(
                "Access token required"
            )

        snapshots = []

        removed_conversation_ids = []

        seen_message_ids = set()

        seen_status_ids = set()

        for conversation_id in affected_conversation_ids(page):

            snapshot = await self.collect_conversation_snapshot(
                conversation_id=conversation_id,
                access_token=access_token
            )

            if snapshot is None:

                removed_conversation_ids.append(
                    conversation_id
                )

                continue

            for item in snapshot["messages"]:

                message_id = item["message"]["id"]

                if message_id in seen_message_ids:

                    raise RestProtocolError(
                        "Duplicate message ID in reconciled page"
                    )

                seen_message_ids.add(message_id)

                for status in item["statuses"]:

                    status_id = status["id"]

                    if status_id in seen_status_ids:

                        raise RestProtocolError(
                            "Duplicate status ID in reconciled page"
                        )

                    seen_status_ids.add(status_id)

            snapshots.append(snapshot)

        return ReconciledPage(
            next_cursor=page.next_cursor,
            has_more=page.has_more,
            snapshots=snapshots,
            removed_conversation_ids=removed_conversation_ids
        )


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


def affected_conversation_ids(
    page: SyncChangesPage
) -> tuple[str, ...]:
    """Return unique affected conversation IDs in event order.

    Events remain unchanged. Current authorization must be
    resolved through REST before persisting conversation data.
    """

    if not isinstance(page, SyncChangesPage):

        raise TypeError(
            "Validated incremental page required"
        )

    return tuple(
        dict.fromkeys(
            change.conversation_id
            for change in page.items
        )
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

        self._on_cursor_rejected = None

    async def full_sync(self) -> SyncCheckpoint:
        """Collect and atomically persist a full account snapshot."""

        return await self._full_sync(
            only_if_missing=False
        )

    async def initialize_if_missing(self) -> SyncCheckpoint:
        """Initialize an account only when its cursor is absent."""

        return await self._full_sync(
            only_if_missing=True
        )

    async def _full_sync(
        self,
        *,
        only_if_missing: bool
    ) -> SyncCheckpoint:
        """Check and synchronize inside one authenticated scope."""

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

            if only_if_missing and expected.cursor is not None:

                if session.tokens.is_expired():

                    raise AuthStateError(
                        "Session expired during initialization"
                    )

                return expected

            return await self._replace_full_snapshot(
                session,
                storage,
                expected
            )

    async def _replace_full_snapshot(
        self,
        session,
        storage,
        expected: SyncCheckpoint
    ) -> SyncCheckpoint:
        """Replace a snapshot inside an existing session scope."""

        account_id = session.account_id

        if expected.account_id != account_id:
            raise AuthStateError(
                "Synchronization checkpoint account mismatch"
            )

        if session.tokens.is_expired():
            raise AuthStateError(
                "Session expired before synchronization"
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

    async def incremental_sync(
        self,
        *,
        max_pages: int = 1000
    ) -> SyncCheckpoint:
        """Recover incremental pages until the feed is exhausted.

        Each page is committed independently. Failures preserve
        the last successfully committed checkpoint.
        """

        if type(max_pages) is not int or max_pages < 1:

            raise ValueError(
                "Invalid incremental synchronization page limit"
            )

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

            if expected.cursor is None:

                raise SyncStateError(
                    "Initial synchronization required"
                )

            seen_cursors = {
                expected.cursor
            }

            recovery_attempted = False

            for _ in range(max_pages):

                while True:

                    try:

                        result = await self._sync_incremental_page(
                            session,
                            storage,
                            expected,
                            seen_cursors=seen_cursors
                        )

                    except SyncCursorError:

                        if self._on_cursor_rejected is not None:
                            self._on_cursor_rejected()

                        if recovery_attempted:
                            raise

                        recovery_attempted = True

                        # Preserve the old cache until a complete
                        # replacement is available and validated.
                        expected = await self._replace_full_snapshot(
                            session,
                            storage,
                            expected
                        )

                        seen_cursors = {expected.cursor}

                        continue

                    break


                expected = result.checkpoint

                seen_cursors.add(
                    expected.cursor
                )

                if not result.has_more:

                    return expected

            raise SyncPageLimitError(
                "Incremental synchronization page limit reached"
            )


    async def incremental_sync_page(
        self
    ) -> IncrementalPageResult:
        """Synchronize and atomically persist one changes page."""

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

            return await self._sync_incremental_page(
                session,
                storage,
                expected
            )

    async def _sync_incremental_page(
        self,
        session,
        storage,
        expected: SyncCheckpoint,
        *,
        seen_cursors: set[str] | None = None
    ) -> IncrementalPageResult:
        """Process one page inside the authenticated session scope."""

        account_id = session.account_id

        if expected.account_id != account_id:

            raise AuthStateError(
                "Synchronization checkpoint account mismatch"
            )

        if expected.cursor is None:

            raise SyncStateError(
                "Initial synchronization required"
            )

        if session.tokens.is_expired():

            raise AuthStateError(
                "Session expired before synchronization"
            )

        page = await self._sync.get_changes(
            access_token=session.tokens.access_token,
            cursor=expected.cursor
        )

        # A nonempty page must not return the exact input cursor.
        # Different opaque cursors do not prove logical progress.

        if (
            page.items
            and page.next_cursor == expected.cursor
        ):

            raise RestProtocolError(
                "Nonempty incremental page repeated its input cursor"
            )

        # Reject exact cursor cycles before modifying local storage.
        # An empty final page may repeat its immediate input cursor.

        if (
            seen_cursors is not None
            and page.next_cursor != expected.cursor
            and page.next_cursor in seen_cursors
        ):

            raise RestProtocolError(
                "Incremental synchronization cursor cycle detected"
            )

        result = await self._sync.reconcile_page(
            page=page,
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

        checkpoint = await storage.apply_incremental_page(
            account_id,
            expected=expected,
            next_cursor=result.next_cursor,
            snapshots=result.snapshots,
            removed_conversation_ids=(
                result.removed_conversation_ids
            )
        )

        return IncrementalPageResult(
            checkpoint=checkpoint,
            has_more=result.has_more
        )
