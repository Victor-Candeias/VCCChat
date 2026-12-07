from uuid import uuid4

from tests.test_conversations import (
    client,
    users,
    private_conversation,
    group_conversation
)


PREFIX = "/api/v1"


def message_payload(content="Hello VCCChat"):

    return {
        "client_message_id": str(uuid4()),
        "content": content,
        "message_type": "text"
    }


def message_url(conversation):

    return (
        f"{PREFIX}/conversations/"
        f"{conversation['id']}/messages"
    )


def test_m01_send_private_message(
    client, users, private_conversation
):

    payload = message_payload()

    response = client.post(
        message_url(private_conversation),
        headers=users["alice"]["headers"],
        json=payload
    )

    assert response.status_code == 201, response.text

    data = response.json()

    assert data["id"]
    assert data["content"] == payload["content"]
    assert data["sender_id"] == users["alice"]["id"]
    assert data["conversation_id"] == private_conversation["id"]
    assert data["client_message_id"] == payload["client_message_id"]
    assert data["deleted_at"] is None


def test_m02_send_group_message(
    client, users, group_conversation
):

    response = client.post(
        message_url(group_conversation),
        headers=users["bob"]["headers"],
        json=message_payload()
    )

    assert response.status_code == 201, response.text
    assert response.json()["sender_id"] == users["bob"]["id"]


