import json
import os

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

import aiosqlite

from Client.config import ClientConfig


APPLICATION_ID = 0x56434348

SCHEMA_VERSION = 2


class StorageError(RuntimeError):
    """Invalid or incompatible client database."""


class CursorConflictError(StorageError):
    """The stored cursor has changed."""


@dataclass(frozen=True, slots=True)
class SyncCheckpoint:

    account_id: int
    cursor: str | None = field(repr=False)
    revision: int


SCHEMA_STATEMENTS = (

    """
    CREATE TABLE local_accounts (
        account_id INTEGER PRIMARY KEY AUTOINCREMENT,
        server_url TEXT NOT NULL,
        user_id TEXT NOT NULL,
        sync_revision INTEGER NOT NULL DEFAULT 0 CHECK (sync_revision >= 0),
        UNIQUE (server_url, user_id)
    )
    """,

    """
    CREATE TABLE local_sync_state (
        account_id INTEGER PRIMARY KEY,
        cursor TEXT,
        FOREIGN KEY (account_id)
            REFERENCES local_accounts (account_id)
            ON DELETE CASCADE
    )
    """,

    """
    CREATE TABLE local_conversations (
        account_id INTEGER NOT NULL,
        conversation_id TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY (account_id, conversation_id),
        FOREIGN KEY (account_id)
            REFERENCES local_accounts (account_id)
            ON DELETE CASCADE
    )
    """,

    """
    CREATE TABLE local_messages (
        account_id INTEGER NOT NULL,
        message_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY (account_id, message_id),
        FOREIGN KEY (account_id, conversation_id)
            REFERENCES local_conversations (
                account_id,
                conversation_id
            )
            ON DELETE CASCADE
    )
    """,

    """
    CREATE TABLE local_message_status (
        account_id INTEGER NOT NULL,
        message_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY (
            account_id,
            message_id,
            user_id
        ),
        FOREIGN KEY (account_id, message_id)
            REFERENCES local_messages (
                account_id,
                message_id
            )
            ON DELETE CASCADE
    )
    """,

    """
    CREATE INDEX ix_local_messages_conversation
        ON local_messages (
            account_id,
            conversation_id
        )
    """
)


EXPECTED_OBJECTS = frozenset({

    ("table", "local_accounts"),

    ("table", "local_sync_state"),

    ("table", "local_conversations"),

    ("table", "local_messages"),

    ("table", "local_message_status"),

    ("index", "ix_local_messages_conversation")
})


