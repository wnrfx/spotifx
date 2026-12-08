"""Typed exception hierarchy for Spotify API and authentication errors."""

from __future__ import annotations


class SpotifxError(Exception):
    """Base exception for all spotifx errors."""


class AuthError(SpotifxError):
    """Raised when OAuth authentication or token refresh fails."""


class StateMismatchError(AuthError):
    """Raised when OAuth callback state does not match expected CSRF state."""


class SpotifyAPIError(SpotifxError):
    """Base error for HTTP failures returned by the Spotify Web API."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        reason: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason = reason


class NoActiveDeviceError(SpotifyAPIError):
    """Raised when Spotify reports no active playback device (404 on /me/player/*)."""


class VolumeNotSupportedError(SpotifyAPIError):
    """Raised when the active device disallows volume control (VOLUME_CONTROL_DISALLOW)."""


class ForbiddenError(SpotifyAPIError):
    """Raised on 403 Forbidden (e.g. Premium required or Dev Mode playlist restriction)."""


class RateLimitError(SpotifyAPIError):
    """Raised when Spotify rate limiting (429) persists after retries."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float = 2.0,
        status_code: int = 429,
    ) -> None:
        super().__init__(message, status_code=status_code, reason="RATE_LIMITED")
        self.retry_after = retry_after
