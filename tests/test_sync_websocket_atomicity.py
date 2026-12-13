import asyncio

from contextlib import AsyncExitStack

import pytest

from websockets.asyncio.client import connect

from tests.test_websocket_auth import (
    auth_headers,
    receive_event
)

from tests.test_realtime_messages import (
    headers,
    create_conversation,
    send_message,
    ready,
    assert_no_event
)

from tests.test_sync_checkpoint import (
    checkpoint
)

from tests.test_sync_feed import (
    get_page
)

from tests.sync_cursor_helpers import (
    isolated_cursor_sequence
)

from tests.test_sync_atomicity import (
    inject_failure,
    prepare_operation,
    snapshot_database,
    assert_integrity
)

from tests.test_sync_retention_integration import (
    create_accounts,
    read_state
)

from tests.test_sync_restart import (
    restartable_server
)


CASES = [
    (
        "message_created",
        "message.created",
        False
    ),
    (
        "message_delivered",
        "message.delivered",
        False
    ),
    (
        "message_read",
        "message.read",
        False
    ),
    (
        "message_deleted",
        "message.deleted",
        False
    ),
    (
        "message_created",
        None,
        True
    ),
    (
        "implicit_read",
        "message.delivered",
        False
    ),
    (
        "implicit_read",
        "message.read",
        False
    )
]


def open_isolated_socket(client, user):

    base_url = str(client.base_url).rstrip("/")

    assert base_url.startswith(
        "http://127.0.0.1:"
    )

    url = (
        base_url.replace(
            "http://",
            "ws://",
            1
        )
        + "/api/v1/ws"
    )

    return connect(
        url,
        additional_headers=auth_headers(
            user["access_token"]
        ),
        open_timeout=10,
        close_timeout=3,
        proxy=None
    )


def prepare_implicit_read(client, accounts):

    alice = accounts["alice"]

    bob = accounts["bob"]

    charlie = accounts["charlie"]

    conversation = create_conversation(
        client,
        alice,
        [bob, charlie],
        group=True
    )

    message = send_message(
        client,
        alice,
        conversation
    )

    # No previous delivery acknowledgement.

    def request():

        return client.post(
            f"/api/v1/messages/{message['id']}/read",
            headers=headers(bob)
        )

    return request, 200


def expected_persistent_events(operation, name):

    if operation == "implicit_read":

        if name == "charlie":

            return []

        return [
            "message.delivered",
            "message.read"
        ]

    event_type = operation.replace(
        "_",
        "."
    )

    if (
        operation in (
            "message_delivered",
            "message_read"
        )
        and name == "charlie"
    ):

        return []

    return [event_type]


@pytest.mark.parametrize(
    "operation,failed_event,fail_state",
    CASES,
    ids=[
        "create-rollback",
        "delivery-rollback",
        "read-rollback",
        "delete-rollback",
        "state-update-rollback",
        "implicit-delivery-rollback",
        "implicit-read-rollback"
    ]
)
def test_websocket_transaction_atomicity(
    restartable_server,
    operation,
    failed_event,
    fail_state
):

    start, database, environment = (
        restartable_server
    )

    # Avoid periodic server heartbeat interference
    # during these short transactional scenarios.

    environment[
        "VCCCHAT_HEARTBEAT_INTERVAL"
    ] = "120"

    with start() as (client, _):

        accounts = create_accounts(client)

        if operation == "implicit_read":

            request, expected_status = (
                prepare_implicit_read(
                    client,
                    accounts
                )
            )

            expected_event = "message.read"

        else:

            request, expected_status = (
                prepare_operation(
                    client,
                    accounts,
                    operation
                )
            )

            expected_event = operation.replace(
                "_",
                "."
            )

        cursors = {
            name: checkpoint(client, user)
            for name, user in accounts.items()
        }

        before = snapshot_database(database)

        before_state = read_state(database)

        async def run():

            async with AsyncExitStack() as stack:

                sockets = {}

                for name, user in accounts.items():

                    socket = (
                        await stack.enter_async_context(
                            open_isolated_socket(
                                client,
                                user
                            )
                        )
                    )

                    await ready(socket)

                    sockets[name] = socket

                # Confirm that all sockets are ready
                # and no previous events are pending.

                for socket in sockets.values():

                    await assert_no_event(socket)

                # Force a transaction failure.

                with inject_failure(
                    database,
                    event_type=failed_event,
                    fail_state=fail_state
                ):

                    response = await asyncio.to_thread(
                        request
                    )

                    assert response.status_code in (
                        409,
                        500
                    ), response.text

                    assert snapshot_database(
                        database
                    ) == before

                    assert read_state(
                        database
                    ) == before_state

                    # A pong confirms the connection
                    # remains alive and that no message
                    # event preceded the response.

                    for socket in sockets.values():

                        await assert_no_event(socket)

                    # Confirm that no persistent event
                    # was exposed to any participant.

                    for name, user in accounts.items():

                        page = await asyncio.to_thread(
                            get_page,
                            client,
                            user,
                            cursors[name]
                        )

                        assert page["items"] == []

                        assert not page["has_more"]

                        assert isolated_cursor_sequence(
                            client,
                            user,
                            page["next_cursor"]
                        ) == isolated_cursor_sequence(
                            client,
                            user,
                            cursors[name]
                        )

                # The failure trigger has been removed.
                # Retry the same operation.

                response = await asyncio.to_thread(
                    request
                )

                assert response.status_code == (
                    expected_status
                ), response.text

                result = response.json()

                if expected_event in (
                    "message.created",
                    "message.deleted"
                ):

                    recipients = {
                        "alice",
                        "bob",
                        "charlie"
                    }

                else:

                    recipients = {
                        "alice",
                        "bob"
                    }

                received_event_ids = set()

                for name, socket in sockets.items():

                    if name not in recipients:

                        await assert_no_event(socket)

                        continue

                    event = await receive_event(
                        socket
                    )

                    assert event["type"] == (
                        expected_event
                    )

                    assert event["event_id"]

                    assert event["timestamp"]

                    assert event["data"] == result

                    received_event_ids.add(
                        event["event_id"]
                    )

                    if expected_event == (
                        "message.deleted"
                    ):

                        assert event["data"][
                            "content"
                        ] is None

                        assert event["data"][
                            "deleted_at"
                        ] is not None

                # All authorized devices receive
                # the same published event.

                assert len(
                    received_event_ids
                ) == 1

                # Ensure no additional notification
                # was published for this operation.

                for socket in sockets.values():

                    await assert_no_event(socket)

                after_state = read_state(database)

                assert after_state[0] > (
                    before_state[0]
                )

                assert after_state[1] == (
                    before_state[1]
                )

                message_id = (
                    result["id"]
                    if expected_event in (
                        "message.created",
                        "message.deleted"
                    )
                    else result["message_id"]
                )

                # Verify the WebSocket event is
                # backed by committed sync events.

                for name, user in accounts.items():

                    page = await asyncio.to_thread(
                        get_page,
                        client,
                        user,
                        cursors[name]
                    )

                    assert [
                        item["event_type"]
                        for item in page["items"]
                    ] == expected_persistent_events(
                        operation,
                        name
                    )

                    assert all(
                        item["message_id"] == message_id
                        for item in page["items"]
                    )

                    assert not page["has_more"]

                    assert isolated_cursor_sequence(
                        client,
                        user,
                        page["next_cursor"]
                    ) == after_state[0]

                # Validate database integrity after
                # failure and successful recovery.

                assert_integrity(database)

        asyncio.run(run())