class LocalStorage:

    def __init__(self, config: ClientConfig):

        self.server_url = config.base_url

        self.path = Path(
            config.database_path
        ).expanduser().absolute()

    async def _scalar(self, db, statement):

        async with db.execute(statement) as cursor:

            row = await cursor.fetchone()

        if row is None:

            raise StorageError(
                "Missing database metadata"
            )

        return row[0]

    async def _metadata(self, db):

        application_id = await self._scalar(
            db,
            "PRAGMA application_id"
        )

        schema_version = await self._scalar(
            db,
            "PRAGMA user_version"
        )

        async with db.execute(
            """
            SELECT type, name
            FROM sqlite_schema
            WHERE name NOT GLOB 'sqlite_*'
            """
        ) as cursor:

            objects = frozenset(
                await cursor.fetchall()
            )

        return (
            application_id,
            schema_version,
            objects
        )

    def _validate_metadata(self, metadata):

        application_id, schema_version, objects = metadata

        if application_id != APPLICATION_ID:

            raise StorageError(
                "Not a VCCChat client database"
            )

        if schema_version != SCHEMA_VERSION:

            raise StorageError(
                "Unsupported client schema version"
            )

        if objects != EXPECTED_OBJECTS:

            raise StorageError(
                "Unexpected client database schema"
            )

    @staticmethod
    def _is_empty(metadata):

        application_id, schema_version, objects = metadata

        return (
            application_id == 0
            and schema_version == 0
            and not objects
        )

    def _create_file_if_missing(self):

        if not self.path.parent.is_dir():

            raise StorageError(
                "Client database directory does not exist"
            )

        try:

            descriptor = os.open(
                self.path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600
            )

        except FileExistsError:

            if (
                self.path.is_symlink()
                or not self.path.is_file()
            ):

                raise StorageError(
                    "Invalid client database file"
                )

        else:

            os.close(descriptor)

    @asynccontextmanager
    async def _open(self):

        if (
            self.path.is_symlink()
            or not self.path.is_file()
        ):

            raise StorageError(
                "Client database does not exist "
                "or is not a regular file"
            )

        uri = self.path.as_uri() + "?mode=rw"

        async with aiosqlite.connect(
            uri,
            uri=True,
            isolation_level=None,
            timeout=5.0
        ) as db:

            await db.execute(
                "PRAGMA foreign_keys = ON"
            )

            enabled = await self._scalar(
                db,
                "PRAGMA foreign_keys"
            )

            if enabled != 1:

                raise StorageError(
                    "Foreign key enforcement unavailable"
                )

            yield db

    async def initialize(self):

        self._create_file_if_missing()

        async with self._open() as db:

            metadata = await self._metadata(db)

            if not self._is_empty(metadata):

                self._validate_metadata(metadata)

                return

            await db.execute("BEGIN IMMEDIATE")

            try:

                metadata = await self._metadata(db)

                if self._is_empty(metadata):

                    for statement in SCHEMA_STATEMENTS:

                        await db.execute(statement)

                    await db.execute(
                        f"PRAGMA application_id = "
                        f"{APPLICATION_ID}"
                    )

                    await db.execute(
                        f"PRAGMA user_version = "
                        f"{SCHEMA_VERSION}"
                    )

                metadata = await self._metadata(db)

                self._validate_metadata(metadata)

                await db.commit()

            except BaseException:

                await db.rollback()

                raise

    @asynccontextmanager
    async def connection(self):

        async with self._open() as db:

            metadata = await self._metadata(db)

            self._validate_metadata(metadata)

            yield db


    @staticmethod
    def _normalize_user_id(user_id: str) -> str:

        if not isinstance(user_id, str):

            raise ValueError("Invalid user ID")

        try:

            return str(UUID(user_id))

        except ValueError as exc:

            raise ValueError("Invalid user ID") from exc

    async def get_account_id(
        self,
        user_id: str
    ) -> int | None:

        user_id = self._normalize_user_id(user_id)

        async with self.connection() as db:

            async with db.execute(
                '''
                SELECT account_id
                FROM local_accounts
                WHERE server_url = ?
                  AND user_id = ?
                ''',
                (self.server_url, user_id)
            ) as cursor:

                row = await cursor.fetchone()

            if row is None:

                return None

            return int(row[0])

    async def get_or_create_account(
        self,
        user_id: str
    ) -> int:

        user_id = self._normalize_user_id(user_id)

        async with self.connection() as db:

            await db.execute("BEGIN IMMEDIATE")

            try:

                async with db.execute(
                    '''
                    SELECT account_id
                    FROM local_accounts
                    WHERE server_url = ?
                      AND user_id = ?
                    ''',
                    (self.server_url, user_id)
                ) as cursor:

                    row = await cursor.fetchone()

                if row is None:

                    async with db.execute(
                        '''
                        INSERT INTO local_accounts (
                            server_url,
                            user_id
                        )
                        VALUES (?, ?)
                        ''',
                        (self.server_url, user_id)
                    ) as cursor:

                        account_id = cursor.lastrowid

                    if account_id is None:

                        raise StorageError(
                            "Account creation failed"
                        )

                else:

                    account_id = int(row[0])

                await db.execute(
                    '''
                    INSERT INTO local_sync_state (
                        account_id,
                        cursor
                    )
                    VALUES (?, NULL)
                    ON CONFLICT(account_id) DO NOTHING
                    ''',
                    (account_id,)
                )

                await db.commit()

                return account_id

            except BaseException:

                await db.rollback()

                raise

    async def delete_account(
        self,
        user_id: str
    ) -> bool:

        user_id = self._normalize_user_id(user_id)

        async with self.connection() as db:

            async with db.execute(
                '''
                DELETE FROM local_accounts
                WHERE server_url = ?
                  AND user_id = ?
                ''',
                (self.server_url, user_id)
            ) as cursor:

                return cursor.rowcount == 1


    @staticmethod
    def _normalize_entity_id(
        value: str,
        entity: str
    ) -> str:

        if not isinstance(value, str):

            raise ValueError(f"Invalid {entity} ID")

        try:

            return str(UUID(value))

        except ValueError as exc:

            raise ValueError(
                f"Invalid {entity} ID"
            ) from exc

    @staticmethod
    def _validate_account_id(account_id: int):

        if type(account_id) is not int or account_id <= 0:

            raise ValueError("Invalid account ID")

    @asynccontextmanager
    async def _account_connection(
        self,
        account_id: int,
        *,
        write: bool = False
    ):

        self._validate_account_id(account_id)

        async with self.connection() as db:

            await db.execute(
                "BEGIN IMMEDIATE" if write else "BEGIN"
            )

            try:

                async with db.execute(
                    '''
                    SELECT account_id
                    FROM local_accounts
                    WHERE account_id = ?
                      AND server_url = ?
                    ''',
                    (account_id, self.server_url)
                ) as cursor:

                    row = await cursor.fetchone()

                if row is None:

                    raise StorageError(
                        "Unknown local account"
                    )

                yield db

                await db.commit()

            except BaseException:

                await db.rollback()

                raise

    def _prepare_conversation(self, conversation):

        if not isinstance(conversation, dict):

            raise ValueError(
                "Invalid conversation payload"
            )

        conversation_id = self._normalize_entity_id(
            conversation.get("id"),
            "conversation"
        )

        payload = dict(conversation)

        payload["id"] = conversation_id

        try:

            serialized = json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":")
            )

        except (TypeError, ValueError) as exc:

            raise ValueError(
                "Invalid conversation payload"
            ) from exc

        return conversation_id, serialized

    async def _upsert_conversation_on_connection(
        self,
        db,
        account_id: int,
        conversation_id: str,
        payload: str
    ):

        await db.execute(
            '''
            INSERT INTO local_conversations (
                account_id,
                conversation_id,
                payload
            )
            VALUES (?, ?, ?)
            ON CONFLICT (
                account_id,
                conversation_id
            )
            DO UPDATE SET
                payload = excluded.payload
            ''',
            (
                account_id,
                conversation_id,
                payload
            )
        )

    async def upsert_conversation(
        self,
        account_id: int,
        conversation: dict
    ) -> None:

        conversation_id, payload = (
            self._prepare_conversation(conversation)
        )

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            await self._upsert_conversation_on_connection(
                db,
                account_id,
                conversation_id,
                payload
            )

    async def get_conversation(
        self,
        account_id: int,
        conversation_id: str
    ) -> dict | None:

        conversation_id = self._normalize_entity_id(
            conversation_id,
            "conversation"
        )

        async with self._account_connection(
            account_id
        ) as db:

            async with db.execute(
                '''
                SELECT payload
                FROM local_conversations
                WHERE account_id = ?
                  AND conversation_id = ?
                ''',
                (account_id, conversation_id)
            ) as cursor:

                row = await cursor.fetchone()

            if row is None:

                return None

            return json.loads(row[0])

    async def list_conversations(
        self,
        account_id: int
    ) -> list[dict]:

        async with self._account_connection(
            account_id
        ) as db:

            async with db.execute(
                '''
                SELECT payload
                FROM local_conversations
                WHERE account_id = ?
                ORDER BY conversation_id
                ''',
                (account_id,)
            ) as cursor:

                rows = await cursor.fetchall()

            return [
                json.loads(row[0])
                for row in rows
            ]

    async def delete_conversation(
        self,
        account_id: int,
        conversation_id: str
    ) -> bool:

        conversation_id = self._normalize_entity_id(
            conversation_id,
            "conversation"
        )

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            async with db.execute(
                '''
                DELETE FROM local_conversations
                WHERE account_id = ?
                  AND conversation_id = ?
                ''',
                (account_id, conversation_id)
            ) as cursor:

                return cursor.rowcount == 1

    async def reconcile_conversations(
        self,
        account_id: int,
        conversations: list[dict]
    ) -> int:
        """Reconcile a complete authorized conversation list."""

        if not isinstance(conversations, list):

            raise ValueError(
                "Invalid conversation list"
            )

        prepared = {}

        for conversation in conversations:

            conversation_id, payload = (
                self._prepare_conversation(conversation)
            )

            if conversation_id in prepared:

                raise ValueError(
                    "Duplicate conversation ID"
                )

            prepared[conversation_id] = payload

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            async with db.execute(
                '''
                SELECT conversation_id
                FROM local_conversations
                WHERE account_id = ?
                ''',
                (account_id,)
            ) as cursor:

                existing = {
                    row[0]
                    for row in await cursor.fetchall()
                }

            removed = existing - prepared.keys()

            for conversation_id, payload in prepared.items():

                await self._upsert_conversation_on_connection(
                    db,
                    account_id,
                    conversation_id,
                    payload
                )

            for conversation_id in removed:

                await db.execute(
                    '''
                    DELETE FROM local_conversations
                    WHERE account_id = ?
                      AND conversation_id = ?
                    ''',
                    (account_id, conversation_id)
                )

            return len(removed)


    @staticmethod
    def _serialize_payload(payload: dict) -> str:

        try:
            return json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":")
            )

        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid JSON payload") from exc

    def _prepare_message_item(self, item):

        if not isinstance(item, dict):
            raise ValueError("Invalid message item")

        message = item.get("message")
        statuses = item.get("statuses")

        if not isinstance(message, dict):
            raise ValueError("Invalid message payload")

        if not isinstance(statuses, list):
            raise ValueError("Invalid message statuses")

        message = dict(message)

        message_id = self._normalize_entity_id(
            message.get("id"), "message"
        )

        conversation_id = self._normalize_entity_id(
            message.get("conversation_id"),
            "conversation"
        )

        message["id"] = message_id
        message["conversation_id"] = conversation_id

        message["sender_id"] = self._normalize_entity_id(
            message.get("sender_id"), "sender"
        )

        if message.get("deleted_at") is not None:
            message["content"] = None

        prepared_statuses = {}

        for status in statuses:

            if not isinstance(status, dict):
                raise ValueError("Invalid message status")

            status = dict(status)

            status_message_id = self._normalize_entity_id(
                status.get("message_id"), "message"
            )

            if status_message_id != message_id:
                raise ValueError(
                    "Status message ID mismatch"
                )

            user_id = self._normalize_entity_id(
                status.get("user_id"), "user"
            )

            if user_id in prepared_statuses:
                raise ValueError("Duplicate status user ID")

            status["id"] = self._normalize_entity_id(
                status.get("id"), "status"
            )

            status["message_id"] = message_id
            status["user_id"] = user_id

            prepared_statuses[user_id] = (
                self._serialize_payload(status)
            )

        return (
            message_id,
            conversation_id,
            self._serialize_payload(message),
            prepared_statuses
        )

    async def _require_conversation(
        self,
        db,
        account_id,
        conversation_id
    ):

        async with db.execute(
            """
            SELECT 1
            FROM local_conversations
            WHERE account_id = ?
              AND conversation_id = ?
            """,
            (account_id, conversation_id)
        ) as cursor:

            row = await cursor.fetchone()

        if row is None:
            raise StorageError("Unknown local conversation")

    async def _upsert_message_on_connection(
        self,
        db,
        account_id,
        prepared
    ):

        (
            message_id,
            conversation_id,
            payload,
            statuses
        ) = prepared

        await self._require_conversation(
            db, account_id, conversation_id
        )

        async with db.execute(
            """
            SELECT conversation_id
            FROM local_messages
            WHERE account_id = ?
              AND message_id = ?
            """,
            (account_id, message_id)
        ) as cursor:

            existing = await cursor.fetchone()

        if (
            existing is not None
            and existing[0] != conversation_id
        ):
            raise StorageError(
                "Message conversation mismatch"
            )

        await db.execute(
            """
            INSERT INTO local_messages (
                account_id,
                message_id,
                conversation_id,
                payload
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(account_id, message_id)
            DO UPDATE SET
                payload = excluded.payload
            """,
            (
                account_id,
                message_id,
                conversation_id,
                payload
            )
        )

        # The REST response contains the authoritative
        # list of statuses currently visible to this account.

        await db.execute(
            """
            DELETE FROM local_message_status
            WHERE account_id = ?
              AND message_id = ?
            """,
            (account_id, message_id)
        )

        if statuses:

            await db.executemany(
                """
                INSERT INTO local_message_status (
                    account_id,
                    message_id,
                    user_id,
                    payload
                )
                VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        account_id,
                        message_id,
                        user_id,
                        status_payload
                    )
                    for user_id, status_payload
                    in statuses.items()
                ]
            )

    async def upsert_message(
        self,
        account_id: int,
        item: dict
    ) -> None:

        prepared = self._prepare_message_item(item)

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            await self._upsert_message_on_connection(
                db, account_id, prepared
            )

    async def _read_message_items(
        self,
        db,
        account_id,
        *,
        message_id=None,
        conversation_id=None
    ):

        statement = """
            SELECT
                m.message_id,
                m.payload,
                s.payload
            FROM local_messages AS m
            LEFT JOIN local_message_status AS s
              ON s.account_id = m.account_id
             AND s.message_id = m.message_id
            WHERE m.account_id = ?
        """

        parameters = [account_id]

        if message_id is not None:

            statement += " AND m.message_id = ?"
            parameters.append(message_id)

        if conversation_id is not None:

            statement += " AND m.conversation_id = ?"
            parameters.append(conversation_id)

        statement += """
            ORDER BY m.message_id, s.user_id
        """

        items = {}

        async with db.execute(
            statement, parameters
        ) as cursor:

            async for row in cursor:

                current_id, message_payload, status_payload = row

                if current_id not in items:

                    items[current_id] = {
                        "message": json.loads(message_payload),
                        "statuses": []
                    }

                if status_payload is not None:

                    items[current_id]["statuses"].append(
                        json.loads(status_payload)
                    )

        return list(items.values())

    async def get_message(
        self,
        account_id: int,
        message_id: str
    ) -> dict | None:

        message_id = self._normalize_entity_id(
            message_id, "message"
        )

        async with self._account_connection(
            account_id
        ) as db:

            items = await self._read_message_items(
                db,
                account_id,
                message_id=message_id
            )

            return items[0] if items else None

    async def list_messages(
        self,
        account_id: int,
        conversation_id: str
    ) -> list[dict]:

        conversation_id = self._normalize_entity_id(
            conversation_id, "conversation"
        )

        async with self._account_connection(
            account_id
        ) as db:

            return await self._read_message_items(
                db,
                account_id,
                conversation_id=conversation_id
            )

    async def delete_message(
        self,
        account_id: int,
        message_id: str
    ) -> bool:

        message_id = self._normalize_entity_id(
            message_id, "message"
        )

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            async with db.execute(
                """
                DELETE FROM local_messages
                WHERE account_id = ?
                  AND message_id = ?
                """,
                (account_id, message_id)
            ) as cursor:

                return cursor.rowcount == 1

    async def reconcile_messages(
        self,
        account_id: int,
        conversation_id: str,
        items: list[dict]
    ) -> int:
        """Reconcile a complete authorized message snapshot."""

        conversation_id = self._normalize_entity_id(
            conversation_id, "conversation"
        )

        if not isinstance(items, list):
            raise ValueError("Invalid message list")

        prepared = {}

        for item in items:

            record = self._prepare_message_item(item)

            message_id = record[0]

            if record[1] != conversation_id:
                raise ValueError(
                    "Message conversation mismatch"
                )

            if message_id in prepared:
                raise ValueError("Duplicate message ID")

            prepared[message_id] = record

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            await self._require_conversation(
                db, account_id, conversation_id
            )

            async with db.execute(
                """
                SELECT message_id
                FROM local_messages
                WHERE account_id = ?
                  AND conversation_id = ?
                """,
                (account_id, conversation_id)
            ) as cursor:

                existing = {
                    row[0]
                    for row in await cursor.fetchall()
                }

            removed = existing - prepared.keys()

            for record in prepared.values():

                await self._upsert_message_on_connection(
                    db, account_id, record
                )

            for message_id in removed:

                await db.execute(
                    """
                    DELETE FROM local_messages
                    WHERE account_id = ?
                      AND conversation_id = ?
                      AND message_id = ?
                    """,
                    (
                        account_id,
                        conversation_id,
                        message_id
                    )
                )

            return len(removed)


    @staticmethod
    def _validate_cursor(
        value: str | None,
        *,
        allow_none: bool = True
    ) -> str | None:

        if value is None:

            if allow_none:
                return None

            raise ValueError("Cursor is required")

        if not isinstance(value, str) or not value.strip():
            raise ValueError("Invalid cursor")

        # Cursors are opaque. Preserve the exact value.
        return value

    async def _read_cursor_on_connection(
        self,
        db,
        account_id: int
    ) -> str | None:

        async with db.execute(
            """
            SELECT cursor
            FROM local_sync_state
            WHERE account_id = ?
            """,
            (account_id,)
        ) as cursor:

            row = await cursor.fetchone()

        if row is None:
            raise StorageError(
                "Missing local synchronization state"
            )

        try:

            return self._validate_cursor(row[0])

        except ValueError as exc:

            raise StorageError(
                "Invalid stored synchronization state"
            ) from exc

    async def get_cursor(
        self,
        account_id: int
    ) -> str | None:

        async with self._account_connection(
            account_id
        ) as db:

            return await self._read_cursor_on_connection(
                db, account_id
            )

    async def _compare_and_set_cursor_on_connection(
        self,
        db,
        account_id: int,
        expected_cursor: str | None,
        next_cursor: str | None
    ) -> None:
        """Update inside an existing account write transaction."""

        expected_cursor = self._validate_cursor(
            expected_cursor
        )

        next_cursor = self._validate_cursor(
            next_cursor
        )

        current_cursor = (
            await self._read_cursor_on_connection(
                db, account_id
            )
        )

        if current_cursor != expected_cursor:

            raise CursorConflictError(
                "Synchronization cursor changed"
            )

        async with db.execute(
            """
            UPDATE local_sync_state
            SET cursor = ?
            WHERE account_id = ?
              AND cursor IS ?
            """,
            (
                next_cursor,
                account_id,
                expected_cursor
            )
        ) as cursor:

            if cursor.rowcount != 1:

                raise CursorConflictError(
                    "Synchronization cursor changed"
                )

        await db.execute(
            """
            UPDATE local_accounts
            SET sync_revision = sync_revision + 1
            WHERE account_id = ?
            """,
            (account_id,)
        )

    async def invalidate_cursor(
        self,
        account_id: int,
        *,
        expected_cursor: str | None,
        expected_revision: int | None = None
    ) -> None:
        """Reset synchronization and discard the account cache."""

        expected_cursor = self._validate_cursor(
            expected_cursor
        )

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            if expected_revision is not None:

                self._validate_revision(expected_revision)

                checkpoint = await self._read_checkpoint_on_connection(
                    db, account_id
                )

                if checkpoint.revision != expected_revision:
                    raise CursorConflictError(
                        "Synchronization revision changed"
                    )

            await self._compare_and_set_cursor_on_connection(
                db,
                account_id,
                expected_cursor,
                None
            )

            await db.execute(
                """
                DELETE FROM local_conversations
                WHERE account_id = ?
                """,
                (account_id,)
            )


    @staticmethod
    def _validate_revision(revision: int):

        if type(revision) is not int or revision < 0:
            raise ValueError("Invalid synchronization revision")

    async def _read_checkpoint_on_connection(
        self,
        db,
        account_id: int
    ) -> SyncCheckpoint:

        cursor_value = await self._read_cursor_on_connection(
            db, account_id
        )

        async with db.execute(
            """
            SELECT sync_revision
            FROM local_accounts
            WHERE account_id = ?
            """,
            (account_id,)
        ) as cursor:

            row = await cursor.fetchone()

        if row is None:
            raise StorageError("Unknown local account")

        try:
            self._validate_revision(row[0])
        except ValueError as exc:
            raise StorageError(
                "Invalid stored synchronization revision"
            ) from exc

        return SyncCheckpoint(
            account_id=account_id,
            cursor=cursor_value,
            revision=row[0]
        )

    async def get_checkpoint(
        self,
        account_id: int
    ) -> SyncCheckpoint:

        async with self._account_connection(
            account_id
        ) as db:

            return await self._read_checkpoint_on_connection(
                db, account_id
            )

    def _validate_expected_checkpoint(
        self,
        account_id,
        expected
    ):

        if not isinstance(expected, SyncCheckpoint):
            raise ValueError("Invalid synchronization checkpoint")

        if expected.account_id != account_id:
            raise ValueError("Checkpoint account mismatch")

        self._validate_cursor(expected.cursor)
        self._validate_revision(expected.revision)

    def _prepare_snapshots(self, snapshots):

        if not isinstance(snapshots, list):
            raise ValueError("Invalid conversation snapshots")

        prepared = {}
        all_message_ids = set()

        for snapshot in snapshots:

            if not isinstance(snapshot, dict):
                raise ValueError("Invalid conversation snapshot")

            conversation_id, payload = (
                self._prepare_conversation(
                    snapshot.get("conversation")
                )
            )

            if conversation_id in prepared:
                raise ValueError("Duplicate conversation ID")

            items = snapshot.get("messages")

            if not isinstance(items, list):
                raise ValueError("Invalid message list")

            messages = []

            for item in items:

                record = self._prepare_message_item(item)

                message_id = record[0]

                if record[1] != conversation_id:
                    raise ValueError(
                        "Message conversation mismatch"
                    )

                if message_id in all_message_ids:
                    raise ValueError("Duplicate message ID")

                all_message_ids.add(message_id)
                messages.append(record)

            prepared[conversation_id] = (
                payload,
                messages
            )

        return prepared

    async def _replace_conversation_snapshot(
        self,
        db,
        account_id,
        conversation_id,
        payload,
        messages
    ):

        await self._upsert_conversation_on_connection(
            db,
            account_id,
            conversation_id,
            payload
        )

        await db.execute(
            """
            DELETE FROM local_messages
            WHERE account_id = ?
              AND conversation_id = ?
            """,
            (account_id, conversation_id)
        )

        for record in messages:

            await self._upsert_message_on_connection(
                db,
                account_id,
                record
            )

    async def _apply_sync_transaction(
        self,
        account_id,
        expected,
        next_cursor,
        snapshots,
        removed_conversation_ids,
        *,
        full
    ) -> SyncCheckpoint:

        self._validate_account_id(account_id)

        self._validate_expected_checkpoint(
            account_id,
            expected
        )

        self._validate_cursor(
            next_cursor,
            allow_none=False
        )

        if not full and expected.cursor is None:
            raise ValueError(
                "Incremental synchronization requires a cursor"
            )

        prepared = self._prepare_snapshots(snapshots)

        if not isinstance(removed_conversation_ids, list):
            raise ValueError("Invalid removed conversation list")

        removed = set()

        for value in removed_conversation_ids:

            conversation_id = self._normalize_entity_id(
                value,
                "conversation"
            )

            if conversation_id in removed:
                raise ValueError("Duplicate removed conversation ID")

            if conversation_id in prepared:
                raise ValueError(
                    "Conversation cannot be updated and removed"
                )

            removed.add(conversation_id)

        async with self._account_connection(
            account_id,
            write=True
        ) as db:

            current = await self._read_checkpoint_on_connection(
                db, account_id
            )

            if current != expected:
                raise CursorConflictError(
                    "Synchronization checkpoint changed"
                )

            if full:

                await db.execute(
                    """
                    DELETE FROM local_conversations
                    WHERE account_id = ?
                    """,
                    (account_id,)
                )

            else:

                for conversation_id in removed:

                    await db.execute(
                        """
                        DELETE FROM local_conversations
                        WHERE account_id = ?
                          AND conversation_id = ?
                        """,
                        (account_id, conversation_id)
                    )

            for conversation_id, data in prepared.items():

                payload, messages = data

                await self._replace_conversation_snapshot(
                    db,
                    account_id,
                    conversation_id,
                    payload,
                    messages
                )

            await self._compare_and_set_cursor_on_connection(
                db,
                account_id,
                expected.cursor,
                next_cursor
            )

            result = await self._read_checkpoint_on_connection(
                db, account_id
            )

            if result.revision != expected.revision + 1:
                raise StorageError(
                    "Synchronization revision was not advanced"
                )

            return result

    async def apply_full_snapshot(
        self,
        account_id: int,
        *,
        expected: SyncCheckpoint,
        checkpoint_cursor: str,
        snapshots: list[dict]
    ) -> SyncCheckpoint:
        """Replace the complete account cache atomically."""

        return await self._apply_sync_transaction(
            account_id,
            expected,
            checkpoint_cursor,
            snapshots,
            [],
            full=True
        )

    async def apply_incremental_page(
        self,
        account_id: int,
        *,
        expected: SyncCheckpoint,
        next_cursor: str,
        snapshots: list[dict],
        removed_conversation_ids: list[str]
    ) -> SyncCheckpoint:
        """Apply resolved conversation changes and cursor atomically."""

        return await self._apply_sync_transaction(
            account_id,
            expected,
            next_cursor,
            snapshots,
            removed_conversation_ids,
            full=False
        )
