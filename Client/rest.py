import json
import re

from collections.abc import Mapping

import httpx

from Client.config import ClientConfig


PATH_PATTERN = re.compile(
    r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*"
)

TOKEN_PATTERN = re.compile(
    r"[A-Za-z0-9._~-]+"
)


class RestError(RuntimeError):
    """Base REST client error."""


class RestTransportError(RestError):
    """HTTP communication failed."""


class RestTimeoutError(RestTransportError):
    """HTTP communication timed out."""


class RestProtocolError(RestError):
    """Unexpected REST response."""


class RestHTTPError(RestError):
    """The server returned an unsuccessful HTTP status."""

    def __init__(
        self,
        status_code: int,
        retry_after: str | None = None
    ):

        self.status_code = status_code
        self.retry_after = retry_after

        super().__init__(
            f"HTTP request failed: {status_code}"
        )


class SyncCursorError(RestHTTPError):
    """The incremental synchronization cursor was rejected."""


class RestClient:

    def __init__(
        self,
        config: ClientConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None
    ):

        self._config = config

        self._transport = transport

        self._client: httpx.AsyncClient | None = None

    @property
    def config(self) -> ClientConfig:

        return self._config

    async def __aenter__(self):

        if self._client is not None:

            raise RestError(
                "REST client already open"
            )

        self._client = httpx.AsyncClient(
            base_url=self.config.api_url + "/",
            timeout=httpx.Timeout(
                self.config.http_timeout,
                connect=self.config.connect_timeout
            ),
            headers={
                "Accept": "application/json",
                "User-Agent": "VCCChat-Python/0.0.5"
            },
            verify=True,
            follow_redirects=False,
            trust_env=False,
            transport=self._transport
        )

        return self

    async def __aexit__(
        self,
        exc_type,
        exc_value,
        traceback
    ):

        await self.aclose()

    async def aclose(self):

        client = self._client

        self._client = None

        if client is not None:

            await client.aclose()

    def _require_client(self) -> httpx.AsyncClient:

        if self._client is None:

            raise RestError(
                "REST client is not open"
            )

        return self._client

    @staticmethod
    def _validate_path(path: str) -> str:

        if (
            not isinstance(path, str)
            or PATH_PATTERN.fullmatch(path) is None
        ):

            raise ValueError("Invalid API path")

        return path[1:]

    @staticmethod
    def _authorization_headers(
        access_token: str | None
    ) -> dict[str, str]:

        if access_token is None:

            return {}

        if (
            not isinstance(access_token, str)
            or TOKEN_PATTERN.fullmatch(
                access_token
            ) is None
        ):

            raise ValueError("Invalid access token")

        return {
            "Authorization": f"Bearer {access_token}"
        }

    @staticmethod
    def _reject_json_constant(value):

        raise ValueError("Invalid JSON constant")

    def _decode_response(
        self,
        response: httpx.Response
    ) -> dict:

        try:

            payload = json.loads(
                response.content,
                parse_constant=self._reject_json_constant
            )

        except (ValueError, UnicodeError):

            raise RestProtocolError(
                "Invalid JSON response"
            ) from None

        if not isinstance(payload, dict):

            raise RestProtocolError(
                "Expected a JSON object"
            )

        return payload

    async def _request(
        self,
        method: str,
        path: str,
        *,
        access_token: str | None = None,
        params: Mapping | None = None,
        payload: dict | None = None
    ) -> dict:

        client = self._require_client()

        relative_path = self._validate_path(path)

        headers = self._authorization_headers(
            access_token
        )

        arguments = {
            "headers": headers,
            "params": params
        }

        if payload is not None:

            if not isinstance(payload, dict):

                raise ValueError(
                    "Invalid request payload"
                )

            arguments["json"] = payload

        try:

            response = await client.request(
                method,
                relative_path,
                **arguments
            )

        except httpx.TimeoutException:

            raise RestTimeoutError(
                "HTTP request timed out"
            ) from None

        except httpx.RequestError:

            raise RestTransportError(
                "HTTP communication failed"
            ) from None

        if not response.is_success:

            retry_after = response.headers.get(
                "Retry-After"
            )

            error_type = RestHTTPError

            if (
                method == "GET"
                and path == "/sync/changes"
                and response.status_code in {400, 410}
                and len(response.content) <= 4096
            ):

                expected_detail = (
                    "Invalid synchronization cursor"
                    if response.status_code == 400
                    else "Synchronization cursor expired"
                )

                try:
                    error_payload = response.json()

                except ValueError:
                    error_payload = None

                if (
                    isinstance(error_payload, dict)
                    and error_payload.get("detail")
                    == expected_detail
                ):
                    error_type = SyncCursorError

            raise error_type(
                response.status_code,
                retry_after=retry_after
            )

        return self._decode_response(response)

    async def get(
        self,
        path: str,
        *,
        access_token: str | None = None,
        params: Mapping | None = None
    ) -> dict:

        return await self._request(
            "GET",
            path,
            access_token=access_token,
            params=params
        )

    async def post(
        self,
        path: str,
        *,
        payload: dict,
        access_token: str | None = None
    ) -> dict:

        if not isinstance(payload, dict):

            raise ValueError(
                "Invalid request payload"
            )

        return await self._request(
            "POST",
            path,
            access_token=access_token,
            payload=payload
        )
