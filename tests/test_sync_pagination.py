from tests.sync_cursor_helpers import read_test_generation

from Server.security.sync_cursor import (
    decode_sync_cursor
)

from tests.test_realtime_messages import (
    client,
    accounts,
    private_chat,
    group_chat,
    headers,
    send_message,
    create_conversation
)

from tests.test_sync_checkpoint import (
    checkpoint,
    read_sync_state
)

from tests.test_sync_feed import (
    get_page
)


def collect_pages(
    client,
    user,
    cursor,
    limit=1
):

    recovered = []

    for _ in range(100):

        page = get_page(
            client,
            user,
            cursor,
            limit=limit
        )

        previous = decode_sync_cursor(cursor, user['user_id'], generation_id=read_test_generation())

        current = decode_sync_cursor(page['next_cursor'], user['user_id'], generation_id=read_test_generation())

        assert current >= previous

        assert len(page["items"]) <= limit

        recovered.extend(page["items"])

        cursor = page["next_cursor"]

        if not page["has_more"]:

            return recovered, cursor

        assert current > previous

        assert len(page["items"]) == limit

    raise AssertionError(
        "Pagination did not terminate"
    )


def test_pagination_single_item(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    expected = []

    for _ in range(4):

        message = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        expected.append(message["id"])

    recovered, cursor = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    assert [
        item["message_id"]
        for item in recovered
    ] == expected

    page = get_page(
        client,
        user,
        cursor
    )

    assert page["items"] == []

    assert not page["has_more"]


def test_pagination_retry_same_cursor(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    for _ in range(3):

        send_message(
            client,
            accounts["alice"],
            private_chat
        )

    first = get_page(
        client,
        user,
        cursor,
        limit=2
    )

    retry = get_page(
        client,
        user,
        cursor,
        limit=2
    )

    assert ({k: v for k, v in first.items() if k != 'next_cursor'} == {k: v for k, v in retry.items() if k != 'next_cursor'} and decode_sync_cursor(first['next_cursor'], user['user_id'], generation_id=read_test_generation()) == decode_sync_cursor(retry['next_cursor'], user['user_id'], generation_id=read_test_generation()))

    assert first["has_more"]


def test_pagination_new_messages_during_read(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    expected = []

    for _ in range(3):

        message = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        expected.append(message["id"])

    first = get_page(
        client,
        user,
        cursor,
        limit=1
    )

    assert first["has_more"]

    for _ in range(2):

        message = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        expected.append(message["id"])

    remaining, _ = collect_pages(
        client,
        user,
        first["next_cursor"],
        limit=1
    )

    recovered = first["items"] + remaining

    assert [
        item["message_id"]
        for item in recovered
    ] == expected


def test_pagination_new_message_after_empty_page(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    empty = get_page(
        client,
        user,
        cursor
    )

    assert empty["items"] == []

    assert not empty["has_more"]

    message = send_message(
        client,
        accounts["alice"],
        private_chat
    )

    page = get_page(
        client,
        user,
        empty["next_cursor"]
    )

    assert len(page["items"]) == 1

    assert page["items"][0]["message_id"] == message["id"]


def test_pagination_multiple_conversations(
    client,
    accounts,
    private_chat,
    group_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    expected = []

    for conversation in (
        private_chat,
        group_chat,
        private_chat,
        group_chat
    ):

        message = send_message(
            client,
            accounts["alice"],
            conversation
        )

        expected.append(
            (
                conversation["id"],
                message["id"]
            )
        )

    recovered, _ = collect_pages(
        client,
        user,
        cursor,
        limit=2
    )

    assert [
        (
            item["conversation_id"],
            item["message_id"]
        )
        for item in recovered
    ] == expected


def test_pagination_ignores_unauthorized_gaps(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    external_chat = create_conversation(
        client,
        accounts["alice"],
        [accounts["charlie"]]
    )

    cursor = checkpoint(client, user)

    expected = []

    for _ in range(3):

        send_message(
            client,
            accounts["alice"],
            external_chat
        )

        message = send_message(
            client,
            accounts["alice"],
            private_chat
        )

        expected.append(message["id"])

    send_message(
        client,
        accounts["alice"],
        external_chat
    )

    recovered, cursor = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    assert [
        item["message_id"]
        for item in recovered
    ] == expected

    sequence, _ = read_sync_state()

    assert decode_sync_cursor(cursor, user['user_id'], generation_id=read_test_generation()) == sequence


def test_pagination_checkpoint_before_conversation(
    client,
    accounts
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    conversation = create_conversation(
        client,
        accounts["alice"],
        [user]
    )

    message = send_message(
        client,
        accounts["alice"],
        conversation
    )

    recovered, _ = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    assert [
        item["event_type"]
        for item in recovered
    ] == [
        "conversation.created",
        "message.created"
    ]

    assert all(
        item["conversation_id"] == conversation["id"]
        for item in recovered
    )

    assert recovered[-1]["message_id"] == message["id"]


def test_pagination_replay_old_cursor(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    original_cursor = checkpoint(client, user)

    for _ in range(3):

        send_message(
            client,
            accounts["alice"],
            private_chat
        )

    first, first_cursor = collect_pages(
        client,
        user,
        original_cursor,
        limit=1
    )

    second, second_cursor = collect_pages(
        client,
        user,
        original_cursor,
        limit=2
    )

    assert first == second

    assert decode_sync_cursor(first_cursor, user['user_id'], generation_id=read_test_generation()) == decode_sync_cursor(second_cursor, user['user_id'], generation_id=read_test_generation())

    assert len(first) == 3


def test_pagination_mixed_event_types(
    client,
    accounts,
    private_chat
):

    user = accounts["alice"]

    cursor = checkpoint(client, user)

    message = send_message(
        client,
        user,
        private_chat
    )

    for action in ("delivered", "read"):

        response = client.post(
            f"/api/v1/messages/{message['id']}/{action}",
            headers=headers(accounts["bob"])
        )

        assert response.status_code == 200, response.text

    response = client.delete(
        f"/api/v1/messages/{message['id']}",
        headers=headers(user)
    )

    assert response.status_code == 200, response.text

    recovered, _ = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    assert [
        item["event_type"]
        for item in recovered
    ] == [
        "message.created",
        "message.delivered",
        "message.read",
        "message.deleted"
    ]

    assert all(
        item["message_id"] == message["id"]
        for item in recovered
    )


def test_pagination_does_not_modify_sync_state(
    client,
    accounts,
    private_chat
):

    user = accounts["bob"]

    cursor = checkpoint(client, user)

    for _ in range(3):

        send_message(
            client,
            accounts["alice"],
            private_chat
        )

    before = read_sync_state()

    first, first_cursor = collect_pages(
        client,
        user,
        cursor,
        limit=1
    )

    second, second_cursor = collect_pages(
        client,
        user,
        cursor,
        limit=2
    )

    after = read_sync_state()

    assert before == after

    assert first == second

    assert decode_sync_cursor(first_cursor, user['user_id'], generation_id=read_test_generation()) == decode_sync_cursor(second_cursor, user['user_id'], generation_id=read_test_generation())
