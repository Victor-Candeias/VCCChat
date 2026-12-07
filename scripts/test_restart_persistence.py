import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

from pathlib import Path
from uuid import uuid4

import httpx


ROOT = Path(__file__).resolve().parents[1]

PORT = 8001

BASE_URL = f"http://127.0.0.1:{PORT}"

PREFIX = "/api/v1"


def check_port():

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", PORT))


def request(client, method, path, expected=200, **kwargs):

    response = client.request(
        method,
        f"{PREFIX}{path}",
        **kwargs
    )

    assert response.status_code == expected, (
        f"{method} {path}: "
        f"{response.status_code} {response.text}"
    )

    return response.json()


def create_user(client, name):

    suffix = uuid4().hex[:12]

    username = f"restart_{name}_{suffix}"
    password = f"Test!{uuid4().hex}"

    request(
        client,
        "POST",
        "/auth/register",
        expected=201,
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": password,
            "display_name": name
        }
    )

    tokens = request(
        client,
        "POST",
        "/auth/login",
        json={
            "username": username,
            "password": password
        }
    )

    headers = {
        "Authorization":
            f"Bearer {tokens['access_token']}"
    }

    user = request(
        client,
        "GET",
        "/users/me",
        headers=headers
    )

    return {
        "id": user["id"],
        "username": username,
        "password": password,
        "headers": headers
    }


def login(client, user):

    tokens = request(
        client,
        "POST",
        "/auth/login",
        json={
            "username": user["username"],
            "password": user["password"]
        }
    )

    user["headers"] = {
        "Authorization":
            f"Bearer {tokens['access_token']}"
    }


def start_server(env, log):

    check_port()

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "Server.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--workers",
            "1"
        ],
        cwd=ROOT,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT
    )

    try:

        for attempt in range(60):

            if process.poll() is not None:
                raise RuntimeError(
                    "Test server stopped unexpectedly"
                )

            try:

                response = httpx.get(
                    BASE_URL + PREFIX + "/health/database",
                    timeout=2
                )

                if response.status_code == 200:
                    return process

            except httpx.RequestError:
                pass

            time.sleep(1)

        raise RuntimeError("Test server startup timeout")

    except BaseException:

        stop_server(process)

        raise


def stop_server(process):

    if process is None:
        return

    if process.poll() is not None:
        return

    process.send_signal(signal.SIGTERM)

    try:
        process.wait(timeout=20)

    except subprocess.TimeoutExpired:

        process.kill()
        process.wait()


def main():

    check_port()

    process = None

    with tempfile.TemporaryDirectory(
        prefix="vccchat-restart-"
    ) as directory:

        database = (
            Path(directory) / "vccchat_test.db"
        ).resolve()

        production = (
            ROOT / "Server/data/vccchat.db"
        ).resolve()

        assert database != production

        env = os.environ.copy()

        env["VCCCHAT_DATABASE_PATH"] = str(database)

        env["VCCCHAT_MIGRATION_DATABASE_URL"] = (
            f"sqlite:///{database}"
        )

        log_path = Path(directory) / "server.log"

        try:

            print("Applying migrations...")

            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "alembic",
                    "upgrade",
                    "head"
                ],
                cwd=ROOT,
                env=env,
                check=True
            )

            with log_path.open("w") as log:

                print("Starting test server...")

                process = start_server(env, log)

                with httpx.Client(
                    base_url=BASE_URL,
                    timeout=30
                ) as client:

                    alice = create_user(client, "Alice")
                    bob = create_user(client, "Bob")

                    conversation = request(
                        client,
                        "POST",
                        "/conversations",
                        expected=201,
                        headers=alice["headers"],
                        json={
                            "type": "private",
                            "member_ids": [bob["id"]]
                        }
                    )

                    cid = conversation["id"]

                    payload = {
                        "client_message_id": str(uuid4()),
                        "content": "Persistent message",
                        "message_type": "text"
                    }

                    message = request(
                        client,
                        "POST",
                        f"/conversations/{cid}/messages",
                        expected=201,
                        headers=alice["headers"],
                        json=payload
                    )

                    mid = message["id"]

                    status = request(
                        client,
                        "POST",
                        f"/messages/{mid}/read",
                        headers=bob["headers"]
                    )

                    assert status["status"] == "read"

                    second = request(
                        client,
                        "POST",
                        f"/conversations/{cid}/messages",
                        expected=201,
                        headers=alice["headers"],
                        json={
                            "client_message_id": str(uuid4()),
                            "content": "Deleted persistent message",
                            "message_type": "text"
                        }
                    )

                    deleted = request(
                        client,
                        "DELETE",
                        f"/messages/{second['id']}",
                        headers=alice["headers"]
                    )

                    assert deleted["content"] is None
                    assert deleted["deleted_at"] is not None

                    print("Initial data created.")

                print("Stopping first server...")

                stop_server(process)

                process = None

                print("Restarting server...")

                process = start_server(env, log)

                with httpx.Client(
                    base_url=BASE_URL,
                    timeout=30
                ) as client:

                    login(client, alice)
                    login(client, bob)

                    stored = request(
                        client,
                        "GET",
                        f"/conversations/{cid}",
                        headers=alice["headers"]
                    )

                    assert stored == conversation

                    stored = request(
                        client,
                        "GET",
                        f"/messages/{mid}",
                        headers=bob["headers"]
                    )

                    assert stored == message

                    statuses = request(
                        client,
                        "GET",
                        f"/messages/{mid}/status",
                        headers=alice["headers"]
                    )

                    assert statuses == [status]

                    stored_deleted = request(
                        client,
                        "GET",
                        f"/messages/{second['id']}",
                        headers=bob["headers"]
                    )

                    assert stored_deleted == deleted

                    retry = request(
                        client,
                        "POST",
                        f"/conversations/{cid}/messages",
                        headers=alice["headers"],
                        json=payload
                    )

                    assert retry == message

                    history = request(
                        client,
                        "GET",
                        f"/conversations/{cid}/messages",
                        headers=bob["headers"]
                    )

                    assert len(history["items"]) == 2

                    assert {
                        item["id"]
                        for item in history["items"]
                    } == {
                        mid,
                        second["id"]
                    }

                    print("Conversation persistence: OK")
                    print("Message persistence: OK")
                    print("Read status persistence: OK")
                    print("Soft delete persistence: OK")
                    print("Idempotency after restart: OK")
                    print("History persistence: OK")

                stop_server(process)

                process = None

            connection = sqlite3.connect(database)

            try:

                assert connection.execute(
                    "PRAGMA integrity_check"
                ).fetchall() == [("ok",)]

                assert connection.execute(
                    "PRAGMA foreign_key_check"
                ).fetchall() == []

            finally:

                connection.close()

            print("Database integrity: OK")

            print()
            print("RESTART PERSISTENCE TEST PASSED")

        except BaseException:

            stop_server(process)

            process = None

            if log_path.exists():
                print(log_path.read_text()[-12000:])

            raise

        finally:

            stop_server(process)


if __name__ == "__main__":
    main()
