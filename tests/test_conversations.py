import os
from uuid import uuid4

import httpx
import pytest


BASE_URL = os.environ.get("VCCCHAT_TEST_URL")

PREFIX = "/api/v1"


@pytest.fixture(scope="module")
def client():

    if not BASE_URL:
        pytest.fail(
            "VCCCHAT_TEST_URL must point to an isolated test server"
        )

    with httpx.Client(
        base_url=BASE_URL,
        timeout=30.0
    ) as instance:
        yield instance


def create_user(client, name):

    suffix = uuid4().hex[:12]

    username = f"test_{name}_{suffix}"
    password = f"Test!{uuid4().hex}"

    response = client.post(
        f"{PREFIX}/auth/register",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": password,
            "display_name": f"Test {name}"
        }
    )

    assert response.status_code == 201, response.text

    response = client.post(
        f"{PREFIX}/auth/login",
        json={
            "username": username,
            "password": password
        }
    )

    assert response.status_code == 200, response.text

    token = response.json()["access_token"]

    headers = {
        "Authorization": f"Bearer {token}"
    }

    response = client.get(
        f"{PREFIX}/users/me",
        headers=headers
    )

    assert response.status_code == 200, response.text

    return {
        "id": response.json()["id"],
        "headers": headers
    }


@pytest.fixture(scope="module")
def users(client):

    return {
        "alice": create_user(client, "alice"),
        "bob": create_user(client, "bob"),
        "charlie": create_user(client, "charlie")
    }


@pytest.fixture(scope="module")
def private_conversation(client, users):

    response = client.post(
        f"{PREFIX}/conversations",
        headers=users["alice"]["headers"],
        json={
            "type": "private",
            "member_ids": [users["bob"]["id"]]
        }
    )

    assert response.status_code == 201, response.text

    return response.json()


@pytest.fixture
def group_conversation(client, users):

    response = client.post(
        f"{PREFIX}/conversations",
        headers=users["alice"]["headers"],
        json={
            "type": "group",
            "name": f"Test Group {uuid4().hex[:8]}",
            "member_ids": [users["bob"]["id"]]
        }
    )

    assert response.status_code == 201, response.text

    return response.json()


def test_c01_create_private(private_conversation):

    assert private_conversation["type"] == "private"
    assert private_conversation["id"]


def test_c02_duplicate_private(
    client, users, private_conversation
):

    response = client.post(
        f"{PREFIX}/conversations",
        headers=users["alice"]["headers"],
        json={
            "type": "private",
            "member_ids": [users["bob"]["id"]]
        }
    )

    assert response.status_code == 201, response.text

    assert (
        response.json()["id"]
        == private_conversation["id"]
    )


def test_c03_list_conversations(
    client, users, private_conversation
):

    response = client.get(
        f"{PREFIX}/conversations",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200, response.text

    ids = [item["id"] for item in response.json()]

    assert private_conversation["id"] in ids


def test_c04_get_conversation(
    client, users, private_conversation
):

    cid = private_conversation["id"]

    response = client.get(
        f"{PREFIX}/conversations/{cid}",
        headers=users["bob"]["headers"]
    )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == cid


def test_c05_list_members(
    client, users, private_conversation
):

    cid = private_conversation["id"]

    response = client.get(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200, response.text

    member_ids = {
        item["user_id"] for item in response.json()
    }

    assert member_ids == {
        users["alice"]["id"],
        users["bob"]["id"]
    }


def test_c06_create_group(group_conversation):

    assert group_conversation["type"] == "group"
    assert group_conversation["name"]
    assert group_conversation["id"]


def test_c07_add_member(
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

    assert (
        response.json()["user_id"]
        == users["charlie"]["id"]
    )


def test_c08_duplicate_member(
    client, users, group_conversation
):

    cid = group_conversation["id"]

    response = client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["alice"]["headers"],
        json={
            "user_id": users["bob"]["id"]
        }
    )

    assert response.status_code == 409, response.text


def test_c09_remove_member(
    client, users, group_conversation
):

    cid = group_conversation["id"]
    uid = users["bob"]["id"]

    response = client.delete(
        f"{PREFIX}/conversations/{cid}/members/{uid}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 200, response.text

    response = client.get(
        f"{PREFIX}/conversations/{cid}",
        headers=users["bob"]["headers"]
    )

    assert response.status_code == 404, response.text


def test_c10_external_user(
    client, users, private_conversation
):

    cid = private_conversation["id"]

    response = client.get(
        f"{PREFIX}/conversations/{cid}",
        headers=users["charlie"]["headers"]
    )

    assert response.status_code == 404, response.text


def test_c11_without_authentication(client):

    response = client.get(
        f"{PREFIX}/conversations"
    )

    assert response.status_code == 401, response.text


def test_c12_insufficient_permissions(
    client, users, group_conversation
):

    cid = group_conversation["id"]

    response = client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["bob"]["headers"],
        json={
            "user_id": users["charlie"]["id"]
        }
    )

    assert response.status_code == 403, response.text


def test_c13_remove_owner(
    client, users, group_conversation
):

    cid = group_conversation["id"]
    uid = users["alice"]["id"]

    response = client.delete(
        f"{PREFIX}/conversations/{cid}/members/{uid}",
        headers=users["alice"]["headers"]
    )

    assert response.status_code == 403, response.text


def test_c14_change_private_members(
    client, users, private_conversation
):

    cid = private_conversation["id"]

    response = client.post(
        f"{PREFIX}/conversations/{cid}/members",
        headers=users["alice"]["headers"],
        json={
            "user_id": users["charlie"]["id"]
        }
    )

    assert response.status_code == 400, response.text
