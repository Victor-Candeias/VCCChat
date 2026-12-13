import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time

from contextlib import closing, contextmanager
from pathlib import Path

import httpx

from tests.sync_cursor_helpers import (
    bind_isolated_cursor_key
)
import pytest

from tests.test_websocket_auth import (
    create_identity
)

from tests.test_realtime_messages import (
    create_conversation,
    headers,
    send_message
)

from tests.test_sync_checkpoint import (
    checkpoint
)

from tests.test_sync_feed import (
    changes,
    get_page,
    remove_member
)


ROOT = Path(__file__).resolve().parents[1]


def create_isolated_environment(database):

    environment = os.environ.copy()

    environment.update({

        "VCCCHAT_DATABASE_PATH": str(database),

        "VCCCHAT_MIGRATION_DATABASE_URL":
            f"sqlite:///{database}",

        "JWT_SECRET_KEY":
            secrets.token_urlsafe(48),

        "VCCCHAT_SYNC_RETENTION_ENABLED":
            "true",

        "VCCCHAT_SYNC_RETENTION_DAYS":
            "30",

        "VCCCHAT_SYNC_CLEANUP_INTERVAL_SECONDS":
            "1",

        "VCCCHAT_SYNC_CLEANUP_BATCH_SIZE":
            "1000",

        "VCCCHAT_SYNC_CLEANUP_MAX_BATCHES":
            "10"
    })

    return environment


def prepare_isolated_database(database, environment):

    subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "head"
        ],
        cwd=ROOT,
        env=environment,
        check=True,
        timeout=60
    )

    assert database.is_file()


@contextmanager
def start_isolated_server(database, environment, logfile):

    with logfile.open("w") as log:

        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "Server.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "0",
                "--workers",
                "1"
            ],
            cwd=ROOT,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT
        )

        try:

            base_url = None

            deadline = time.monotonic() + 60

            while time.monotonic() < deadline:

                output = logfile.read_text(
                    encoding="utf-8"
                )

                if process.poll() is not None:

                    pytest.fail(output)

                match = re.search(
                    r"Uvicorn running on "
                    r"http://127\.0\.0\.1:(\d+)",
                    output
                )

                if match:

                    base_url = (
                        "http://127.0.0.1:"
                        + match.group(1)
                    )

                    break

                time.sleep(0.1)

            assert base_url is not None, (
                logfile.read_text(
                    encoding="utf-8"
                )
            )

            with httpx.Client(
                base_url=base_url,
                timeout=30,
                limits=httpx.Limits(
                    max_keepalive_connections=0
                )
            ) as client:

                response = client.get(
                    "/api/v1/health/database"
                )

                assert response.status_code == 200

                bind_isolated_cursor_key(
                    client,
                    environment
                )

                yield client, database

        finally:

            if process.poll() is None:

                process.terminate()

                try:

                    process.wait(timeout=15)

                except subprocess.TimeoutExpired:

                    process.kill()

                    process.wait(timeout=5)

            print()
            print("=== ISOLATED TEST SERVER LOG ===")
            print(
                logfile.read_text(
                    encoding="utf-8",
                    errors="replace"
                )
            )


@pytest.fixture
def isolated_server(tmp_path):

    database = tmp_path / "retention_integration.db"

    logfile = tmp_path / "server.log"

    environment = create_isolated_environment(database)

    prepare_isolated_database(database, environment)

    with start_isolated_server(
        database,
        environment,
        logfile
    ) as instance:

        yield instance


def read_state(database):

    with closing(
        sqlite3.connect(
            database.as_uri() + "?mode=ro",
            uri=True,
            timeout=10
        )
    ) as connection:

        row = connection.execute(
            """
            SELECT
                last_sequence_id,
                min_valid_sequence_id
            FROM sync_state
            WHERE id = 1
            """
        ).fetchone()

        assert row is not None

        return row


def count_events(database):

    with closing(
        sqlite3.connect(
            database.as_uri() + "?mode=ro",
            uri=True,
            timeout=10
        )
    ) as connection:

        return connection.execute(
            "SELECT COUNT(*) FROM sync_changes"
        ).fetchone()[0]


def age_events(database, through_sequence):

    assert database.name == (
        "retention_integration.db"
    )

    with closing(
        sqlite3.connect(
            database.as_uri() + "?mode=rw",
            uri=True,
            timeout=10
        )
    ) as connection:

        with connection:

            result = connection.execute(
                """
                UPDATE sync_changes
                SET created_at = ?
                WHERE sequence_id <= ?
                """,
                (
                    "2000-01-01 00:00:00.000000",
                    through_sequence
                )
            )

            assert result.rowcount > 0


def wait_for_cleanup(
    database,
    expected_min,
    timeout=30
):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:

        last, minimum = read_state(
            database
        )

        if minimum == expected_min:

            return last, minimum

        assert minimum < expected_min

        time.sleep(0.1)

    pytest.fail(
        "Automatic retention cleanup did not complete. "
        f"Expected minimum: {expected_min}. "
        f"Current state: {read_state(database)}"
    )


def create_accounts(client):

    return {
        name: create_identity(client)
        for name in (
            "alice",
            "bob",
            "charlie"
        )
    }


def create_private_chat(client, accounts):

    return create_conversation(
        client,
        accounts["alice"],
        [accounts["bob"]]
    )


def expire_all_events(database):

    last, _ = read_state(database)

    assert last > 0

    age_events(
        database,
        last
    )

    wait_for_cleanup(
        database,
        last
    )

    assert read_state(database) == (
        last,
        last
    )

    assert count_events(database) == 0

    return last