def test_m03_duplicate_message(
    client, users, private_conversation
):

    payload = message_payload()

    url = message_url(private_conversation)

    headers = users["alice"]["headers"]

    first = client.post(
        url,
        headers=headers,
        json=payload
    )

    second = client.post(
        url,
        headers=headers,
        json=payload
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 200, second.text

    assert first.json()["id"] == second.json()["id"]


def test_m04_duplicate_id_conflict(
    client, users, private_conversation
):

    payload = message_payload()

    url = message_url(private_conversation)

    headers = users["alice"]["headers"]

    first = client.post(
        url,
        headers=headers,
        json=payload
    )

    payload["content"] = "Different content"

    second = client.post(
        url,
        headers=headers,
        json=payload
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text


def test_m05_external_user(
    client, users, private_conversation
):

    response = client.post(
        message_url(private_conversation),
        headers=users["charlie"]["headers"],
        json=message_payload()
    )

    assert response.status_code == 404, response.text


def test_m06_without_authentication(
    client, private_conversation
):

    response = client.post(
        message_url(private_conversation),
        json=message_payload()
    )

    assert response.status_code == 401, response.text


def test_m07_empty_message(
    client, users, private_conversation
):

    response = client.post(
        message_url(private_conversation),
        headers=users["alice"]["headers"],
        json=message_payload("   ")
    )

    assert response.status_code == 422, response.text


def test_m08_message_too_long(
    client, users, private_conversation
):

    response = client.post(
        message_url(private_conversation),
        headers=users["alice"]["headers"],
        json=message_payload("A" * 10001)
    )

    assert response.status_code == 422, response.text


def test_m09_unsupported_message_type(
    client, users, private_conversation
):

    payload = message_payload()
    payload["message_type"] = "image"

    response = client.post(
        message_url(private_conversation),
        headers=users["alice"]["headers"],
        json=payload
    )

    assert response.status_code == 422, response.text


def test_m10_duplicate_id_other_conversation(
    client, users,
    private_conversation, group_conversation
):

    payload = message_payload()

    headers = users["alice"]["headers"]

    first = client.post(
        message_url(private_conversation),
        headers=headers,
        json=payload
    )

    second = client.post(
        message_url(group_conversation),
        headers=headers,
        json=payload
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text


def send_test_message(
    client,
    user,
    conversation,
    content="Test message"
):

    response = client.post(
        message_url(conversation),
        headers=user["headers"],
        json=message_payload(content)
    )

    assert response.status_code == 201, response.text

    return response.json()


def test_m11_get_message(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200, response.text
    assert response.json() == message


def test_m12_recipient_get_message(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=users["bob"]["headers"]
    )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == message["id"]


def test_m13_external_user_get_message(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=users["charlie"]["headers"]
    )

    assert response.status_code == 404, response.text


def test_m14_message_not_found(client, users):

    response = client.get(
        f"{PREFIX}/messages/{uuid4()}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 404, response.text


def test_m15_get_message_without_auth(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    response = client.get(
        f"{PREFIX}/messages/{message['id']}"
    )

    assert response.status_code == 401, response.text


def test_m16_empty_history(
    client, users, group_conversation
):

    response = client.get(
        message_url(group_conversation),
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200, response.text

    assert response.json() == {
        "items": [],
        "next_cursor": None,
        "has_more": False
    }


def test_m17_message_history(
    client, users, group_conversation
):

    messages = []

    for index in range(5):

        messages.append(
            send_test_message(
                client,
                users["alice"],
                group_conversation,
                f"Message {index}"
            )
        )

    response = client.get(
        message_url(group_conversation),
        headers=users["bob"]["headers"]
    )

    assert response.status_code == 200, response.text

    data = response.json()

    assert len(data["items"]) == 5

    assert [
        item["id"]
        for item in data["items"]
    ] == [
        item["id"]
        for item in reversed(messages)
    ]

    assert data["has_more"] is False
    assert data["next_cursor"] is None


def test_m18_cursor_pagination(
    client, users, group_conversation
):

    messages = []

    for index in range(7):

        messages.append(
            send_test_message(
                client,
                users["alice"],
                group_conversation,
                f"Pagination message {index}"
            )
        )

    url = message_url(group_conversation)

    headers = users["bob"]["headers"]

    received_ids = []

    cursor = None

    page_sizes = []

    for page_number in range(3):

        params = {
            "limit": 3
        }

        if cursor is not None:
            params["cursor"] = cursor

        response = client.get(
            url,
            headers=headers,
            params=params
        )

        assert response.status_code == 200, response.text

        data = response.json()

        page_sizes.append(
            len(data["items"])
        )

        received_ids.extend([
            item["id"]
            for item in data["items"]
        ])

        cursor = data["next_cursor"]

        if page_number < 2:
            assert data["has_more"] is True
            assert cursor is not None
        else:
            assert data["has_more"] is False
            assert cursor is None

    assert page_sizes == [3, 3, 1]

    assert received_ids == [
        item["id"]
        for item in reversed(messages)
    ]

    assert len(set(received_ids)) == 7


def test_m19_new_message_during_pagination(
    client, users, group_conversation
):

    for index in range(5):

        send_test_message(
            client,
            users["alice"],
            group_conversation,
            f"Message {index}"
        )

    url = message_url(group_conversation)

    headers = users["bob"]["headers"]

    first = client.get(
        url,
        headers=headers,
        params={"limit": 3}
    )

    assert first.status_code == 200, first.text

    first_data = first.json()

    new_message = send_test_message(
        client,
        users["alice"],
        group_conversation,
        "New message during pagination"
    )

    second = client.get(
        url,
        headers=headers,
        params={
            "limit": 3,
            "cursor": first_data["next_cursor"]
        }
    )

    assert second.status_code == 200, second.text

    second_data = second.json()

    first_ids = {
        item["id"]
        for item in first_data["items"]
    }

    second_ids = {
        item["id"]
        for item in second_data["items"]
    }

    assert len(first_ids) == 3
    assert len(second_ids) == 2

    assert first_ids.isdisjoint(second_ids)

    assert new_message["id"] not in second_ids

    assert second_data["has_more"] is False


def test_m20_invalid_cursor(
    client, users, group_conversation
):

    response = client.get(
        message_url(group_conversation),
        headers=users["alice"]["headers"],
        params={
            "cursor": "invalid-cursor"
        }
    )

    assert response.status_code == 400, response.text


def test_m21_invalid_limits(
    client, users, group_conversation
):

    for limit in (0, -1, 101):

        response = client.get(
            message_url(group_conversation),
            headers=users["alice"]["headers"],
            params={
                "limit": limit
            }
        )

        assert response.status_code == 422, response.text


def test_m22_external_user_history(
    client, users, private_conversation
):

    response = client.get(
        message_url(private_conversation),
        headers=users["charlie"]["headers"]
    )

    assert response.status_code == 404, response.text


def test_m23_history_without_auth(
    client, private_conversation
):

    response = client.get(
        message_url(private_conversation)
    )

    assert response.status_code == 401, response.text


def test_m24_cursor_from_other_conversation(
    client, users,
    private_conversation,
    group_conversation
):

    for index in range(2):

        send_test_message(
            client,
            users["alice"],
            group_conversation,
            f"Group message {index}"
        )

    response = client.get(
        message_url(group_conversation),
        headers=users["alice"]["headers"],
        params={"limit": 1}
    )

    assert response.status_code == 200, response.text

    cursor = response.json()["next_cursor"]

    assert cursor is not None

    response = client.get(
        message_url(private_conversation),
        headers=users["alice"]["headers"],
        params={"cursor": cursor}
    )

    assert response.status_code == 400, response.text


def test_m25_removed_member_history(
    client, users, group_conversation
):

    send_test_message(
        client,
        users["alice"],
        group_conversation
    )

    cid = group_conversation["id"]
    uid = users["bob"]["id"]

    response = client.delete(
        f"{PREFIX}/conversations/{cid}/members/{uid}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200, response.text

    response = client.get(
        message_url(group_conversation),
        headers=users["bob"]["headers"]
    )

    assert response.status_code == 404, response.text


def status_url(message, action="status"):

    return (
        f"{PREFIX}/messages/"
        f"{message['id']}/{action}"
    )


def acknowledge(
    client,
    user,
    message,
    action,
    expected=200
):

    response = client.post(
        status_url(message, action),
        headers=user["headers"]
    )

    assert response.status_code == expected, response.text

    return response.json()


def get_statuses(
    client,
    user,
    message,
    expected=200
):

    response = client.get(
        status_url(message),
        headers=user["headers"]
    )

    assert response.status_code == expected, response.text

    return response.json()


def test_m26_initial_message_status(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    statuses = get_statuses(
        client,
        users["alice"],
        message
    )

    assert len(statuses) == 1

    status = statuses[0]

    assert status["user_id"] == users["bob"]["id"]
    assert status["status"] == "sent"
    assert status["delivered_at"] is None
    assert status["read_at"] is None


def test_m27_confirm_delivery(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    status = acknowledge(
        client,
        users["bob"],
        message,
        "delivered"
    )

    assert status["status"] == "delivered"
    assert status["delivered_at"] is not None
    assert status["read_at"] is None

    stored = get_statuses(
        client,
        users["alice"],
        message
    )

    assert stored[0] == status


def test_m28_confirm_read(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    delivered = acknowledge(
        client,
        users["bob"],
        message,
        "delivered"
    )

    read = acknowledge(
        client,
        users["bob"],
        message,
        "read"
    )

    assert read["status"] == "read"
    assert read["read_at"] is not None

    assert (
        read["delivered_at"]
        == delivered["delivered_at"]
    )

    assert get_statuses(
        client,
        users["alice"],
        message
    )[0] == read


def test_m29_read_without_delivery(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    status = acknowledge(
        client,
        users["bob"],
        message,
        "read"
    )

    assert status["status"] == "read"
    assert status["delivered_at"] is not None
    assert status["read_at"] is not None

    assert (
        status["delivered_at"]
        == status["read_at"]
    )


def test_m30_duplicate_delivery(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    first = acknowledge(
        client, users["bob"],
        message, "delivered"
    )

    second = acknowledge(
        client, users["bob"],
        message, "delivered"
    )

    assert first == second


def test_m31_duplicate_read(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    first = acknowledge(
        client, users["bob"],
        message, "read"
    )

    second = acknowledge(
        client, users["bob"],
        message, "read"
    )

    assert first == second


def test_m32_status_cannot_regress(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    read = acknowledge(
        client, users["bob"],
        message, "read"
    )

    delivered = acknowledge(
        client, users["bob"],
        message, "delivered"
    )

    assert delivered == read
    assert delivered["status"] == "read"


def test_m33_group_recipient_statuses(
    client, users, group_conversation
):

    cid = group_conversation["id"]

    response = client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["alice"]["headers"],
        json={
            "user_id": users["charlie"]["id"]
        }
    )

    assert response.status_code == 201, response.text

    message = send_test_message(
        client,
        users["alice"],
        group_conversation
    )

    statuses = get_statuses(
        client,
        users["alice"],
        message
    )

    assert len(statuses) == 2

    assert {
        item["user_id"] for item in statuses
    } == {
        users["bob"]["id"],
        users["charlie"]["id"]
    }

    assert all(
        item["status"] == "sent"
        for item in statuses
    )

    acknowledge(
        client, users["bob"],
        message, "read"
    )

    acknowledge(
        client, users["charlie"],
        message, "delivered"
    )

    statuses = get_statuses(
        client,
        users["alice"],
        message
    )

    states = {
        item["user_id"]: item["status"]
        for item in statuses
    }

    assert states[users["bob"]["id"]] == "read"

    assert (
        states[users["charlie"]["id"]]
        == "delivered"
    )


def test_m34_sender_cannot_acknowledge(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    for action in ("delivered", "read"):

        acknowledge(
            client,
            users["alice"],
            message,
            action,
            expected=403
        )


def test_m35_external_user_status(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    for action in ("delivered", "read"):

        acknowledge(
            client,
            users["charlie"],
            message,
            action,
            expected=404
        )

    get_statuses(
        client,
        users["charlie"],
        message,
        expected=404
    )


def test_m36_status_without_auth(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    for action in ("delivered", "read"):

        response = client.post(
            status_url(message, action)
        )

        assert response.status_code == 401, response.text

    response = client.get(
        status_url(message)
    )

    assert response.status_code == 401, response.text


def test_m37_recipient_status_privacy(
    client, users, group_conversation
):

    cid = group_conversation["id"]

    response = client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["alice"]["headers"],
        json={
            "user_id": users["charlie"]["id"]
        }
    )

    assert response.status_code == 201, response.text

    message = send_test_message(
        client,
        users["alice"],
        group_conversation
    )

    statuses = get_statuses(
        client,
        users["bob"],
        message
    )

    assert len(statuses) == 1

    assert (
        statuses[0]["user_id"]
        == users["bob"]["id"]
    )


def test_m38_removed_member_status(
    client, users, group_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        group_conversation
    )

    cid = group_conversation["id"]
    uid = users["bob"]["id"]

    response = client.delete(
        f"{PREFIX}/conversations/{cid}/members/{uid}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200, response.text

    for action in ("delivered", "read"):

        acknowledge(
            client,
            users["bob"],
            message,
            action,
            expected=404
        )

    get_statuses(
        client,
        users["bob"],
        message,
        expected=404
    )


def test_m39_new_member_old_message(
    client, users, group_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        group_conversation
    )

    cid = group_conversation["id"]

    response = client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["alice"]["headers"],
        json={
            "user_id": users["charlie"]["id"]
        }
    )

    assert response.status_code == 201, response.text

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=users["charlie"]["headers"]
    )

    assert response.status_code == 200, response.text

    for action in ("delivered", "read"):

        acknowledge(
            client,
            users["charlie"],
            message,
            action,
            expected=403
        )

    assert get_statuses(
        client,
        users["charlie"],
        message
    ) == []


def test_m40_status_message_not_found(
    client, users
):

    message = {
        "id": str(uuid4())
    }

    for action in ("delivered", "read"):

        acknowledge(
            client,
            users["alice"],
            message,
            action,
            expected=404
        )

    get_statuses(
        client,
        users["alice"],
        message,
        expected=404
    )


def delete_test_message(
    client,
    user,
    message,
    expected=200
):

    response = client.delete(
        f"{PREFIX}/messages/{message['id']}",
        headers=user["headers"]
    )

    assert response.status_code == expected, response.text

    return response.json()


def test_m41_delete_private_message(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    deleted = delete_test_message(
        client,
        users["alice"],
        message
    )

    assert deleted["id"] == message["id"]
    assert deleted["content"] is None
    assert deleted["deleted_at"] is not None
    assert deleted["created_at"] == message["created_at"]


def test_m42_delete_group_message(
    client, users, group_conversation
):

    message = send_test_message(
        client,
        users["bob"],
        group_conversation
    )

    deleted = delete_test_message(
        client,
        users["bob"],
        message
    )

    assert deleted["content"] is None
    assert deleted["deleted_at"] is not None


def test_m43_duplicate_delete(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    first = delete_test_message(
        client, users["alice"], message
    )

    second = delete_test_message(
        client, users["alice"], message
    )

    assert first == second


def test_m44_recipient_cannot_delete(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    delete_test_message(
        client,
        users["bob"],
        message,
        expected=403
    )

    response = client.get(
        f"{PREFIX}/messages/{message['id']}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200
    assert response.json() == message


def test_m45_group_owner_cannot_delete_other_message(
    client, users, group_conversation
):

    message = send_test_message(
        client,
        users["bob"],
        group_conversation
    )

    delete_test_message(
        client,
        users["alice"],
        message,
        expected=403
    )


def test_m46_external_user_cannot_delete(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    delete_test_message(
        client,
        users["charlie"],
        message,
        expected=404
    )


def test_m47_delete_without_authentication(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    response = client.delete(
        f"{PREFIX}/messages/{message['id']}"
    )

    assert response.status_code == 401, response.text


def test_m48_delete_nonexistent_message(
    client, users
):

    message = {
        "id": str(uuid4())
    }

    delete_test_message(
        client,
        users["alice"],
        message,
        expected=404
    )


def test_m49_deleted_message_content_hidden(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation,
        "Content to hide"
    )

    deleted = delete_test_message(
        client,
        users["alice"],
        message
    )

    for username in ("alice", "bob"):

        response = client.get(
            f"{PREFIX}/messages/{message['id']}",
            headers=users[username]["headers"]
        )

        assert response.status_code == 200
        assert response.json() == deleted
        assert response.json()["content"] is None


def test_m50_deleted_message_in_history(
    client, users, group_conversation
):

    first = send_test_message(
        client,
        users["alice"],
        group_conversation,
        "First message"
    )

    second = send_test_message(
        client,
        users["alice"],
        group_conversation,
        "Message to delete"
    )

    delete_test_message(
        client,
        users["alice"],
        second
    )

    response = client.get(
        message_url(group_conversation),
        headers=users["bob"]["headers"]
    )

    assert response.status_code == 200

    items = response.json()["items"]

    assert len(items) == 2

    messages = {
        item["id"]: item for item in items
    }

    assert messages[first["id"]]["content"] == "First message"
    assert messages[second["id"]]["content"] is None

    assert (
        messages[second["id"]]["deleted_at"]
        is not None
    )


def test_m51_deleted_message_cannot_be_acknowledged(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    delete_test_message(
        client,
        users["alice"],
        message
    )

    for action in ("delivered", "read"):

        acknowledge(
            client,
            users["bob"],
            message,
            action,
            expected=409
        )

    statuses = get_statuses(
        client,
        users["alice"],
        message
    )

    assert statuses[0]["status"] == "sent"


def test_m52_deleted_message_preserves_status(
    client, users, private_conversation
):

    message = send_test_message(
        client,
        users["alice"],
        private_conversation
    )

    acknowledge(
        client,
        users["bob"],
        message,
        "read"
    )

    before = get_statuses(
        client,
        users["alice"],
        message
    )

    delete_test_message(
        client,
        users["alice"],
        message
    )

    after = get_statuses(
        client,
        users["alice"],
        message
    )

    assert before == after
    assert after[0]["status"] == "read"


def test_m53_deleted_message_retry(
    client, users, private_conversation
):

    payload = message_payload(
        "Original message"
    )

    url = message_url(
        private_conversation
    )

    headers = users["alice"]["headers"]

    first = client.post(
        url,
        headers=headers,
        json=payload
    )

    assert first.status_code == 201

    message = first.json()

    deleted = delete_test_message(
        client,
        users["alice"],
        message
    )

    retry = client.post(
        url,
        headers=headers,
        json=payload
    )

    assert retry.status_code == 200
    assert retry.json() == deleted
    assert retry.json()["content"] is None

    payload["content"] = "Changed content"

    conflict = client.post(
        url,
        headers=headers,
        json=payload
    )

    assert conflict.status_code == 409


def test_m54_removed_sender_cannot_delete(
    client, users, group_conversation
):

    message = send_test_message(
        client,
        users["bob"],
        group_conversation
    )

    cid = group_conversation["id"]
    uid = users["bob"]["id"]

    response = client.delete(
        f"{PREFIX}/conversations/{cid}/members/{uid}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200

    delete_test_message(
        client,
        users["bob"],
        message,
        expected=404
    )


def test_m55_soft_delete_database_persistence(
    client, users, private_conversation
):

    import os
    import sqlite3

    from pathlib import Path

    database = Path(
        os.environ["VCCCHAT_DATABASE_PATH"]
    ).resolve()

    production = (
        Path(__file__).resolve().parents[1]
        / "Server/data/vccchat.db"
    ).resolve()

    assert database != production
    assert database.is_file()

    content = "Persisted soft delete message"

    message = send_test_message(
        client,
        users["alice"],
        private_conversation,
        content
    )

    delete_test_message(
        client,
        users["alice"],
        message
    )

    connection = sqlite3.connect(
        database.as_uri() + "?mode=ro",
        uri=True
    )

    try:

        row = connection.execute(
            """
            SELECT content, deleted_at
            FROM messages
            WHERE id = ?
            """,
            (message["id"],)
        ).fetchone()

        assert row is not None
        assert row[0] == content
        assert row[1] is not None

        count = connection.execute(
            """
            SELECT COUNT(*)
            FROM message_status
            WHERE message_id = ?
            """,
            (message["id"],)
        ).fetchone()[0]

        assert count == 1

    finally:

        connection.close()
