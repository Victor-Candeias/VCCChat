#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cd "$ROOT_DIR"

source .venv/bin/activate

# Isolated JWT secret for automated tests
export JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(64))')"

export VCCCHAT_TEST_PORT=8001
export VCCCHAT_TEST_URL="http://127.0.0.1:${VCCCHAT_TEST_PORT}"

TEST_DIR="$(mktemp -d /tmp/vccchat-tests.XXXXXX)"

export VCCCHAT_DATABASE_PATH="${TEST_DIR}/vccchat_test.db"

export VCCCHAT_MIGRATION_DATABASE_URL="sqlite:///${VCCCHAT_DATABASE_PATH}"

SERVER_LOG="${TEST_DIR}/server.log"

SERVER_PID=""

cleanup() {

    local exit_code=$?

    trap - EXIT

    if [ -n "$SERVER_PID" ]; then

        echo
        echo "Stopping test server..."

        kill "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true

    fi

    if [ "$exit_code" -ne 0 ] && [ -f "$SERVER_LOG" ]; then

        echo
        echo "========================================"
        echo "TEST SERVER LOG"
        echo "========================================"

        tail -n 100 "$SERVER_LOG"

    fi

    echo "Removing temporary test environment..."

    rm -rf -- "$TEST_DIR"

    exit "$exit_code"

}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "========================================"
echo "VCCCHAT AUTOMATED TESTS"
echo "========================================"

echo "Test URL: $VCCCHAT_TEST_URL"
echo "Database: $VCCCHAT_DATABASE_PATH"

echo
echo "Checking test port..."

python - <<'PY'
import os
import socket

port = int(os.environ["VCCCHAT_TEST_PORT"])

with socket.socket() as sock:
    sock.setsockopt(
        socket.SOL_SOCKET,
        socket.SO_REUSEADDR,
        1
    )
    sock.bind(("127.0.0.1", port))

print("Test port available.")
PY

echo
echo "Validating database isolation..."

python - <<'PY'
import os
from pathlib import Path

from Server.database.connection import (
    DATABASE_PATH,
    DEFAULT_DATABASE_PATH
)

expected = Path(
    os.environ["VCCCHAT_DATABASE_PATH"]
).resolve()

assert DATABASE_PATH == expected
assert DATABASE_PATH != DEFAULT_DATABASE_PATH.resolve()

print("Database isolation confirmed.")
PY

echo
echo "Applying Alembic migrations..."

alembic upgrade head

echo
echo "Starting temporary test server..."

python -m uvicorn Server.main:app \
    --host 127.0.0.1 \
    --port "$VCCCHAT_TEST_PORT" \
    --workers 1 \
    > "$SERVER_LOG" 2>&1 &

SERVER_PID=$!

echo
echo "Waiting for test server..."

READY=0

for attempt in $(seq 1 60); do

    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
        echo "ERROR: Test server stopped unexpectedly."
        exit 1
    fi

    if curl --fail --silent --max-time 2 \
        "${VCCCHAT_TEST_URL}/api/v1/health/database" \
        > /dev/null; then

        READY=1
        break

    fi

    sleep 1

done

if [ "$READY" -ne 1 ]; then
    echo "ERROR: Test server did not start."
    exit 1
fi

echo
echo "Test server ready."

echo
echo "Running automated tests..."

if [ "$#" -eq 0 ]; then
    python -m pytest tests/ -v
else
    python -m pytest "$@"
fi

echo
echo "Checking test database integrity..."

sqlite3 "$VCCCHAT_DATABASE_PATH" "PRAGMA integrity_check;"

echo
echo "========================================"
echo "TESTS COMPLETED"
echo "========================================"
