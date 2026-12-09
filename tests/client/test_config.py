from dataclasses import FrozenInstanceError

import pytest

from Client.config import ClientConfig


def test_default_configuration(tmp_path):

    config = ClientConfig(
        base_url="https://chat.example.com",
        database_path=tmp_path / "client.db"
    )

    assert config.http_timeout == 15
    assert config.connect_timeout == 10
    assert config.reconnect_initial_delay == 1
    assert config.reconnect_max_delay == 30
    assert config.sync_interval == 30
    assert config.page_size == 50
    assert config.test_mode is False

    assert not config.database_path.exists()


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        (
            "http://127.0.0.1:8001",
            "ws://127.0.0.1:8001/api/v1/ws"
        ),
        (
            "https://chat.example.com",
            "wss://chat.example.com/api/v1/ws"
        ),
        (
            "https://chat.example.com/",
            "wss://chat.example.com/api/v1/ws"
        ),
        (
            "https://chat.example.com:8443",
            "wss://chat.example.com:8443/api/v1/ws"
        ),
        (
            "http://[::1]:8001",
            "ws://[::1]:8001/api/v1/ws"
        )
    ]
)
def test_websocket_url(tmp_path, base_url, expected):

    config = ClientConfig(
        base_url=base_url,
        database_path=tmp_path / "client.db"
    )

    assert config.websocket_url == expected


def test_api_url(tmp_path):

    config = ClientConfig(
        base_url="https://chat.example.com/",
        database_path=tmp_path / "client.db"
    )

    assert config.base_url == "https://chat.example.com"

    assert config.api_url == \
        "https://chat.example.com/api/v1"


@pytest.mark.parametrize(
    "base_url",
    [
        "",
        "localhost",
        "ftp://example.com",
        "https://",
        "https://user:password@example.com",
        "https://example.com/path",
        "https://example.com?token=secret",
        "https://example.com#fragment",
        "https://example.com:99999",
        "https://example.com:0",
        "https://example.com:invalid",
        "https://example.com\n",
        "https://example.com\x00",
        "https://example.com\\",
        "http://192.168.1.97:8000",
        "http://example.com"
    ]
)
def test_invalid_urls(tmp_path, base_url):

    with pytest.raises(ValueError):

        ClientConfig(
            base_url=base_url,
            database_path=tmp_path / "client.db"
        )


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:8000",
        "http://127.0.0.1:8002",
        "https://chat.example.com",
        "https://127.0.0.1:8001",
        "http://[::1]:8001"
    ]
)
def test_test_mode_rejects_other_servers(
    tmp_path,
    base_url
):

    with pytest.raises(ValueError):

        ClientConfig(
            base_url=base_url,
            database_path=tmp_path / "client.db",
            test_mode=True
        )


def test_test_mode_accepts_isolated_server(tmp_path):

    config = ClientConfig(
        base_url="http://127.0.0.1:8001",
        database_path=tmp_path / "client.db",
        test_mode=True
    )

    assert config.test_mode is True


@pytest.mark.parametrize(
    "field",
    [
        "http_timeout",
        "connect_timeout",
        "reconnect_initial_delay",
        "reconnect_max_delay",
        "sync_interval"
    ]
)
@pytest.mark.parametrize(
    "value",
    [
        0,
        -1,
        float("nan"),
        float("inf"),
        float("-inf"),
        True,
        "15"
    ]
)
def test_invalid_timeouts(tmp_path, field, value):

    with pytest.raises(ValueError):

        ClientConfig(
            base_url="https://chat.example.com",
            database_path=tmp_path / "client.db",
            **{field: value}
        )


def test_invalid_reconnect_range(tmp_path):

    with pytest.raises(ValueError):

        ClientConfig(
            base_url="https://chat.example.com",
            database_path=tmp_path / "client.db",
            reconnect_initial_delay=10,
            reconnect_max_delay=5
        )


