"""Small authenticated client for the documented Trading 212 API v0."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import requests

logger = logging.getLogger(__name__)

INSTRUMENTS_PATH = "/equity/metadata/instruments"


@dataclass(frozen=True)
class ApiResponse:
    """A decoded API payload and the response headers used for rate tracking."""

    payload: Any
    headers: dict[str, str]


class Trading212APIError(RuntimeError):
    """An API or transport failure with safe, user-facing context."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.headers = headers or {}


def _http_error_message(status_code: int, response_text: str) -> str:
    """Map known HTTP statuses to actionable messages without exposing secrets."""
    messages = {
        401: "Trading 212 rejected the API credentials (401). Check the API key and secret.",
        403: "Trading 212 denied access (403). Check that the API key has metadata scope.",
        408: "Trading 212 timed out the request (408). Try again after the cooldown.",
        429: "Trading 212 rate limit reached (429). Wait until the displayed reset time.",
    }
    if status_code in messages:
        return messages[status_code]
    if status_code >= 500:
        return f"Trading 212 is temporarily unavailable (HTTP {status_code}). Try again later."
    detail = response_text.strip()
    return f"Trading 212 returned HTTP {status_code}" + (f": {detail[:300]}" if detail else ".")


class Trading212Client:
    """Authenticated HTTP client using HTTP Basic authentication."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        api_secret: str,
        *,
        timeout_seconds: float = 20.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._session = requests.Session()
        self._session.auth = (api_key, api_secret)
        self._timeout_seconds = timeout_seconds

    def get_instruments(self) -> ApiResponse:
        """Fetch all instruments from the public metadata endpoint."""
        url = f"{self._base_url}{INSTRUMENTS_PATH}"
        try:
            response = self._session.get(url, timeout=self._timeout_seconds)
        except requests.RequestException as exc:
            logger.warning("Trading 212 instrument request failed: %s", exc)
            raise Trading212APIError(
                f"Could not reach Trading 212: {exc.__class__.__name__}."
            ) from exc

        headers = {key.lower(): value for key, value in response.headers.items()}
        if not response.ok:
            message = _http_error_message(response.status_code, response.text)
            logger.warning("Trading 212 returned HTTP %s for instrument metadata", response.status_code)
            raise Trading212APIError(
                message,
                status_code=response.status_code,
                headers=headers,
            )

        try:
            payload = response.json()
        except requests.exceptions.JSONDecodeError as exc:
            raise Trading212APIError(
                "Trading 212 returned invalid JSON for instrument metadata.",
                status_code=response.status_code,
                headers=headers,
            ) from exc

        return ApiResponse(payload=payload, headers=headers)
