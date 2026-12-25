"""Main Textual Application for spotifx."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Input

# CRITICAL: Import textual_image.widget at module top level (via ui.art) before App.run().
from spotifx.api.endpoints import SpotifyAPI
from spotifx.api.errors import (
    AuthError,
    ForbiddenError,
    NoActiveDeviceError,
    RateLimitError,
    SpotifxError,
    VolumeNotSupportedError,
)
from spotifx.api.lyrics import LyricsClient, LyricsError
from spotifx.api.models import Album, Artist, Device, Playlist, Track
from spotifx.audio.librespot import LibrespotPlaybackController
from spotifx.audio.protocol import PlaybackController
from spotifx.config import SpotifxConfig
from spotifx.state.store import PlayerStateStore
from spotifx.ui.art import AlbumArtCache
from spotifx.ui.screens.device_modal import DeviceModal
from spotifx.ui.screens.goto_modal import GoToModal, GoToSelection, GoToSource
from spotifx.ui.screens.help_modal import HelpModal
from spotifx.ui.screens.search_modal import SearchModal, SearchSelection
from spotifx.ui.widgets.lyrics_pane import LyricsPane
from spotifx.ui.widgets.player_bar import PlayerBar
from spotifx.ui.widgets.sidebar import NavItem, Sidebar
from spotifx.ui.widgets.track_table import TrackTableView

ViewKind = Literal["liked", "recent", "queue", "playlist", "album", "artist"]


@dataclass(slots=True)
class ActiveView:
    """Tracks the currently displayed content pane view and pagination offset."""

    kind: ViewKind
    title: str
    context_uri: str | None = None
    playlist: Playlist | None = None
    album: Album | None = None
    artist: Artist | None = None
    offset: int = 0


class SpotifxApp(App[None]):
    """Keyboard-first asynchronous Spotify TUI client."""

    TITLE = "spotifx"
    CSS_PATH = "styles.tcss"

    BINDINGS = [
        Binding("h", "focus_left", "Focus Left", show=False),
        Binding("l", "focus_right", "Focus Right", show=False),
        Binding("tab", "toggle_pane_focus", "Switch Pane", show=False),
        Binding("space", "toggle_play_pause", "Play/Pause", show=False),
        Binding("n", "next_track", "Next", show=False),
        Binding("p", "previous_track", "Previous", show=False),
        Binding("[", "seek_backward", "Seek -", show=False),
        Binding("]", "seek_forward", "Seek +", show=False),
        Binding("-", "volume_down", "Vol -", show=False),
        Binding("+", "volume_up", "Vol +", show=False),
        Binding("=", "volume_up", "Vol +", show=False),
        Binding("/", "open_search", "Search", show=False),
        Binding("d", "open_devices", "Devices", show=False),
        Binding("a", "add_to_queue", "Queue", show=False),
        Binding("f", "toggle_save_track", "Save/Unsave", show=False),
        Binding("s", "toggle_shuffle", "Shuffle", show=False),
        Binding("r", "cycle_repeat", "Repeat", show=False),
        Binding("b", "toggle_sidebar", "Toggle Sidebar", show=False),
        Binding("c", "toggle_lyrics", "Lyrics", show=False),
        Binding("g", "open_goto", "Go To", show=False),
        Binding("?", "open_help", "Help", show=False),
        Binding("q", "quit_app", "Quit", show=False),
    ]

    def __init__(
        self,
        *,
        config: SpotifxConfig,
        api: SpotifyAPI,
        controller: PlaybackController,
        store: PlayerStateStore | None = None,
        art_cache: AlbumArtCache | None = None,
        lyrics_client: LyricsClient | None = None,
        enable_polling: bool = True,
    ) -> None:
        super().__init__()
        self.config = config
        self.api = api
        self.controller = controller
        self.store = store or PlayerStateStore()
        self.art_cache = art_cache or AlbumArtCache()
        self.lyrics_client = lyrics_client or LyricsClient()
        self._enable_polling = enable_polling

        self._active_view = ActiveView(kind="liked", title="Liked Songs")
        self._reconcile_timer: Timer | None = None
        self._last_art_url: str | None = None
        self._last_saved_check_uri: str | None = None
        self._last_track_end_sync: float = -10.0
        self._unsubscribe_store: Callable[[], None] | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="main-body"):
            yield Sidebar(id="sidebar")
            yield TrackTableView(id="content-pane")
            yield LyricsPane(id="lyrics-pane", classes="hidden")
        yield PlayerBar(album_art_mode=self.config.album_art_mode, id="player-bar")

    def on_mount(self) -> None:
        self._unsubscribe_store = self.store.subscribe(self._on_store_updated)
        self.query_one(TrackTableView).focus_table()

        # Initial data hydration in background workers
        self._load_playlists()
        self._load_saved_albums()
        self._load_view(self._active_view)
        self._sync_playback()

        # Local monotonic progress bar interpolation tick (300ms)
        self.set_interval(0.3, self._tick_progress)

        if isinstance(self.controller, LibrespotPlaybackController):
            self.controller.start_event_listener(
                self.store,
                on_error=lambda msg: self.notify(msg, severity="warning"),
            )
        elif self._enable_polling:
            self.set_interval(self.config.poll_interval_seconds, self._poll_playback)

    async def on_unmount(self) -> None:
        if self._unsubscribe_store is not None:
            self._unsubscribe_store()
            self._unsubscribe_store = None
        if self._reconcile_timer is not None:
            self._reconcile_timer.stop()
            self._reconcile_timer = None
        await self.controller.aclose()
        await self.art_cache.aclose()
        await self.lyrics_client.aclose()
        await self.api.aclose()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Never fire single-key app actions while user is typing in an Input widget.
        return not isinstance(self.focused, Input)

    # --- Store & UI Sync ---

    def _on_store_updated(self) -> None:
        if not self.is_mounted:
            return
        player_bar = self.query_one(PlayerBar)
        player_bar.update_from_store(self.store)

        track = self.store.current_track
        self.query_one(TrackTableView).set_playing_uri(track.uri if track else None)
        cover_url = track.cover_url if track else None
        if self.config.album_art_mode != "off" and cover_url != self._last_art_url:
            self._last_art_url = cover_url
            if cover_url:
                self._fetch_album_art(cover_url)
            else:
                player_bar.set_album_art(None)

        if track and not track.is_local_track and track.uri != self._last_saved_check_uri:
            self._last_saved_check_uri = track.uri
            self._check_current_track_saved(track.uri)

        if not self.query_one(LyricsPane).has_class("hidden"):
            self._sync_lyrics_for_current_track()

    def _tick_progress(self) -> None:
        if not self.is_mounted:
            return
        self.query_one(PlayerBar).tick_progress(self.store)
        lyrics_pane = self.query_one(LyricsPane)
        if not lyrics_pane.has_class("hidden"):
            lyrics_pane.update_progress(self.store.interpolated_progress_ms())
        if self.store.has_track_ended():
            now = self.store.now()
            if (now - self._last_track_end_sync) >= 2.0:
                self._last_track_end_sync = now
                self._sync_playback()

    def _poll_playback(self) -> None:
        self._sync_playback()

    def _schedule_reconciliation(self) -> None:
        """Schedule a backend state reconciliation 500ms after playback-mutating commands."""
        if self._reconcile_timer is not None:
            self._reconcile_timer.stop()
        self._reconcile_timer = self.set_timer(0.5, self._sync_playback)

    @work(exclusive=True, group="playback_sync")
    async def _sync_playback(self) -> None:
        started_at = self.store.now()
        try:
            state = await self.controller.get_state()
        except AuthError as exc:
            self.notify(str(exc), severity="error")
            return
        except RateLimitError as exc:
            self.notify(str(exc), severity="warning")
            return
        except SpotifxError:
            # Silent skip on transient background poll failures to avoid toast spam
            return
        self.store.apply_server_state(state, sync_started_at=started_at)

    @work(exclusive=True, group="art")
    async def _fetch_album_art(self, url: str) -> None:
        try:
            image = await self.art_cache.fetch(url)
        except Exception:
            return
        if self._last_art_url == url and self.is_mounted:
            self.query_one(PlayerBar).set_album_art(image)

    @work(exclusive=True, group="saved_check")
    async def _check_current_track_saved(self, uri: str) -> None:
        try:
            results = await self.api.check_library_contains([uri])
        except SpotifxError:
            return
        if (
            results
            and self.store.current_track is not None
            and self.store.current_track.uri == uri
        ):
            self.store.set_current_track_saved(results[0])

    @staticmethod
    def _track_lyrics_key(track: Track) -> str:
        return track.uri or f"{track.artist_names}::{track.name}::{track.duration_ms}"

    def _sync_lyrics_for_current_track(self) -> None:
        lyrics_pane = self.query_one(LyricsPane)
        if lyrics_pane.has_class("hidden"):
            return
        track = self.store.current_track
        if track is None:
            lyrics_pane.set_empty()
            return
        track_key = self._track_lyrics_key(track)
        if lyrics_pane.loaded_track_key == track_key:
            lyrics_pane.update_progress(self.store.interpolated_progress_ms())
            return
        hit, cached = self.lyrics_client.get_cached(track)
        if hit:
            lyrics_pane.set_lyrics(
                track,
                cached,
                track_key=track_key,
                position_ms=self.store.interpolated_progress_ms(),
            )
            return
        lyrics_pane.set_loading(track, track_key=track_key)
        self._fetch_lyrics(track, track_key)

    @work(exclusive=True, group="lyrics")
    async def _fetch_lyrics(self, track: Track, track_key: str) -> None:
        try:
            result = await self.lyrics_client.fetch(track)
        except LyricsError as exc:
            if (
                self.is_mounted
                and self.store.current_track is not None
                and self._track_lyrics_key(self.store.current_track) == track_key
            ):
                self.query_one(LyricsPane).set_error(track, str(exc))
            return

        if (
            self.is_mounted
            and self.store.current_track is not None
            and self._track_lyrics_key(self.store.current_track) == track_key
        ):
            self.query_one(LyricsPane).set_lyrics(
                track,
                result,
                track_key=track_key,
                position_ms=self.store.interpolated_progress_ms(),
            )

    # --- Sidebar & Content Pane Loading ---

    @work(exclusive=True, group="playlists")
    async def _load_playlists(self) -> None:
        try:
            page = await self.api.get_user_playlists(limit=50, offset=0)
        except SpotifxError as exc:
            self.notify(f"Could not load playlists: {exc}", severity="warning")
            return
        if self.is_mounted:
            self.query_one(Sidebar).set_playlists(page.items)

    @work(exclusive=True, group="saved_albums")
    async def _load_saved_albums(self) -> None:
        try:
            page = await self.api.get_saved_albums(limit=50, offset=0)
        except SpotifxError as exc:
            self.notify(f"Could not load saved albums: {exc}", severity="warning")
            return
        if self.is_mounted:
            self.query_one(Sidebar).set_albums(page.items)

    @work(exclusive=True, group="view")
    async def _load_view(self, view: ActiveView) -> None:
        self._active_view = view
        table_view = self.query_one(TrackTableView)
        table_view.set_loading(view.title)

        try:
            if view.kind == "liked":
                page = await self.api.get_saved_tracks(limit=30, offset=0)
                view.offset = len(page.items)
                table_view.set_tracks(
                    title=view.title,
                    tracks=page.items,
                    context_uri=None,
                    total=page.total,
                    has_more=page.has_more,
                )
            elif view.kind == "recent":
                tracks = await self.api.get_recently_played(limit=30)
                view.offset = len(tracks)
                table_view.set_tracks(
                    title=view.title,
                    tracks=tracks,
                    context_uri=None,
                    total=len(tracks),
                    has_more=False,
                )
            elif view.kind == "queue":
                queue_resp = await self.api.get_queue()
                tracks = list(queue_resp.queue)
                if queue_resp.currently_playing is not None:
                    tracks = [queue_resp.currently_playing, *tracks]
                view.offset = len(tracks)
                table_view.set_tracks(
                    title=view.title,
                    tracks=tracks,
                    context_uri=None,
                    total=len(tracks),
                    has_more=False,
                )
            elif view.kind == "playlist" and view.playlist is not None:
                page = await self.api.get_playlist_items(view.playlist.id, limit=30, offset=0)
                view.offset = len(page.items)
                table_view.set_tracks(
                    title=view.title,
                    tracks=page.items,
                    context_uri=view.playlist.uri,
                    total=page.total,
                    has_more=page.has_more,
                )
            elif view.kind == "album" and view.album is not None and view.album.id is not None:
                page = await self.api.get_album_tracks(
                    view.album.id,
                    limit=30,
                    offset=0,
                    album=view.album,
                )
                view.offset = len(page.items)
                table_view.set_tracks(
                    title=view.title,
                    tracks=page.items,
                    context_uri=view.album.uri,
                    total=page.total,
                    has_more=page.has_more,
                )
            elif view.kind == "artist" and view.artist is not None:
                tracks: list[Track] = []
                if view.artist.id:
                    try:
                        tracks = await self.api.get_artist_top_tracks(view.artist.id)
                    except SpotifxError:
                        tracks = []
                if not tracks and view.artist.name:
                    search_res = await self.api.search(
                        f'artist:"{view.artist.name}"',
                        types=("track",),
                        limit=10,
                    )
                    tracks = search_res.tracks.items
                view.offset = len(tracks)
                table_view.set_tracks(
                    title=view.title,
                    tracks=tracks,
                    context_uri=None,
                    total=len(tracks),
                    has_more=False,
                )
        except ForbiddenError as exc:
            self.notify(str(exc), severity="warning")
            table_view.set_tracks(title=view.title, tracks=[], total=0, has_more=False)
        except SpotifxError as exc:
            self.notify(f"Failed to load {view.title}: {exc}", severity="error")
            table_view.set_tracks(title=view.title, tracks=[], total=0, has_more=False)

    @work(exclusive=True, group="view_more")
    async def _load_more_current_view(self) -> None:
        view = self._active_view
        table_view = self.query_one(TrackTableView)
        try:
            if view.kind == "liked":
                page = await self.api.get_saved_tracks(limit=30, offset=view.offset)
            elif view.kind == "playlist" and view.playlist is not None:
                page = await self.api.get_playlist_items(
                    view.playlist.id, limit=30, offset=view.offset
                )
            elif view.kind == "album" and view.album is not None and view.album.id is not None:
                page = await self.api.get_album_tracks(
                    view.album.id, limit=30, offset=view.offset, album=view.album
                )
            else:
                return
        except SpotifxError as exc:
            self.notify(f"Failed to load more tracks: {exc}", severity="warning")
            table_view.append_tracks([], has_more=False)
            return

        if view is not self._active_view:
            return
        view.offset += len(page.items)
        table_view.append_tracks(
            page.items,
            total=page.total,
            has_more=page.has_more and bool(page.items),
        )

    # --- Widget Message Handlers ---

    def on_sidebar_item_selected(self, event: Sidebar.ItemSelected) -> None:
        item: NavItem = event.nav_item
        if item.kind == "liked":
            self._load_view(ActiveView(kind="liked", title="Liked Songs"))
        elif item.kind == "recent":
            self._load_view(ActiveView(kind="recent", title="Recently Played"))
        elif item.kind == "queue":
            self._load_view(ActiveView(kind="queue", title="Playback Queue"))
        elif item.kind == "playlist" and item.playlist is not None:
            self._load_view(
                ActiveView(
                    kind="playlist",
                    title=item.playlist.name or "Playlist",
                    context_uri=item.playlist.uri,
                    playlist=item.playlist,
                )
            )
        elif item.kind == "album" and item.album is not None:
            self._load_view(
                ActiveView(
                    kind="album",
                    title=f"{item.album.name or 'Album'} — {item.album.artist_names}",
                    context_uri=item.album.uri,
                    album=item.album,
                )
            )
        self.query_one(TrackTableView).focus_table()

    def on_track_table_view_load_more_requested(
        self, _: TrackTableView.LoadMoreRequested
    ) -> None:
        self._load_more_current_view()

    def on_track_table_view_track_activated(
        self, event: TrackTableView.TrackActivated
    ) -> None:
        uris: list[str] | None = None
        if not event.context_uri:
            tracks = self.query_one(TrackTableView).tracks
            start = max(0, event.index - 50)
            end = min(len(tracks), start + 100)
            uris = [t.uri for t in tracks[start:end] if not t.is_local_track and t.uri]
        self._play_track(event.track, context_uri=event.context_uri, uris=uris)

    # --- Playback Execution with Automatic Device Recovery ---

    async def _execute_with_device_recovery(
        self,
        action: Callable[[str | None], Awaitable[None]],
        *,
        on_success: Callable[[], None] | None = None,
    ) -> None:
        try:
            await action(None)
            if on_success is not None:
                on_success()
            self._schedule_reconciliation()
        except NoActiveDeviceError:
            if isinstance(self.screen, DeviceModal):
                return
            self.notify("No active device — select a device to resume.", severity="warning")

            def handle_device(device: Device | None) -> None:
                if device is not None and device.id:
                    self._transfer_and_retry(device, action, on_success=on_success)

            self.push_screen(
                DeviceModal(
                    self.api,
                    prompt_reason="No active device detected. Pick a device to continue:",
                ),
                callback=handle_device,
            )
        except VolumeNotSupportedError as exc:
            self.notify(str(exc), severity="warning")
        except (ForbiddenError, RateLimitError, AuthError, SpotifxError) as exc:
            self.notify(str(exc), severity="error")

    @work(exclusive=False)
    async def _transfer_and_retry(
        self,
        device: Device,
        action: Callable[[str | None], Awaitable[None]],
        *,
        on_success: Callable[[], None] | None = None,
    ) -> None:
        if not device.id:
            return
        try:
            await self.api.transfer_playback(device.id, play=False)
            await action(device.id)
            if on_success is not None:
                on_success()
            self.notify(f"Switched playback to {device.name}", severity="information")
            self._schedule_reconciliation()
        except SpotifxError as exc:
            self.notify(f"Device recovery failed: {exc}", severity="error")

    @work(exclusive=False)
    async def _play_track(
        self,
        track: Track,
        *,
        context_uri: str | None = None,
        uris: list[str] | None = None,
    ) -> None:
        if track.is_local_track:
            self.notify(
                f"“{track.name}” is a local file and cannot be played remotely.",
                severity="warning",
            )
            return

        async def do_play(device_id: str | None) -> None:
            if context_uri:
                await self.controller.play(
                    context_uri=context_uri,
                    offset_uri=track.uri,
                    device_id=device_id,
                )
            elif uris and len(uris) > 1 and track.uri in uris:
                await self.controller.play(
                    uris=uris,
                    offset_uri=track.uri,
                    device_id=device_id,
                )
            else:
                await self.controller.play(
                    uris=[track.uri],
                    device_id=device_id,
                )

        self.store.optimistic_track_change(track)
        await self._execute_with_device_recovery(do_play)

    # --- Global Keybinding Actions ---

    def _visible_pane_targets(self) -> list[Widget]:
        sidebar = self.query_one(Sidebar)
        table_view = self.query_one(TrackTableView)
        lyrics_pane = self.query_one(LyricsPane)

        targets: list[Widget] = []
        if not sidebar.has_class("hidden"):
            targets.append(sidebar.list_view)
        targets.append(table_view.table)
        if not lyrics_pane.has_class("hidden"):
            targets.append(lyrics_pane.scroll_view)
        return targets

    def _cycle_pane_focus(self, delta: int) -> None:
        targets = self._visible_pane_targets()
        if self.focused in targets:
            next_idx = (targets.index(self.focused) + delta) % len(targets)
            targets[next_idx].focus()
        else:
            self.query_one(TrackTableView).focus_table()

    def action_focus_left(self) -> None:
        self._cycle_pane_focus(-1)

    def action_focus_right(self) -> None:
        self._cycle_pane_focus(1)

    def action_toggle_pane_focus(self) -> None:
        self._cycle_pane_focus(1)

    def action_toggle_sidebar(self) -> None:
        sidebar = self.query_one(Sidebar)
        sidebar.toggle_class("hidden")
        if sidebar.has_class("hidden"):
            self.query_one(TrackTableView).focus_table()

    def action_toggle_lyrics(self) -> None:
        lyrics_pane = self.query_one(LyricsPane)
        lyrics_pane.toggle_class("hidden")
        if lyrics_pane.has_class("hidden"):
            if self.focused is lyrics_pane.scroll_view:
                self.query_one(TrackTableView).focus_table()
        else:
            self._sync_lyrics_for_current_track()

    @work(exclusive=False)
    async def action_toggle_play_pause(self) -> None:
        if self.store.is_playing:
            self.store.optimistic_pause()
            await self._execute_with_device_recovery(
                lambda device_id: self.controller.pause(device_id=device_id)
            )
        else:
            self.store.optimistic_play()
            await self._execute_with_device_recovery(
                lambda device_id: self.controller.play(device_id=device_id)
            )

    @work(exclusive=False)
    async def action_next_track(self) -> None:
        self.store.optimistic_track_change(None)
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.next_track(device_id=device_id)
        )

    @work(exclusive=False)
    async def action_previous_track(self) -> None:
        self.store.optimistic_track_change(None)
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.previous_track(device_id=device_id)
        )

    @work(exclusive=False)
    async def action_seek_backward(self) -> None:
        target = max(0, self.store.interpolated_progress_ms() - self.config.seek_step_ms)
        self.store.optimistic_seek(target)
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.seek(target, device_id=device_id)
        )

    @work(exclusive=False)
    async def action_seek_forward(self) -> None:
        target = self.store.interpolated_progress_ms() + self.config.seek_step_ms
        if self.store.duration_ms > 0:
            target = min(self.store.duration_ms, target)
        self.store.optimistic_seek(target)
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.seek(target, device_id=device_id)
        )

    @work(exclusive=False)
    async def action_volume_down(self) -> None:
        await self._adjust_volume(-self.config.volume_step)

    @work(exclusive=False)
    async def action_volume_up(self) -> None:
        await self._adjust_volume(self.config.volume_step)

    async def _adjust_volume(self, delta: int) -> None:
        device = self.store.active_device
        if device is not None and not device.supports_volume:
            self.notify("Active device does not support volume control.", severity="warning")
            return
        current = self.store.volume_percent if self.store.volume_percent is not None else 50
        target = max(0, min(100, current + delta))
        self.store.optimistic_volume(target)
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.set_volume(target, device_id=device_id)
        )

    @work(exclusive=False)
    async def action_toggle_shuffle(self) -> None:
        new_state = not self.store.shuffle_state
        self.store.optimistic_shuffle(new_state)
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.set_shuffle(new_state, device_id=device_id)
        )

    @work(exclusive=False)
    async def action_cycle_repeat(self) -> None:
        next_mode = self.store.next_repeat_mode()
        self.store.optimistic_repeat(next_mode)
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.set_repeat(next_mode, device_id=device_id)
        )

    @work(exclusive=False)
    async def action_add_to_queue(self) -> None:
        track = self.query_one(TrackTableView).selected_track() or self.store.current_track
        if track is None:
            self.notify("No track selected to queue.", severity="warning")
            return
        if track.is_local_track:
            self.notify("Local tracks cannot be added to the queue.", severity="warning")
            return
        await self._execute_with_device_recovery(
            lambda device_id: self.controller.add_to_queue(track.uri, device_id=device_id),
            on_success=lambda: self.notify(f"Queued “{track.name}”"),
        )

    @work(exclusive=False)
    async def action_toggle_save_track(self) -> None:
        table_view = self.query_one(TrackTableView)
        track: Track | None = None
        if self.focused is table_view.table:
            track = table_view.selected_track()
        if track is None:
            track = self.store.current_track
        if track is None:
            self.notify("No track selected or playing.", severity="warning")
            return
        if track.is_local_track:
            self.notify("Local tracks cannot be saved to your Spotify library.", severity="warning")
            return

        try:
            contains = await self.api.check_library_contains([track.uri])
            currently_saved = bool(contains and contains[0])
            if currently_saved:
                await self.api.remove_from_library([track.uri])
                new_saved = False
                self.notify(f"Removed “{track.name}” from Liked Songs")
            else:
                await self.api.save_to_library([track.uri])
                new_saved = True
                self.notify(f"Saved “{track.name}” to Liked Songs")
        except SpotifxError as exc:
            self.notify(f"Library update failed: {exc}", severity="error")
            return

        if self.store.current_track is not None and self.store.current_track.uri == track.uri:
            self.store.set_current_track_saved(new_saved)

    def action_open_search(self) -> None:
        if isinstance(self.screen, SearchModal):
            return

        def handle_selection(selection: SearchSelection | None) -> None:
            if selection is None:
                return
            if selection.kind == "track" and isinstance(selection.item, Track):
                self._play_track(selection.item, context_uri=None)
            elif selection.kind == "album" and isinstance(selection.item, Album):
                self._load_view(
                    ActiveView(
                        kind="album",
                        title=f"{selection.item.name} — {selection.item.artist_names}",
                        context_uri=selection.item.uri,
                        album=selection.item,
                    )
                )
                self.query_one(TrackTableView).focus_table()
            elif selection.kind == "artist" and isinstance(selection.item, Artist):
                self._load_view(
                    ActiveView(
                        kind="artist",
                        title=selection.item.name or "Artist",
                        artist=selection.item,
                    )
                )
                self.query_one(TrackTableView).focus_table()
            elif selection.kind == "playlist" and isinstance(selection.item, Playlist):
                self._load_view(
                    ActiveView(
                        kind="playlist",
                        title=selection.item.name or "Playlist",
                        context_uri=selection.item.uri,
                        playlist=selection.item,
                    )
                )
                self.query_one(TrackTableView).focus_table()

        self.push_screen(SearchModal(self.api), callback=handle_selection)

    def action_open_devices(self) -> None:
        def handle_device(device: Device | None) -> None:
            if device is not None and device.id:
                self._transfer_to_device(device)

        self.push_screen(DeviceModal(self.api), callback=handle_device)

    @work(exclusive=False)
    async def _transfer_to_device(self, device: Device) -> None:
        if not device.id:
            return
        try:
            await self.api.transfer_playback(device.id, play=True)
            self.notify(f"Transferred playback to {device.name}")
            self._schedule_reconciliation()
        except SpotifxError as exc:
            self.notify(f"Failed to transfer playback: {exc}", severity="error")

    def action_open_help(self) -> None:
        self.push_screen(HelpModal())

    def action_open_goto(self) -> None:
        if isinstance(self.screen, GoToModal):
            return
        table_view = self.query_one(TrackTableView)
        playing_track = self.store.current_track
        selected_track = table_view.selected_track()

        if playing_track is None and selected_track is None:
            self.notify("No track selected or playing.", severity="warning")
            return

        if playing_track is not None and (
            self.focused is not table_view.table or not table_view.user_has_selected
        ):
            default_source: GoToSource = "playing"
        elif selected_track is not None:
            default_source = "selected"
        else:
            default_source = "playing"

        def handle_goto(selection: GoToSelection | None) -> None:
            if selection is None:
                return
            if selection.track.is_local_track:
                self.notify(
                    "Local tracks do not have Spotify album or artist pages.",
                    severity="warning",
                )
                return
            if selection.target == "album":
                self._go_to_album(selection.track)
            elif selection.target == "artist":
                self._go_to_artist(selection.track)

        self.push_screen(
            GoToModal(
                playing_track=playing_track,
                selected_track=selected_track,
                default_source=default_source,
            ),
            callback=handle_goto,
        )

    def _go_to_album(self, track: Track) -> None:
        album = track.album
        if album is not None and album.id:
            artist_label = album.artist_names if album.artists else track.artist_names
            self._load_view(
                ActiveView(
                    kind="album",
                    title=f"{album.name or 'Album'} — {artist_label}",
                    context_uri=album.uri,
                    album=album,
                )
            )
            self.query_one(TrackTableView).focus_table()
            return
        if album is not None and album.name:
            self._resolve_and_open_album(album.name, track.artist_names)
            return
        self.notify("Album details are unavailable for this track.", severity="warning")

    @work(exclusive=True, group="goto_resolve")
    async def _resolve_and_open_album(self, album_name: str, artist_name: str) -> None:
        try:
            query = f'album:"{album_name}" artist:"{artist_name}"' if artist_name else f'album:"{album_name}"'
            search_res = await self.api.search(query, types=("album",), limit=5)
        except SpotifxError as exc:
            self.notify(f"Could not find album: {exc}", severity="error")
            return
        if not search_res.albums.items:
            self.notify(f"Could not find album “{album_name}”.", severity="warning")
            return
        album = search_res.albums.items[0]
        if self.is_mounted:
            self._load_view(
                ActiveView(
                    kind="album",
                    title=f"{album.name or 'Album'} — {album.artist_names}",
                    context_uri=album.uri,
                    album=album,
                )
            )
            self.query_one(TrackTableView).focus_table()

    def _go_to_artist(self, track: Track) -> None:
        if not track.artists:
            self.notify("Artist details are unavailable for this track.", severity="warning")
            return
        artist = track.artists[0]
        self._load_view(
            ActiveView(
                kind="artist",
                title=artist.name or "Artist",
                artist=artist,
            )
        )
        self.query_one(TrackTableView).focus_table()

    def action_quit_app(self) -> None:
        self.exit()
