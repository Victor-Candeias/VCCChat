"""Rotate synchronization history on an offline restored database."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from uuid import UUID, uuid4


EXPECTED_REVISION = "d71b9e204acf"


class GenerationRotationError(RuntimeError):
    """The restored database cannot be rotated safely."""


def validate_generation(value: str) -> str:

    if not isinstance(value, str):
        raise GenerationRotationError("Invalid history generation")

    try:
        identifier = UUID(value)
    except ValueError:
        raise GenerationRotationError(
            "Invalid history generation"
        ) from None

    if identifier.version != 4 or str(identifier) != value:
        raise GenerationRotationError("Invalid history generation")

    return value


def validate_database_path(database: Path) -> Path:

    database = Path(database)

    if database.is_symlink():
        raise GenerationRotationError(
            "Symbolic database paths are not permitted"
        )

    if not database.is_file():
        raise GenerationRotationError(
            "Existing database file required"
        )

    database = database.resolve(strict=True)

    if database.stat().st_nlink != 1:
        raise GenerationRotationError(
            "Hard-linked database files are not permitted"
        )

    for suffix in ("-wal", "-shm", "-journal"):

        sidecar = Path(str(database) + suffix)

        if sidecar.exists() or sidecar.is_symlink():
            raise GenerationRotationError(
                "Database sidecars present; use a clean offline copy"
            )

    return database


def validate_integrity(connection):

    if connection.execute(
        "PRAGMA integrity_check"
    ).fetchall() != [("ok",)]:
        raise GenerationRotationError(
            "SQLite integrity validation failed"
        )

    if connection.execute(
        "PRAGMA foreign_key_check"
    ).fetchone() is not None:
        raise GenerationRotationError(
            "Foreign key validation failed"
        )


def read_state(connection):

    rows = connection.execute(
        """
        SELECT id,
               last_sequence_id,
               min_valid_sequence_id,
               generation_id
        FROM sync_state
        """
    ).fetchall()

    if len(rows) != 1 or rows[0][0] != 1:
        raise GenerationRotationError(
            "Synchronization singleton state required"
        )

    identifier, last, minimum, generation = rows[0]

    if (
        type(last) is not int
        or type(minimum) is not int
        or not 0 <= minimum <= last
    ):
        raise GenerationRotationError(
            "Invalid synchronization sequence state"
        )

    validate_generation(generation)

    return identifier, last, minimum, generation


def rotate_generation(
    database: Path,
    *,
    expected_generation: str
) -> str:
    """Rotate a detached restored copy, never an active database."""

    expected_generation = validate_generation(
        expected_generation
    )

    database = validate_database_path(database)

    # mode=rw prevents accidentally creating a missing database.
    uri = database.as_uri() + "?mode=rw"

    try:

        with closing(sqlite3.connect(
            uri,
            uri=True,
            timeout=0,
            isolation_level=None
        )) as connection:

            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")

            try:

                revisions = connection.execute(
                    "SELECT version_num FROM alembic_version"
                ).fetchall()

                if revisions != [(EXPECTED_REVISION,)]:
                    raise GenerationRotationError(
                        "Unexpected Alembic revision"
                    )

                validate_integrity(connection)

                if connection.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'trigger'
                      AND tbl_name = 'sync_state'
                    """
                ).fetchone() is not None:
                    raise GenerationRotationError(
                        "Unexpected synchronization state trigger"
                    )

                previous = read_state(connection)

                if previous[3] != expected_generation:
                    raise GenerationRotationError(
                        "Expected generation mismatch"
                    )

                replacement = str(uuid4())

                if replacement == expected_generation:
                    raise GenerationRotationError(
                        "Generation collision"
                    )

                result = connection.execute(
                    """
                    UPDATE sync_state
                    SET generation_id = ?
                    WHERE id = 1
                      AND generation_id = ?
                    """,
                    (replacement, expected_generation)
                )

                if result.rowcount != 1:
                    raise GenerationRotationError(
                        "Synchronization generation update failed"
                    )

                if read_state(connection) != (
                    *previous[:3], replacement
                ):
                    raise GenerationRotationError(
                        "Synchronization state changed unexpectedly"
                    )

                validate_integrity(connection)

                connection.commit()

            except BaseException:

                if connection.in_transaction:
                    connection.rollback()

                raise

    except sqlite3.Error:
        raise GenerationRotationError(
            "SQLite rotation failed"
        ) from None

    return replacement


def main(argv=None) -> int:

    parser = argparse.ArgumentParser(
        description=(
            "Rotate synchronization history on a detached, "
            "offline restored database copy."
        )
    )

    parser.add_argument(
        "--database",
        type=Path,
        required=True
    )

    parser.add_argument(
        "--expected-generation",
        required=True
    )

    parser.add_argument(
        "--offline-restored-copy",
        action="store_true",
        required=True,
        help="Confirm that the database is a detached offline copy."
    )

    arguments = parser.parse_args(argv)

    try:

        generation = rotate_generation(
            arguments.database,
            expected_generation=arguments.expected_generation
        )

    except (GenerationRotationError, OSError) as error:

        print(f"Generation rotation failed: {error}", file=sys.stderr)

        return 1

    print("Synchronization history generation: ROTATED")
    print("New generation:", generation)
    print("Sequence state: PRESERVED")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
