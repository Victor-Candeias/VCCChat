"""Regression tests for offline history generation rotation."""

from contextlib import closing
from uuid import UUID
import sqlite3

import pytest

from scripts.rotate_sync_generation import (
    EXPECTED_REVISION,
    GenerationRotationError,
    main,
    rotate_generation,
)


OLD = "e0d473ea-67f7-4bc6-a8a7-bcd9d032a273"
OTHER = "0c150617-7fb2-4740-b3c9-e102e76e60f3"


def create_database(path, *, reject_update=False):

    with closing(sqlite3.connect(path)) as db:

        db.execute(
            "CREATE TABLE alembic_version (version_num TEXT NOT NULL)"
        )

        db.execute(
            "INSERT INTO alembic_version VALUES (?)",
            (EXPECTED_REVISION,)
        )

        extra = (
            f", CHECK (generation_id = '{OLD}')"
            if reject_update else ""
        )

        db.execute(
            """
            CREATE TABLE sync_state (
                id INTEGER PRIMARY KEY,
                last_sequence_id INTEGER NOT NULL,
                min_valid_sequence_id INTEGER NOT NULL,
                generation_id VARCHAR(36) NOT NULL
            """
            + extra + ")"
        )

        db.execute(
            "INSERT INTO sync_state VALUES (1, 10, 2, ?)",
            (OLD,)
        )

        db.execute(
            "CREATE TABLE sync_changes (sequence_id INTEGER PRIMARY KEY)"
        )

        db.execute("INSERT INTO sync_changes VALUES (10)")

        db.commit()

    return path


def snapshot(path):

    with closing(sqlite3.connect(path)) as db:

        return (
            db.execute("SELECT * FROM sync_state").fetchall(),
            db.execute("SELECT * FROM sync_changes").fetchall(),
            db.execute("SELECT * FROM alembic_version").fetchall(),
            db.execute("PRAGMA integrity_check").fetchall()
        )


def test_rotation_preserves_history(tmp_path):

    path = create_database(tmp_path / "restored.db")

    previous = snapshot(path)

    generation = rotate_generation(
        path, expected_generation=OLD
    )

    current = snapshot(path)

    assert UUID(generation).version == 4
    assert generation != OLD
    assert current[0] == [(1, 10, 2, generation)]
    assert current[1:] == previous[1:]


def test_stale_generation_rejected(tmp_path):

    path = create_database(tmp_path / "restored.db")

    previous = snapshot(path)

    with pytest.raises(
        GenerationRotationError,
        match="Expected generation mismatch"
    ):
        rotate_generation(path, expected_generation=OTHER)

    assert snapshot(path) == previous


def test_invalid_generation_rejected(tmp_path):

    path = create_database(tmp_path / "restored.db")

    previous = snapshot(path)

    with pytest.raises(
        GenerationRotationError,
        match="Invalid history generation"
    ):
        rotate_generation(path, expected_generation="invalid")

    assert snapshot(path) == previous


def test_missing_database_not_created(tmp_path):

    path = tmp_path / "missing.db"

    with pytest.raises(GenerationRotationError):
        rotate_generation(path, expected_generation=OLD)

    assert not path.exists()


def test_wrong_revision_rejected(tmp_path):

    path = create_database(tmp_path / "restored.db")

    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "UPDATE alembic_version SET version_num = 'a044cea9f68d'"
        )
        db.commit()

    previous = snapshot(path)

    with pytest.raises(
        GenerationRotationError,
        match="Unexpected Alembic revision"
    ):
        rotate_generation(path, expected_generation=OLD)

    assert snapshot(path) == previous


def test_missing_singleton_rejected(tmp_path):

    path = create_database(tmp_path / "restored.db")

    with closing(sqlite3.connect(path)) as db:
        db.execute("DELETE FROM sync_state")
        db.commit()

    previous = snapshot(path)

    with pytest.raises(
        GenerationRotationError,
        match="Synchronization singleton state required"
    ):
        rotate_generation(path, expected_generation=OLD)

    assert snapshot(path) == previous


def test_failed_update_rolls_back(tmp_path):

    path = create_database(
        tmp_path / "restored.db",
        reject_update=True
    )

    previous = snapshot(path)

    with pytest.raises(
        GenerationRotationError,
        match="SQLite rotation failed"
    ):
        rotate_generation(path, expected_generation=OLD)

    assert snapshot(path) == previous


def test_cli_confirmation_and_sidecar_guard(tmp_path):

    path = create_database(tmp_path / "restored.db")

    previous = snapshot(path)

    arguments = [
        "--database", str(path),
        "--expected-generation", OLD
    ]

    with pytest.raises(SystemExit) as error:
        main(arguments)

    assert error.value.code == 2

    sidecar = path.with_name(path.name + "-wal")
    sidecar.touch()

    try:

        assert main(
            arguments + ["--offline-restored-copy"]
        ) == 1

        assert sidecar.exists()

    finally:

        sidecar.unlink()

    assert snapshot(path) == previous

    assert main(
        arguments + ["--offline-restored-copy"]
    ) == 0

    assert snapshot(path)[0][0][3] != OLD
