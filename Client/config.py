import math
import os

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


TEST_BASE_URL = "http://127.0.0.1:8001"


@dataclass(frozen=True, slots=True)
class ClientConfig:

    base_url: str

    database_path: Path

    http_timeout: float = 15.0

    connect_timeout: float = 10.0

    reconnect_initial_delay: float = 1.0

    reconnect_max_delay: float = 30.0

    sync_interval: float = 30.0

    page_size: int = 50

    test_mode: bool = False

    def __post_init__(self):

        if not isinstance(self.base_url, str):
            raise ValueError("Invalid server URL")

        if any(
            c.isspace() or ord(c) < 32 or ord(c) == 127
            for c in self.base_url
        ):
            raise ValueError("Invalid server URL")

        if "\\" in self.base_url:
            raise ValueError("Invalid server URL")

        parsed = urlsplit(self.base_url)

        if parsed.scheme not in ("http", "https"):
            raise ValueError("Unsupported URL scheme")

        if not parsed.hostname:
            raise ValueError("Server hostname required")

        if (
            parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("URL credentials not allowed")

        if parsed.path not in ("", "/"):
            raise ValueError("Unexpected server URL path")

        if "?" in self.base_url or "#" in self.base_url:
            raise ValueError("Unexpected URL parameters")

        port = parsed.port

        if port is not None and not 1 <= port <= 65535:
            raise ValueError("Invalid server port")

        if (
            parsed.scheme == "http"
            and parsed.hostname not in ("127.0.0.1", "::1")
        ):
            raise ValueError(
                "HTTPS required outside loopback"
            )

        normalized_url = urlunsplit(
            (
                parsed.scheme,
                parsed.netloc,
                "",
                "",
                ""
            )
        )

        if type(self.test_mode) is not bool:
            raise ValueError("Invalid test mode")

        if self.test_mode:
            if normalized_url != TEST_BASE_URL:
                raise ValueError(
                    "Test mode requires isolated server "
                    "on port 8001"
                )

        object.__setattr__(
            self,
            "base_url",
            normalized_url
        )

        if not isinstance(
            self.database_path,
            (str, Path)
        ):
            raise ValueError("Database path required")

        if not str(self.database_path).strip():
            raise ValueError("Database path required")

        database_path = Path(
            self.database_path
        ).expanduser()

        if database_path == Path("."):
            raise ValueError("Database file required")

        object.__setattr__(
            self,
            "database_path",
            database_path
        )

        for value in (
            self.http_timeout,
            self.connect_timeout,
            self.reconnect_initial_delay,
            self.reconnect_max_delay,
            self.sync_interval
        ):

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(
                    "Timeouts and delays must be "
                    "finite and positive"
                )

        if (
            self.reconnect_initial_delay
            > self.reconnect_max_delay
        ):
            raise ValueError(
                "Initial delay exceeds maximum delay"
            )

        if (
            type(self.page_size) is not int
            or not 1 <= self.page_size <= 100
        ):
            raise ValueError(
                "Page size must be between 1 and 100"
            )

    @property
    def api_url(self) -> str:

        return f"{self.base_url}/api/v1"

    @property
    def websocket_url(self) -> str:

        parsed = urlsplit(self.base_url)

        scheme = (
            "wss"
            if parsed.scheme == "https"
            else "ws"
        )

        return urlunsplit(
            (
                scheme,
                parsed.netloc,
                "/api/v1/ws",
                "",
                ""
            )
        )

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None
    ):

        if environ is None:
            environ = os.environ

        test_mode = "VCCCHAT_TEST_URL" in environ

        base_url = environ.get(
            "VCCCHAT_CLIENT_URL"
        )

        if test_mode:

            test_url = environ["VCCCHAT_TEST_URL"]

            if (
                base_url is not None
                and base_url.rstrip("/") != test_url.rstrip("/")
            ):
                raise ValueError(
                    "Client URL conflicts with test URL"
                )

            base_url = test_url

        if not base_url:
            raise ValueError(
                "VCCCHAT_CLIENT_URL is required"
            )

        database_path = environ.get(
            "VCCCHAT_CLIENT_DATABASE_PATH"
        )

        if not database_path or not database_path.strip():
            raise ValueError(
                "VCCCHAT_CLIENT_DATABASE_PATH is required"
            )

        config = cls(
            base_url=base_url,
            database_path=Path(database_path),
            test_mode=test_mode
        )

        server_database = environ.get(
            "VCCCHAT_DATABASE_PATH"
        )

        if server_database:

            if (
                config.database_path.resolve()
                == Path(server_database).expanduser().resolve()
            ):
                raise ValueError(
                    "Client and server databases "
                    "must be independent"
                )

        return config
