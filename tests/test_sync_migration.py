import os
import sqlite3
import subprocess
import sys

from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]

PREVIOUS_REVISION = "a044cea9f68d"

SYNC_REVISION = "c62a4f901bde"


def run_alembic(database_path, *arguments):

    env = os.environ.copy()

    env["VCCCHAT_DATABASE_PATH"] = str(database_path)

    env["VCCCHAT_MIGRATION_DATABASE_URL"] = (
        f"sqlite:///{database_path}"
    )

    subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            *arguments
        ],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True
    )


@pytest.fixture
def migrated_database(tmp_path):

    database_path = tmp_path / "sync_migration.db"

    run_alembic(
        database_path,
        "upgrade",
        SYNC_REVISION
    )

    return database_path


def insert_change(connection):

    cursor = connection.execute(
        """
        INSERT INTO sync_changes (
            event_type,
            conversation_id,
            user_id,
            created_at
        )
        VALUES (
            'conversation.created',
            'test-conversation',
            'test-user',
            CURRENT_TIMESTAMP
        )
        """
    )

    return cursor.lastrowid


def test_sync_migration_upgrade(tmp_path):

    database_path = tmp_path / "upgrade.db"

    run_alembic(
        database_path,
        "upgrade",
        PREVIOUS_REVISION
    )

    run_alembic(
        database_path,
        "upgrade",
        SYNC_REVISION
    )

    with sqlite3.connect(database_path) as connection:

        tables = {
            row[0]
            for row in connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                """
            )
        }

        assert "sync_changes" in tables

        assert "sync_state" in tables

        assert "messages" in tables


def test_sync_state_initialized(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        rows = connection.execute(
            """
            SELECT
                id,
                last_sequence_id,
                min_valid_sequence_id
            FROM sync_state
            """
        ).fetchall()

        assert rows == [(1, 0, 0)]


def test_sync_state_singleton(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        with pytest.raises(sqlite3.IntegrityError):

            connection.execute(
                """
                INSERT INTO sync_state
                VALUES (2, 0, 0)
                """
            )


def test_sync_state_invalid_retention(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        with pytest.raises(sqlite3.IntegrityError):

            connection.execute(
                """
                UPDATE sync_state
                SET min_valid_sequence_id = 10
                WHERE id = 1
                """
            )


def test_sync_sequence_not_reused(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        first_id = insert_change(connection)

        connection.commit()

        connection.execute(
            "DELETE FROM sync_changes"
        )

        connection.commit()

        second_id = insert_change(connection)

        connection.commit()

        assert second_id > first_id


def test_sync_sequence_survives_reopen(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        first_id = insert_change(connection)

        connection.commit()

    connection.close()

    with sqlite3.connect(migrated_database) as connection:

        second_id = insert_change(connection)

        connection.commit()

        assert second_id > first_id

    connection.close()


def test_sync_change_rollback(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        insert_change(connection)

        connection.rollback()

        count = connection.execute(
            "SELECT COUNT(*) FROM sync_changes"
        ).fetchone()[0]

        assert count == 0


def test_sync_indexes(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        indexes = {
            row[1]
            for row in connection.execute(
                "PRAGMA index_list(sync_changes)"
            )
        }

        assert "ix_sync_changes_user_sequence" in indexes

        assert "ix_sync_changes_created_at" in indexes


def test_sync_migration_downgrade(migrated_database):

    run_alembic(
        migrated_database,
        "downgrade",
        PREVIOUS_REVISION
    )

    with sqlite3.connect(migrated_database) as connection:

        tables = {
            row[0]
            for row in connection.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                """
            )
        }

        assert "sync_changes" not in tables

        assert "sync_state" not in tables

        assert "messages" in tables


def test_sync_database_integrity(migrated_database):

    with sqlite3.connect(migrated_database) as connection:

        result = connection.execute(
            "PRAGMA integrity_check"
        ).fetchone()

        assert result == ("ok",)


def test_sync_alembic_metadata(migrated_database):

    run_alembic(
        migrated_database,
        "check"
    )
