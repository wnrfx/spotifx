"""Toggleable right-side LyricsPane widget supporting live-synced and plain lyrics."""

from __future__ import annotations

from rich.markup import escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Static

from spotifx.api.lyrics import LyricsResult
from spotifx.api.models import Track


class LyricsPane(Vertical):
    """Right-side panel displaying time-synced or plain lyrics for the current track."""

    BINDINGS = [
        Binding("j", "scroll_down", "Down", show=False),
        Binding("k", "scroll_up", "Up", show=False),
        Binding("down", "scroll_down", "Down", show=False),
        Binding("up", "scroll_up", "Up", show=False),
        Binding("home", "scroll_top", "Top", show=False),
        Binding("end", "scroll_bottom", "Bottom", show=False),
    ]

    def __init__(
        self,
        *,
        id: str | None = "lyrics-pane",
        classes: str | None = None,
    ) -> None:
        super().__init__(id=id, classes=classes)
        self._result: LyricsResult | None = None
        self._line_widgets: list[Static] = []
        self._active_index: int | None = None
        self._loaded_track_key: str | None = None

    @property
    def scroll_view(self) -> VerticalScroll:
        return self.query_one("#lyrics-scroll", VerticalScroll)

    @property
    def loaded_track_key(self) -> str | None:
        return self._loaded_track_key

    @property
    def active_line_index(self) -> int | None:
        return self._active_index

    def compose(self) -> ComposeResult:
        yield Static("♫ Lyrics", id="lyrics-header")
        yield Static("", id="lyrics-subtitle")
        with VerticalScroll(id="lyrics-scroll"):
            yield Static("No track currently playing.", classes="lyrics-status")
        yield Static("[dim]c close  j/k scroll  h/l focus[/dim]", id="lyrics-footer")

    def focus_scroll(self) -> None:
        self.scroll_view.focus()

    def _clear_body(self) -> VerticalScroll:
        scroll = self.scroll_view
        scroll.remove_children()
        self._line_widgets = []
        self._active_index = None
        return scroll

    def _set_header(self, track: Track | None, *, badge: str = "") -> None:
        header = self.query_one("#lyrics-header", Static)
        subtitle = self.query_one("#lyrics-subtitle", Static)
        if track is None:
            header.update("♫ Lyrics")
            subtitle.update("")
            return
        safe_title = escape(track.name or "Unknown Track")
        badge_str = f"  [dim]{badge}[/dim]" if badge else ""
        header.update(f"♫ {safe_title}{badge_str}")
        subtitle.update(escape(track.artist_names))

    def set_empty(self) -> None:
        """Display placeholder when nothing is playing."""
        self._result = None
        self._loaded_track_key = None
        self._set_header(None)
        scroll = self._clear_body()
        scroll.mount(Static("No track currently playing.", classes="lyrics-status"))

    def set_loading(self, track: Track, *, track_key: str) -> None:
        """Display loading state while fetching lyrics for ``track``."""
        self._result = None
        self._loaded_track_key = track_key
        self._set_header(track, badge="loading…")
        scroll = self._clear_body()
        scroll.mount(Static("Loading lyrics…", classes="lyrics-status"))

    def set_error(self, track: Track, message: str) -> None:
        """Display an error message without marking the track as permanently loaded."""
        self._result = None
        self._loaded_track_key = None
        self._set_header(track, badge="error")
        scroll = self._clear_body()
        scroll.mount(Static(message, classes="lyrics-status", markup=False))

    def set_lyrics(
        self,
        track: Track,
        result: LyricsResult | None,
        *,
        track_key: str,
        position_ms: int = 0,
    ) -> None:
        """Render synced, plain, instrumental, or not-found lyrics."""
        self._result = result
        self._loaded_track_key = track_key
        scroll = self._clear_body()

        if result is None or not result.has_lyrics:
            self._set_header(track, badge="not found")
            scroll.mount(Static("No lyrics found for this track.", classes="lyrics-status"))
            return

        if result.is_synced:
            self._set_header(track, badge="synced")
            widgets: list[Static] = []
            for line in result.synced_lines:
                display = line.text if line.text else "♪"
                widget = Static(display, classes="lyric-line", markup=False)
                widgets.append(widget)
            self._line_widgets = widgets
            scroll.mount(*widgets)
            self.update_progress(position_ms)
            return

        if result.plain_lyrics:
            self._set_header(track, badge="plain")
            scroll.mount(Static(result.plain_lyrics, classes="lyrics-plain", markup=False))
            scroll.scroll_home(animate=False)
            return

        if result.instrumental:
            self._set_header(track, badge="instrumental")
            scroll.mount(Static("♪ Instrumental track ♪", classes="lyrics-status"))

    def update_progress(self, position_ms: int) -> None:
        """Highlight and auto-scroll to the active line for synced lyrics."""
        if self._result is None or not self._result.is_synced or not self._line_widgets:
            return

        new_index = self._result.active_line_index(position_ms)
        if new_index == self._active_index:
            return

        self._active_index = new_index
        for idx, widget in enumerate(self._line_widgets):
            is_active = new_index is not None and idx == new_index
            is_past = new_index is not None and idx < new_index
            widget.set_class(is_active, "lyric-active")
            widget.set_class(is_past, "lyric-past")

        if new_index is not None and 0 <= new_index < len(self._line_widgets):
            active_widget = self._line_widgets[new_index]
            self.scroll_view.scroll_to_widget(active_widget, center=True, animate=False)

    # --- Scrolling actions ---

    def action_scroll_down(self) -> None:
        self.scroll_view.scroll_down(animate=False)

    def action_scroll_up(self) -> None:
        self.scroll_view.scroll_up(animate=False)

    def action_scroll_top(self) -> None:
        self.scroll_view.scroll_home(animate=False)

    def action_scroll_bottom(self) -> None:
        self.scroll_view.scroll_end(animate=False)