def test_retention_http_410_and_boundary(
    isolated_server
):

    client, database = isolated_server

    accounts = create_accounts(client)

    conversation = create_private_chat(
        client,
        accounts
    )

    user = accounts["bob"]

    old_cursor = checkpoint(
        client,
        user
    )

    send_message(
        client,
        accounts["alice"],
        conversation
    )

    boundary_cursor = checkpoint(
        client,
        user
    )

    boundary, _ = read_state(database)

    recent_message = send_message(
        client,
        accounts["alice"],
        conversation
    )

    expected_last, _ = read_state(
        database
    )

    age_events(
        database,
        boundary
    )

    wait_for_cleanup(
        database,
        boundary
    )

    assert read_state(database) == (
        expected_last,
        boundary
    )

    response = changes(
        client,
        user,
        old_cursor
    )

    assert response.status_code == 410

    page = get_page(
        client,
        user,
        boundary_cursor
    )

    assert len(page["items"]) == 1

    assert page["items"][0]["message_id"] == (
        recent_message["id"]
    )

    assert not page["has_more"]


def test_retention_full_message_recovery(
    isolated_server
):

    client, database = isolated_server

    accounts = create_accounts(client)

    conversation = create_private_chat(
        client,
        accounts
    )

    user = accounts["bob"]

    old_cursor = checkpoint(
        client,
        user
    )

    message = send_message(
        client,
        accounts["alice"],
        conversation
    )

    for action in ("delivered", "read"):

        response = client.post(
            f"/api/v1/messages/{message['id']}/{action}",
            headers=headers(user)
        )

        assert response.status_code == 200

    deleted = send_message(
        client,
        accounts["alice"],
        conversation
    )

    response = client.delete(
        f"/api/v1/messages/{deleted['id']}",
        headers=headers(accounts["alice"])
    )

    assert response.status_code == 200

    expire_all_events(database)

    response = changes(
        client,
        user,
        old_cursor
    )

    assert response.status_code == 410

    new_cursor = checkpoint(
        client,
        user
    )

    response = client.get(
        "/api/v1/sync/conversations",
        headers=headers(user)
    )

    assert response.status_code == 200

    assert {
        item["id"]
        for item in response.json()["items"]
    } == {
        conversation["id"]
    }

    response = client.get(
        f"/api/v1/sync/conversations/"
        f"{conversation['id']}/messages",

        headers=headers(user)
    )

    assert response.status_code == 200

    recovered = {
        item["message"]["id"]: item
        for item in response.json()["items"]
    }

    assert set(recovered) == {
        message["id"],
        deleted["id"]
    }

    assert recovered[message["id"]]["message"]["content"] == (
        message["content"]
    )

    statuses = recovered[message["id"]]["statuses"]

    assert len(statuses) == 1

    assert statuses[0]["user_id"] == user["user_id"]

    assert statuses[0]["delivered_at"] is not None

    assert statuses[0]["read_at"] is not None

    deleted_message = recovered[deleted["id"]]["message"]

    assert deleted_message["content"] is None

    assert deleted_message["deleted_at"] is not None

    latest = send_message(
        client,
        accounts["alice"],
        conversation
    )

    page = get_page(
        client,
        user,
        new_cursor
    )

    assert len(page["items"]) == 1

    assert page["items"][0]["message_id"] == (
        latest["id"]
    )


def test_retention_recovery_removed_member(
    isolated_server
):

    client, database = isolated_server

    accounts = create_accounts(client)

    conversation = create_conversation(
        client,
        accounts["alice"],
        [
            accounts["bob"],
            accounts["charlie"]
        ],
        group=True
    )

    user = accounts["charlie"]

    old_cursor = checkpoint(
        client,
        user
    )

    send_message(
        client,
        accounts["alice"],
        conversation
    )

    remove_member(
        client,
        accounts,
        conversation
    )

    expire_all_events(database)

    response = changes(
        client,
        user,
        old_cursor
    )

    assert response.status_code == 410

    new_cursor = checkpoint(
        client,
        user
    )

    response = client.get(
        "/api/v1/sync/conversations",
        headers=headers(user)
    )

    assert response.status_code == 200

    assert response.json()["items"] == []

    response = client.get(
        f"/api/v1/sync/conversations/"
        f"{conversation['id']}/messages",

        headers=headers(user)
    )

    assert response.status_code == 404

    send_message(
        client,
        accounts["alice"],
        conversation
    )

    page = get_page(
        client,
        user,
        new_cursor
    )

    assert page["items"] == []

    assert not page["has_more"]


def test_retention_sequence_never_resets(
    isolated_server
):

    client, database = isolated_server

    accounts = create_accounts(client)

    conversation = create_private_chat(
        client,
        accounts
    )

    user = accounts["bob"]

    send_message(
        client,
        accounts["alice"],
        conversation
    )

    old_last = expire_all_events(
        database
    )

    cursor = checkpoint(
        client,
        user
    )

    message = send_message(
        client,
        accounts["alice"],
        conversation
    )

    last, minimum = read_state(
        database
    )

    assert last > old_last

    assert minimum == old_last

    with closing(
        sqlite3.connect(
            database.as_uri() + "?mode=ro",
            uri=True
        )
    ) as connection:

        sequences = connection.execute(
            """
            SELECT sequence_id
            FROM sync_changes
            ORDER BY sequence_id
            """
        ).fetchall()

        assert sequences

        assert all(
            row[0] > old_last
            for row in sequences
        )

        assert connection.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0] == "ok"

    page = get_page(
        client,
        user,
        cursor
    )

    assert len(page["items"]) == 1

    assert page["items"][0]["message_id"] == (
        message["id"]
    )

    assert not page["has_more"]
