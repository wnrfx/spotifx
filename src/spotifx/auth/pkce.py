"""OAuth 2.0 PKCE helpers, authorization URL builder, and async token exchange/refresh."""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from spotifx.api.errors import AuthError, StateMismatchError

AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"

REQUIRED_SCOPES: tuple[str, ...] = (
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-private",
    "user-library-read",
    "user-library-modify",
)


@dataclass(slots=True)
class TokenData:
    """Persisted OAuth 2.0 token bundle."""

    access_token: str
    refresh_token: str
    expires_at: float
    scope: str = ""

    def is_expired(self, buffer_seconds: float = 60.0) -> bool:
        """Return True if the access token is expired or within buffer_seconds of expiry."""
        return time.time() >= (self.expires_at - buffer_seconds)

    def to_dict(self) -> dict[str, object]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "scope": self.scope,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> TokenData:
        try:
            access_token = str(data["access_token"])
            refresh_token = str(data["refresh_token"])
            expires_at = float(data["expires_at"])  # type: ignore[arg-type]
            scope = str(data.get("scope", ""))
        except (KeyError, TypeError, ValueError) as exc:
            raise AuthError(f"Invalid stored token payload: {exc}") from exc
        if not access_token:
            raise AuthError("Stored token is missing access_token.")
        return cls(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            scope=scope,
        )


def generate_code_verifier(length: int = 64) -> str:
    """Generate a URL-safe PKCE code_verifier between 64 and 96 characters."""
    if not 64 <= length <= 96:
        raise ValueError("PKCE code_verifier length must be between 64 and 96 characters.")
    # Generate enough random bytes so base64url output exceeds `length`, then slice cleanly.
    return secrets.token_urlsafe(72)[:length]


def generate_code_challenge(verifier: str) -> str:
    """Compute S256 PKCE code_challenge: unpadded base64url(sha256(verifier))."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def generate_state() -> str:
    """Generate a cryptographically secure CSRF state parameter."""
    return secrets.token_urlsafe(32)


def validate_state(expected: str, received: str | None) -> None:
    """Strictly validate the OAuth callback state parameter against the expected state."""
    if not received or not secrets.compare_digest(expected, received):
        raise StateMismatchError(
            "OAuth state mismatch detected. Authentication aborted to protect against CSRF."
        )


def build_authorize_url(
    *,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    scopes: tuple[str, ...] = REQUIRED_SCOPES,
) -> str:
    """Construct the Spotify OAuth 2.0 PKCE authorization URL."""
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
        "state": state,
        "scope": " ".join(scopes),
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


async def exchange_code_for_tokens(
    *,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    http_client: httpx.AsyncClient | None = None,
) -> TokenData:
    """Exchange an authorization code for access and refresh tokens via PKCE."""
    payload = {
        "client_id": client_id,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    return await _post_token_request(payload, fallback_refresh_token="", http_client=http_client)


async def refresh_access_token(
    *,
    client_id: str,
    refresh_token: str,
    http_client: httpx.AsyncClient | None = None,
) -> TokenData:
    """Refresh an expired access token using the stored PKCE refresh token."""
    if not refresh_token:
        raise AuthError("No refresh token available. Please run `spotifx auth`.")
    payload = {
        "client_id": client_id,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }
    return await _post_token_request(
        payload,
        fallback_refresh_token=refresh_token,
        http_client=http_client,
    )


async def _post_token_request(
    payload: dict[str, str],
    *,
    fallback_refresh_token: str,
    http_client: httpx.AsyncClient | None = None,
) -> TokenData:
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=15.0)
    try:
        response = await client.post(
            TOKEN_URL,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    except httpx.HTTPError as exc:
        raise AuthError(f"Network error contacting Spotify token endpoint: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()

    if response.status_code >= 400:
        detail = _extract_oauth_error(response)
        raise AuthError(f"Spotify token request failed ({response.status_code}): {detail}")

    try:
        body = response.json()
    except ValueError as exc:
        raise AuthError("Spotify token endpoint returned invalid JSON.") from exc

    access_token = body.get("access_token")
    if not access_token:
        raise AuthError("Spotify token response missing access_token.")

    refresh_token = body.get("refresh_token") or fallback_refresh_token
    expires_in = float(body.get("expires_in", 3600))
    scope = str(body.get("scope", ""))
    return TokenData(
        access_token=str(access_token),
        refresh_token=str(refresh_token),
        expires_at=time.time() + expires_in,
        scope=scope,
    )


def _extract_oauth_error(response: httpx.Response) -> str:
    try:
        body = response.json()
        err = body.get("error", "")
        desc = body.get("error_description", "")
        if err and desc:
            return f"{err}: {desc}"
        if err or desc:
            return str(err or desc)
    except ValueError:
        pass
    return response.text.strip() or "unknown error"
