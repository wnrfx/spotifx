"""Async Spotify Web API HTTP client with locked token refresh and error handling."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from spotifx.api.errors import (
    AuthError,
    ForbiddenError,
    NoActiveDeviceError,
    RateLimitError,
    SpotifyAPIError,
    VolumeNotSupportedError,
)
from spotifx.auth.pkce import TokenData, refresh_access_token
from spotifx.auth.storage import TokenStorage

SPOTIFY_API_BASE_URL = "https://api.spotify.com/v1"
DEFAULT_TIMEOUT_SECONDS = 15.0
TOKEN_EXPIRY_BUFFER_SECONDS = 60.0
MAX_RATE_LIMIT_RETRIES = 3


class SpotifyClient:
    """Persistent async HTTP client for Spotify Web API v1."""

    def __init__(
        self,
        *,
        client_id: str,
        token_storage: TokenStorage,
        token: TokenData | None = None,
        http_client: httpx.AsyncClient | None = None,
        auth_http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client_id = client_id
        self._token_storage = token_storage
        self._token: TokenData | None = token if token is not None else token_storage.load()
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            base_url=SPOTIFY_API_BASE_URL,
            timeout=DEFAULT_TIMEOUT_SECONDS,
        )
        self._auth_http_client = auth_http_client
        self._refresh_lock = asyncio.Lock()

    @property
    def token(self) -> TokenData | None:
        return self._token

    async def __aenter__(self) -> SpotifyClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the persistent httpx client cleanly."""
        if self._owns_client:
            await self._client.aclose()

    async def _ensure_valid_token(self, *, failed_access_token: str | None = None) -> TokenData:
        """Return a valid access token, refreshing under a double-checked asyncio.Lock."""
        current = self._token
        if current is None:
            raise AuthError("Not authenticated. Please run `spotifx auth`.")

        # Fast path without lock when token is still valid and was not rejected by 401.
        if failed_access_token is None and not current.is_expired(TOKEN_EXPIRY_BUFFER_SECONDS):
            return current

        async with self._refresh_lock:
            current = self._token
            if current is None:
                raise AuthError("Not authenticated. Please run `spotifx auth`.")

            # Double-check after acquiring the lock: another coroutine may have already refreshed.
            if failed_access_token is not None:
                if current.access_token != failed_access_token and not current.is_expired(
                    TOKEN_EXPIRY_BUFFER_SECONDS
                ):
                    return current
            elif not current.is_expired(TOKEN_EXPIRY_BUFFER_SECONDS):
                return current

            new_token = await refresh_access_token(
                client_id=self._client_id,
                refresh_token=current.refresh_token,
                http_client=self._auth_http_client,
            )
            self._token = new_token
            self._token_storage.save(new_token)
            return new_token

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
    ) -> Any:
        """Perform an authenticated Spotify API request with automatic refresh and backoff."""
        normalized_path = path if path.startswith("/") else f"/{path}"
        cleaned_params = (
            {k: v for k, v in params.items() if v is not None} if params is not None else None
        )

        auth_retried = False
        rate_limit_attempts = 0

        while True:
            token = await self._ensure_valid_token()
            used_access_token = token.access_token
            headers = {"Authorization": f"Bearer {used_access_token}"}

            try:
                response = await self._client.request(
                    method=method.upper(),
                    url=normalized_path,
                    params=cleaned_params,
                    json=json,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                raise SpotifyAPIError(f"Network error talking to Spotify: {exc}") from exc

            # 204 No Content or empty body -> return None without decoding JSON.
            if response.status_code == 204 or (
                200 <= response.status_code < 300 and not response.content.strip()
            ):
                return None

            if 200 <= response.status_code < 300:
                try:
                    return response.json()
                except ValueError:
                    return None

            # 401 Unauthorized -> locked refresh + single retry.
            if response.status_code == 401:
                if auth_retried:
                    raise AuthError(
                        "Spotify rejected credentials after token refresh. Please run `spotifx auth`."
                    )
                auth_retried = True
                await self._ensure_valid_token(failed_access_token=used_access_token)
                continue

            # 429 Too Many Requests -> obey Retry-After and retry up to 3 times.
            if response.status_code == 429:
                retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                if rate_limit_attempts < MAX_RATE_LIMIT_RETRIES:
                    rate_limit_attempts += 1
                    await asyncio.sleep(retry_after)
                    continue
                raise RateLimitError(
                    f"Spotify rate limit exceeded after {MAX_RATE_LIMIT_RETRIES} retries "
                    f"(Retry-After: {retry_after:.0f}s).",
                    retry_after=retry_after,
                )

            self._raise_for_error_response(response, normalized_path)

    async def get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params=params)

    async def put(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
    ) -> Any:
        return await self.request("PUT", path, params=params, json=json)

    async def post(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
    ) -> Any:
        return await self.request("POST", path, params=params, json=json)

    async def delete(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
    ) -> Any:
        return await self.request("DELETE", path, params=params, json=json)

    def _raise_for_error_response(self, response: httpx.Response, path: str) -> None:
        status = response.status_code
        message, reason = _extract_spotify_error(response)

        if status == 403:
            if reason == "VOLUME_CONTROL_DISALLOW" or "VOLUME_CONTROL_DISALLOW" in message:
                raise VolumeNotSupportedError(
                    "Active device does not support remote volume control.",
                    status_code=403,
                    reason="VOLUME_CONTROL_DISALLOW",
                )
            if reason == "PREMIUM_REQUIRED":
                raise ForbiddenError(
                    "Spotify Premium is required to control playback.",
                    status_code=403,
                    reason="PREMIUM_REQUIRED",
                )
            if "/playlists/" in path and path.endswith("/items"):
                raise ForbiddenError(
                    f"Cannot access playlist items (Spotify Development Mode restricts non-owned playlists): {message}",
                    status_code=403,
                    reason=reason,
                )
            raise ForbiddenError(
                f"Spotify forbidden (403): {message}",
                status_code=403,
                reason=reason,
            )

        if status == 404:
            if path.startswith("/me/player") or reason == "NO_ACTIVE_DEVICE":
                raise NoActiveDeviceError(
                    "No active Spotify playback device found.",
                    status_code=404,
                    reason=reason or "NO_ACTIVE_DEVICE",
                )
            raise SpotifyAPIError(
                f"Resource not found (404): {message}",
                status_code=404,
                reason=reason,
            )

        raise SpotifyAPIError(
            f"Spotify API error ({status}): {message}",
            status_code=status,
            reason=reason,
        )


def _parse_retry_after(header_value: str | None) -> float:
    if not header_value:
        return 2.0
    try:
        parsed = float(header_value.strip())
        return max(0.0, parsed)
    except ValueError:
        return 2.0


def _extract_spotify_error(response: httpx.Response) -> tuple[str, str | None]:
    try:
        body = response.json()
    except ValueError:
        text = response.text.strip()
        return (text or f"HTTP {response.status_code}"), None

    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or f"HTTP {response.status_code}")
            reason = err.get("reason")
            return msg, (str(reason) if reason is not None else None)
        if isinstance(err, str):
            desc = body.get("error_description")
            return (f"{err}: {desc}" if desc else err), None

    return f"HTTP {response.status_code}", None
