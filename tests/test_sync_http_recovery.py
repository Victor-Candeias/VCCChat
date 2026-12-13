import httpx
import pytest

from tests.sync_cursor_helpers import (
    bind_isolated_cursor_key,
    isolated_cursor_sequence
)

from tests.test_sync_atomicity import (
    OPERATIONS,
    inject_failure,
    prepare_operation,
    snapshot_database,
    assert_integrity
)

from tests.test_sync_checkpoint import (
    checkpoint
)

from tests.test_sync_feed import (
    get_page
)

from tests.test_sync_retention_integration import (
    create_accounts,
    read_state
)

from tests.test_sync_restart import (
    restartable_server
)


CASES = [
    (operation, event_type, False)
    for operation, event_type in OPERATIONS.items()
] + [
    ("message_created", None, True)
]


def assert_keepalive(client):

    first = client.get(
        "/api/v1/health"
    )

    second = client.get(
        "/api/v1/health"
    )

    assert first.status_code == 200

    assert second.status_code == 200

    assert first.http_version == "HTTP/1.1"

    assert second.http_version == "HTTP/1.1"

    first_stream = first.extensions.get(
        "network_stream"
    )

    second_stream = second.extensions.get(
        "network_stream"
    )

    assert first_stream is not None

    assert first_stream is second_stream, (
        "HTTP connection was not reused"
    )


@pytest.mark.parametrize(
    "operation,failed_event,fail_state",
    CASES,
    ids=[
        "conversation-created",
        "member-added",
        "member-removed",
        "message-created",
        "message-delivered",
        "message-read",
        "message-deleted",
        "sync-state-update"
    ]
)
def test_http_keepalive_after_rollback(
    restartable_server,
    operation,
    failed_event,
    fail_state
):

    start, database, environment = (
        restartable_server
    )

    with start() as (bootstrap_client, _):

        base_url = str(
            bootstrap_client.base_url
        )

        assert base_url.startswith(
            "http://127.0.0.1:"
        )

        # Use a real persistent HTTP client.
        # Do not recreate it after a failed request.
        # Do not enable automatic connection retries.

        limits = httpx.Limits(
            max_connections=1,
            max_keepalive_connections=1,
            keepalive_expiry=60
        )

        with httpx.Client(
            base_url=base_url,
            timeout=30,
            limits=limits,
            trust_env=False
        ) as client:

            bind_isolated_cursor_key(
                client,
                environment
            )

            accounts = create_accounts(
                client
            )

            request, expected_status = (
                prepare_operation(
                    client,
                    accounts,
                    operation
                )
            )

            user = accounts["alice"]

            cursor = checkpoint(
                client,
                user
            )

            before = snapshot_database(
                database
            )

            before_state = read_state(
                database
            )

            assert_keepalive(client)

            observed_errors = []

            with inject_failure(
                database,
                event_type=failed_event,
                fail_state=fail_state
            ):

                for attempt in range(2):

                    response = request()

                    expected_error_status = (
                        500
                        if operation in (
                            "member_removed",
                            "message_delivered",
                            "message_read",
                            "message_deleted"
                        )
                        else 409
                    )

                    assert response.status_code == (
                        expected_error_status
                    ), response.text

                    if expected_error_status == 500:

                        assert response.json() == {
                            "detail": "Internal database error"
                        }

                        assert response.headers[
                            "Cache-Control"
                        ] == "no-store"

                        assert response.headers[
                            "Content-Type"
                        ].startswith("application/json")

                    observed_errors.append(
                        response.status_code
                    )

                    # Immediately reuse the same client.
                    # Any transport exception must fail
                    # the test. No manual retry.

                    page = get_page(
                        client,
                        user,
                        cursor
                    )

                    assert page["items"] == []

                    assert not page["has_more"]

                    assert isolated_cursor_sequence(
                        client,
                        user,
                        page["next_cursor"]
                    ) == before_state[0]

                    assert snapshot_database(
                        database
                    ) == before

                    assert read_state(
                        database
                    ) == before_state

            print(
                f"Operation: {operation}; "
                f"injected failures: {observed_errors}; "
                f"state failure: {fail_state}"
            )

            # The failure trigger has been removed.
            # Repeat the original operation using
            # the same HTTP client.

            response = request()

            assert response.status_code == (
                expected_status
            ), response.text

            after_state = read_state(
                database
            )

            assert after_state[0] > (
                before_state[0]
            )

            assert after_state[1] == (
                before_state[1]
            )

            page = get_page(
                client,
                user,
                cursor
            )

            events = [
                item
                for item in page["items"]
                if item["event_type"] == (
                    OPERATIONS[operation]
                )
            ]

            assert len(events) == 1

            assert not page["has_more"]

            assert isolated_cursor_sequence(
                client,
                user,
                page["next_cursor"]
            ) == after_state[0]

            # Confirm that keep-alive still works
            # after both failures and recovery.

            assert_keepalive(client)

            assert_integrity(database)
