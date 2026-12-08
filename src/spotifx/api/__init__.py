"""Spotify Web API models, exceptions, async HTTP client, and endpoint wrappers."""

from spotifx.api.client import SpotifyClient
from spotifx.api.endpoints import RepeatMode, SpotifyAPI
from spotifx.api.errors import (
    AuthError,
    ForbiddenError,
    NoActiveDeviceError,
    RateLimitError,
    SpotifxError,
    SpotifyAPIError,
    StateMismatchError,
    VolumeNotSupportedError,
)
from spotifx.api.models import (
    Album,
    Artist,
    Device,
    ImageObject,
    Page,
    PlaybackContext,
    PlaybackState,
    Playlist,
    QueueResponse,
    SearchResults,
    Track,
    format_duration_ms,
)

__all__ = [
    "Album",
    "Artist",
    "AuthError",
    "Device",
    "ForbiddenError",
    "ImageObject",
    "NoActiveDeviceError",
    "Page",
    "PlaybackContext",
    "PlaybackState",
    "Playlist",
    "QueueResponse",
    "RateLimitError",
    "RepeatMode",
    "SearchResults",
    "SpotifxError",
    "SpotifyAPI",
    "SpotifyAPIError",
    "SpotifyClient",
    "StateMismatchError",
    "Track",
    "VolumeNotSupportedError",
    "format_duration_ms",
]
