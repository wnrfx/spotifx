"""PlaybackController protocol abstracting Web API and local go-librespot control."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from spotifx.api.endpoints import RepeatMode
from spotifx.api.models import PlaybackState


@runtime_checkable
class PlaybackController(Protocol):
    """Unified async playback control interface."""

    async def get_state(self) -> PlaybackState | None:
        """Fetch current playback state."""
        ...

    async def play(
        self,
        *,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        offset_uri: str | None = None,
        position_ms: int | None = None,
        device_id: str | None = None,
    ) -> None:
        """Start or resume playback."""
        ...

    async def pause(self, *, device_id: str | None = None) -> None:
        """Pause playback."""
        ...

    async def next_track(self, *, device_id: str | None = None) -> None:
        """Skip to next track."""
        ...

    async def previous_track(self, *, device_id: str | None = None) -> None:
        """Skip to previous track."""
        ...

    async def seek(self, position_ms: int, *, device_id: str | None = None) -> None:
        """Seek to position_ms within current track."""
        ...

    async def set_volume(self, percent: int, *, device_id: str | None = None) -> None:
        """Set playback volume percentage (0-100)."""
        ...

    async def set_shuffle(self, state: bool, *, device_id: str | None = None) -> None:
        """Toggle shuffle mode."""
        ...

    async def set_repeat(self, mode: RepeatMode, *, device_id: str | None = None) -> None:
        """Set repeat mode ('off', 'context', or 'track')."""
        ...

    async def add_to_queue(self, uri: str, *, device_id: str | None = None) -> None:
        """Add a track URI to the playback queue."""
        ...

    async def aclose(self) -> None:
        """Release any backend-owned resources (HTTP clients, WebSocket listeners)."""
        ...
