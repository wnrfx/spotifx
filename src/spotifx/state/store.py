"""Central PlayerState store with monotonic local progress interpolation and optimistic updates."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from spotifx.api.endpoints import RepeatMode
from spotifx.api.models import Album, Artist, Device, ImageObject, PlaybackState, Track

REPEAT_CYCLE: tuple[RepeatMode, ...] = ("off", "context", "track")


class PlayerStateStore:
    """Single source of truth for playback state, progress interpolation, and optimistic updates."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock: Callable[[], float] = clock or time.monotonic

        self.current_track: Track | None = None
        self.is_playing: bool = False
        self.progress_ms: int = 0
        self.duration_ms: int = 0
        self.last_synced_monotonic: float = self._clock()
        self.shuffle_state: bool = False
        self.repeat_state: RepeatMode = "off"
        self.volume_percent: int | None = None
        self.active_device: Device | None = None
        self.is_current_track_saved: bool = False
        self.context_uri: str | None = None

        self._last_mutation_monotonic: float = -1.0
        self._listeners: list[Callable[[], None]] = []

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Register a listener invoked whenever state changes. Returns an unsubscribe callable."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    def _emit(self) -> None:
        for listener in list(self._listeners):
            listener()

    def now(self) -> float:
        """Return the store's current monotonic timestamp."""
        return self._clock()

    def interpolated_progress_ms(self) -> int:
        """Compute smooth local track progress using monotonic clock without extra API polls."""
        base = max(0, self.progress_ms)
        if not self.is_playing:
            return min(self.duration_ms, base) if self.duration_ms > 0 else base
        elapsed_ms = max(0, int((self._clock() - self.last_synced_monotonic) * 1000))
        interpolated = base + elapsed_ms
        if self.duration_ms > 0:
            return min(self.duration_ms, interpolated)
        return interpolated

    def has_track_ended(self) -> bool:
        """Return True if local interpolation has reached the end of the currently playing track."""
        return (
            self.is_playing
            and self.duration_ms > 0
            and self.interpolated_progress_ms() >= self.duration_ms
        )

    def next_repeat_mode(self) -> RepeatMode:
        """Return the next repeat mode in the cycle: off -> context -> track -> off."""
        idx = REPEAT_CYCLE.index(self.repeat_state)
        return REPEAT_CYCLE[(idx + 1) % len(REPEAT_CYCLE)]

    def apply_server_state(
        self,
        state: PlaybackState | None,
        *,
        sync_started_at: float | None = None,
    ) -> bool:
        """Reconcile store with authoritative backend playback state.

        If ``sync_started_at`` predates a newer local optimistic mutation, the response is
        treated as stale and ignored (returns False).
        """
        if sync_started_at is not None and sync_started_at < self._last_mutation_monotonic:
            return False

        now = self._clock()
        if state is None:
            self.is_playing = False
            self.active_device = None
            self.last_synced_monotonic = now
            self._emit()
            return True

        previous_uri = self.current_track.uri if self.current_track else None
        self.current_track = state.item
        self.is_playing = state.is_playing
        self.duration_ms = state.item.duration_ms if state.item else 0
        self.progress_ms = max(0, state.progress_ms or 0)
        if self.duration_ms > 0:
            self.progress_ms = min(self.duration_ms, self.progress_ms)
        self.last_synced_monotonic = now
        self.shuffle_state = state.shuffle_state
        if state.repeat_state in REPEAT_CYCLE:
            self.repeat_state = state.repeat_state  # type: ignore[assignment]
        self.active_device = state.device
        if state.device is not None and state.device.volume_percent is not None:
            self.volume_percent = state.device.volume_percent
        elif state.device is not None and not state.device.supports_volume:
            self.volume_percent = None
        self.context_uri = state.context.uri if state.context else None

        new_uri = self.current_track.uri if self.current_track else None
        if new_uri != previous_uri:
            self.is_current_track_saved = False

        self._emit()
        return True

    # --- Optimistic local mutations ---

    def optimistic_play(self) -> None:
        now = self._clock()
        self.is_playing = True
        self.last_synced_monotonic = now
        self._last_mutation_monotonic = now
        self._emit()

    def optimistic_pause(self) -> None:
        now = self._clock()
        self.progress_ms = self.interpolated_progress_ms()
        self.is_playing = False
        self.last_synced_monotonic = now
        self._last_mutation_monotonic = now
        self._emit()

    def optimistic_seek(self, position_ms: int) -> None:
        now = self._clock()
        clamped = max(0, position_ms)
        if self.duration_ms > 0:
            clamped = min(self.duration_ms, clamped)
        self.progress_ms = clamped
        self.last_synced_monotonic = now
        self._last_mutation_monotonic = now
        self._emit()

    def optimistic_volume(self, percent: int) -> None:
        now = self._clock()
        clamped = max(0, min(100, int(percent)))
        self.volume_percent = clamped
        if self.active_device is not None:
            self.active_device = self.active_device.model_copy(
                update={"volume_percent": clamped}
            )
        self._last_mutation_monotonic = now
        self._emit()

    def optimistic_shuffle(self, state: bool) -> None:
        now = self._clock()
        self.shuffle_state = state
        self._last_mutation_monotonic = now
        self._emit()

    def optimistic_repeat(self, mode: RepeatMode) -> None:
        now = self._clock()
        self.repeat_state = mode
        self._last_mutation_monotonic = now
        self._emit()

    def optimistic_track_change(self, track: Track | None = None) -> None:
        now = self._clock()
        if track is not None:
            self.current_track = track
            self.duration_ms = track.duration_ms
            self.is_current_track_saved = False
        self.progress_ms = 0
        self.is_playing = True
        self.last_synced_monotonic = now
        self._last_mutation_monotonic = now
        self._emit()

    def set_current_track_saved(self, saved: bool) -> None:
        self.is_current_track_saved = saved
        self._emit()

    # --- go-librespot WebSocket push event reconciliation ---

    def apply_librespot_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Apply a real-time push event received from go-librespot's WebSocket stream."""
        now = self._clock()

        if event_type == "playing":
            self.is_playing = True
            if "position" in data and data["position"] is not None:
                self.progress_ms = max(0, int(data["position"]))
            self.last_synced_monotonic = now
        elif event_type == "paused":
            if "position" in data and data["position"] is not None:
                self.progress_ms = max(0, int(data["position"]))
            else:
                self.progress_ms = self.interpolated_progress_ms()
            self.is_playing = False
            self.last_synced_monotonic = now
        elif event_type == "stopped":
            self.is_playing = False
            self.progress_ms = 0
            self.last_synced_monotonic = now
        elif event_type == "seek":
            if "position" in data and data["position"] is not None:
                self.progress_ms = max(0, int(data["position"]))
                if self.duration_ms > 0:
                    self.progress_ms = min(self.duration_ms, self.progress_ms)
            self.last_synced_monotonic = now
        elif event_type == "volume":
            raw_vol = data.get("value")
            if raw_vol is None:
                raw_vol = data.get("volume")
            max_vol = data.get("max") or 100
            if raw_vol is not None and max_vol:
                pct = round((float(raw_vol) / float(max_vol)) * 100) if float(max_vol) != 100 else int(raw_vol)
                self.volume_percent = max(0, min(100, pct))
                if self.active_device is not None:
                    self.active_device = self.active_device.model_copy(
                        update={"volume_percent": self.volume_percent}
                    )
        elif event_type == "shuffle_context":
            self.shuffle_state = bool(data.get("value", False))
        elif event_type == "repeat_context":
            if data.get("value"):
                self.repeat_state = "context"
            elif self.repeat_state == "context":
                self.repeat_state = "off"
        elif event_type == "repeat_track":
            if data.get("value"):
                self.repeat_state = "track"
            elif self.repeat_state == "track":
                self.repeat_state = "off"
        elif event_type == "metadata":
            track = _track_from_librespot_metadata(data)
            if track is not None:
                prev_uri = self.current_track.uri if self.current_track else None
                self.current_track = track
                self.duration_ms = track.duration_ms
                if "position" in data and data["position"] is not None:
                    self.progress_ms = max(0, int(data["position"]))
                elif track.uri != prev_uri:
                    self.progress_ms = 0
                if track.uri != prev_uri:
                    self.is_current_track_saved = False
                self.last_synced_monotonic = now
        else:
            return

        self._emit()


def _track_from_librespot_metadata(data: dict[str, Any]) -> Track | None:
    """Convert go-librespot metadata payload into a Spotifx Track model."""
    uri = str(data.get("uri") or "")
    name = str(data.get("name") or "")
    if not uri and not name:
        return None
    artist_names = data.get("artist_names") or []
    artists = [Artist(name=str(a)) for a in artist_names if a]
    cover_url = data.get("album_cover_url")
    images = [ImageObject(url=str(cover_url))] if cover_url else []
    album = Album(
        name=str(data.get("album_name") or ""),
        images=images,
    )
    track_id = uri.split(":")[-1] if uri.startswith("spotify:track:") else None
    return Track(
        id=track_id,
        name=name,
        uri=uri,
        duration_ms=int(data.get("duration") or data.get("duration_ms") or 0),
        artists=artists,
        album=album,
    )