@pytest.mark.parametrize(
    "page_size",
    [0, -1, 101, 1000, 1.5, True]
)
def test_invalid_page_size(tmp_path, page_size):

    with pytest.raises(ValueError):

        ClientConfig(
            base_url="https://chat.example.com",
            database_path=tmp_path / "client.db",
            page_size=page_size
        )


@pytest.mark.parametrize(
    "page_size",
    [1, 50, 100]
)
def test_valid_page_size(tmp_path, page_size):

    config = ClientConfig(
        base_url="https://chat.example.com",
        database_path=tmp_path / "client.db",
        page_size=page_size
    )

    assert config.page_size == page_size


@pytest.mark.parametrize(
    "database_path",
    [None, "", " ", "."]
)
def test_invalid_database_path(database_path):

    with pytest.raises(ValueError):

        ClientConfig(
            base_url="https://chat.example.com",
            database_path=database_path
        )


@pytest.mark.parametrize(
    "test_mode",
    [1, 0, "true", None]
)
def test_invalid_test_mode(tmp_path, test_mode):

    with pytest.raises(ValueError):

        ClientConfig(
            base_url="https://chat.example.com",
            database_path=tmp_path / "client.db",
            test_mode=test_mode
        )


def test_immutable_configuration(tmp_path):

    config = ClientConfig(
        base_url="https://chat.example.com",
        database_path=tmp_path / "client.db"
    )

    with pytest.raises(FrozenInstanceError):

        config.page_size = 100


def test_configuration_from_environment(tmp_path):

    database = tmp_path / "client.db"

    config = ClientConfig.from_env(
        {
            "VCCCHAT_CLIENT_URL":
                "https://chat.example.com",

            "VCCCHAT_CLIENT_DATABASE_PATH":
                str(database)
        }
    )

    assert config.base_url == \
        "https://chat.example.com"

    assert config.database_path == database


def test_configuration_from_test_environment(
    tmp_path
):

    config = ClientConfig.from_env(
        {
            "VCCCHAT_TEST_URL":
                "http://127.0.0.1:8001",

            "VCCCHAT_CLIENT_DATABASE_PATH":
                str(tmp_path / "client.db")
        }
    )

    assert config.test_mode is True

    assert config.base_url == \
        "http://127.0.0.1:8001"


def test_conflicting_environment(tmp_path):

    with pytest.raises(ValueError):

        ClientConfig.from_env(
            {
                "VCCCHAT_TEST_URL":
                    "http://127.0.0.1:8001",

                "VCCCHAT_CLIENT_URL":
                    "http://127.0.0.1:8000",

                "VCCCHAT_CLIENT_DATABASE_PATH":
                    str(tmp_path / "client.db")
            }
        )


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {
            "VCCCHAT_CLIENT_URL":
                "https://chat.example.com"
        },
        {
            "VCCCHAT_CLIENT_DATABASE_PATH":
                "/tmp/client.db"
        }
    ]
)
def test_required_environment(environ):

    with pytest.raises(ValueError):

        ClientConfig.from_env(environ)


def test_shared_database_rejected(tmp_path):

    database = str(tmp_path / "shared.db")

    with pytest.raises(ValueError):

        ClientConfig.from_env(
            {
                "VCCCHAT_TEST_URL":
                    "http://127.0.0.1:8001",

                "VCCCHAT_CLIENT_DATABASE_PATH":
                    database,

                "VCCCHAT_DATABASE_PATH":
                    database
            }
        )


def test_independent_databases(tmp_path):

    config = ClientConfig.from_env(
        {
            "VCCCHAT_TEST_URL":
                "http://127.0.0.1:8001",

            "VCCCHAT_CLIENT_DATABASE_PATH":
                str(tmp_path / "client.db"),

            "VCCCHAT_DATABASE_PATH":
                str(tmp_path / "server.db")
        }
    )

    assert config.database_path == \
        tmp_path / "client.db"
