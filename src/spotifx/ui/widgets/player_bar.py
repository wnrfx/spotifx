"""Docked bottom PlayerBar with album art, metadata, seek bar, status, volume, and device."""

from __future__ import annotations

from PIL import Image as PILImage
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import ProgressBar, Static

from spotifx.api.models import format_duration_ms
from spotifx.state.store import PlayerStateStore
from spotifx.ui.art import AlbumArtMode, AlbumArtWidget, create_album_art_widget


class PlayerBar(Horizontal):
    """Docked bottom playback status bar."""

    def __init__(
        self,
        *,
        album_art_mode: AlbumArtMode = "auto",
        id: str | None = "player-bar",
    ) -> None:
        super().__init__(id=id)
        self._album_art_mode: AlbumArtMode = album_art_mode
        self._art_widget: AlbumArtWidget | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="player-left"):
            art_widget = create_album_art_widget(self._album_art_mode, widget_id="album-art")
            if art_widget is not None:
                self._art_widget = art_widget
                yield art_widget
            with Vertical(id="track-meta"):
                yield Static("Nothing playing", id="track-title")
                yield Static("—", id="track-artist")
                yield Static("♡", id="track-heart")

        with Vertical(id="player-center"):
            yield Static("⏸  Paused    [dim][SHUF: OFF]  [REP: OFF][/dim]", id="playback-controls-row")
            with Horizontal(id="progress-row"):
                yield Static("00:00", id="elapsed-time")
                yield ProgressBar(
                    total=100,
                    show_eta=False,
                    show_percentage=False,
                    id="progress-bar",
                )
                yield Static("00:00", id="total-time")

        with Vertical(id="player-right"):
            yield Static("No active device", id="device-label")
            yield Static("Vol: --", id="volume-label")
            yield Static("[dim]? help  / search  d device[/dim]", id="status-hint")

    def set_album_art(self, image: PILImage.Image | None) -> None:
        """Update the in-terminal album art widget (no-op when album_art_mode == 'off')."""
        if self._art_widget is not None:
            self._art_widget.image = image

    def update_from_store(self, store: PlayerStateStore) -> None:
        """Refresh all metadata, indicators, progress, device, and volume from PlayerStateStore."""
        track = store.current_track
        if track is not None:
            title_text = f"{track.name} [local]" if track.is_local_track else track.name
            self.query_one("#track-title", Static).update(title_text)
            self.query_one("#track-artist", Static).update(track.artist_names)
            heart = "♥ Saved" if store.is_current_track_saved else "♡"
            self.query_one("#track-heart", Static).update(heart)
        else:
            self.query_one("#track-title", Static).update("Nothing playing")
            self.query_one("#track-artist", Static).update("—")
            self.query_one("#track-heart", Static).update("♡")

        play_icon = "▶  Playing" if store.is_playing else "⏸  Paused"
        shuf_label = "[bold #1db954][SHUF][/bold #1db954]" if store.shuffle_state else "[dim][SHUF][/dim]"
        if store.repeat_state == "track":
            rep_label = "[bold #1db954][REP:1][/bold #1db954]"
        elif store.repeat_state == "context":
            rep_label = "[bold #1db954][REP][/bold #1db954]"
        else:
            rep_label = "[dim][REP][/dim]"
        self.query_one("#playback-controls-row", Static).update(
            f"{play_icon}    {shuf_label}  {rep_label}"
        )

        device = store.active_device
        if device is not None:
            self.query_one("#device-label", Static).update(f"♫ {device.name}")
            if not device.supports_volume:
                self.query_one("#volume-label", Static).update("Vol: N/A")
            elif store.volume_percent is not None:
                self.query_one("#volume-label", Static).update(f"Vol: {store.volume_percent}%")
            else:
                self.query_one("#volume-label", Static).update("Vol: --")
        else:
            self.query_one("#device-label", Static).update("No active device")
            self.query_one("#volume-label", Static).update("Vol: --")

        self.tick_progress(store)

    def tick_progress(self, store: PlayerStateStore) -> None:
        """Lightweight progress bar & timestamp tick using local monotonic interpolation."""
        elapsed = store.interpolated_progress_ms()
        duration = store.duration_ms
        self.query_one("#elapsed-time", Static).update(format_duration_ms(elapsed))
        self.query_one("#total-time", Static).update(format_duration_ms(duration))
        bar = self.query_one("#progress-bar", ProgressBar)
        if duration > 0:
            bar.update(total=duration, progress=min(duration, elapsed))
        else:
            bar.update(total=100, progress=0)
