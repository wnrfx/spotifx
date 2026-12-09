"""Debounced Spotify search modal supporting Tracks, Albums, Artists, and Playlists with pagination."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, DataTable, Input, Static

from spotifx.api.endpoints import SpotifyAPI
from spotifx.api.errors import SpotifxError
from spotifx.api.models import Album, Artist, Playlist, Track

SearchKind = Literal["track", "album", "artist", "playlist"]
SEARCH_TABS: tuple[SearchKind, ...] = ("track", "album", "artist", "playlist")


@dataclass(slots=True)
class SearchSelection:
    """Result returned when the user selects a search hit."""

    kind: SearchKind
    item: Track | Album | Artist | Playlist


class SearchResultsTable(DataTable[object]):
    """DataTable with Vim j/k bindings for navigating search results."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]


class SearchModal(ModalScreen[SearchSelection | None]):
    """Modal screen for debounced Spotify search across tracks, albums, artists, and playlists."""

    BINDINGS = [
        Binding("escape", "close_modal", "Close", show=False),
        Binding("tab", "next_tab", "Next Tab", show=False, priority=True),
        Binding("shift+tab", "prev_tab", "Prev Tab", show=False, priority=True),
    ]

    def __init__(self, api: SpotifyAPI) -> None:
        super().__init__()
        self._api = api
        self._active_kind: SearchKind = "track"
        self._query: str = ""
        self._offset: int = 0
        self._total: int = 0
        self._has_more: bool = False
        self._loading: bool = False
        self._items: list[Track | Album | Artist | Playlist] = []
        self._debounce_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="search-dialog"):
            yield Static(
                "Search Spotify  [dim](Tab to switch type, Enter/↓ for results, / to retype, Esc to close)[/dim]",
                id="search-header",
            )
            yield Input(placeholder="Search tracks, albums, artists, or playlists…", id="search-input")
            with Horizontal(id="search-tabs"):
                yield Button("Tracks", id="tab-track", classes="active-tab")
                yield Button("Albums", id="tab-album")
                yield Button("Artists", id="tab-artist")
                yield Button("Playlists", id="tab-playlist")
            yield Static("Type to search…", id="search-status")
            yield SearchResultsTable(id="search-results", cursor_type="row")

    def on_mount(self) -> None:
        self._configure_columns()
        self.query_one("#search-input", Input).focus()

    def action_close_modal(self) -> None:
        if self._debounce_timer is not None:
            self._debounce_timer.stop()
        self.dismiss(None)

    def action_next_tab(self) -> None:
        idx = SEARCH_TABS.index(self._active_kind)
        self._set_active_kind(SEARCH_TABS[(idx + 1) % len(SEARCH_TABS)])

    def action_prev_tab(self) -> None:
        idx = SEARCH_TABS.index(self._active_kind)
        self._set_active_kind(SEARCH_TABS[(idx - 1) % len(SEARCH_TABS)])

    def on_key(self, event: events.Key) -> None:
        if event.key == "down" and isinstance(self.focused, Input) and self._items:
            event.stop()
            self.query_one("#search-results", SearchResultsTable).focus()
        elif event.key == "slash" and not isinstance(self.focused, Input):
            event.stop()
            event.prevent_default()
            search_input = self.query_one("#search-input", Input)
            search_input.focus()
            search_input.select_all()

    def _configure_columns(self) -> None:
        table = self.query_one("#search-results", SearchResultsTable)
        table.clear(columns=True)
        if self._active_kind == "track":
            table.add_columns("#", "Title", "Artist", "Album", "Time")
        elif self._active_kind == "album":
            table.add_columns("#", "Album", "Artist", "Release", "Tracks")
        elif self._active_kind == "artist":
            table.add_columns("#", "Artist", "Genres")
        else:
            table.add_columns("#", "Playlist", "Owner", "Items")

    def _set_active_kind(self, kind: SearchKind) -> None:
        if kind == self._active_kind:
            return
        self._active_kind = kind
        for tab_kind in SEARCH_TABS:
            btn = self.query_one(f"#tab-{tab_kind}", Button)
            if tab_kind == kind:
                btn.add_class("active-tab")
            else:
                btn.remove_class("active-tab")
        self._configure_columns()
        self._items.clear()
        self._offset = 0
        self._total = 0
        self._has_more = False
        if self._query.strip():
            self._run_search(self._query, kind, offset=0, append=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id == "tab-track":
            self._set_active_kind("track")
        elif btn_id == "tab-album":
            self._set_active_kind("album")
        elif btn_id == "tab-artist":
            self._set_active_kind("artist")
        elif btn_id == "tab-playlist":
            self._set_active_kind("playlist")

    def on_input_changed(self, event: Input.Changed) -> None:
        self._query = event.value
        if self._debounce_timer is not None:
            self._debounce_timer.stop()
        cleaned = self._query.strip()
        if not cleaned:
            self._items.clear()
            self._offset = 0
            self._total = 0
            self._has_more = False
            self.query_one("#search-results", SearchResultsTable).clear()
            self.query_one("#search-status", Static).update("Type to search…")
            return
        self.query_one("#search-status", Static).update(f"Searching for “{cleaned}”…")
        self._debounce_timer = self.set_timer(0.3, self._trigger_debounced_search)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        # Move focus down to results table if we already have hits, otherwise search immediately.
        if self._items:
            self.query_one("#search-results", SearchResultsTable).focus()
            return
        if self._debounce_timer is not None:
            self._debounce_timer.stop()
        if event.value.strip():
            self._run_search(event.value.strip(), self._active_kind, offset=0, append=False)

    def _trigger_debounced_search(self) -> None:
        cleaned = self._query.strip()
        if cleaned:
            self._run_search(cleaned, self._active_kind, offset=0, append=False)

    @work(exclusive=True)
    async def _run_search(
        self,
        query: str,
        kind: SearchKind,
        *,
        offset: int = 0,
        append: bool = False,
    ) -> None:
        self._loading = True
        status = self.query_one("#search-status", Static)
        if not append:
            status.update(f"Searching {kind}s for “{query}”…")
        else:
            status.update(f"Loading more {kind}s…")

        try:
            results = await self._api.search(query, types=(kind,), limit=10, offset=offset)
        except SpotifxError as exc:
            self._loading = False
            status.update(f"Search failed: {exc}")
            self.app.notify(str(exc), severity="warning")
            return

        # Ignore if user switched tabs or changed query while awaiting response
        if kind != self._active_kind or query != self._query.strip():
            self._loading = False
            return

        if kind == "track":
            page = results.tracks
        elif kind == "album":
            page = results.albums
        elif kind == "artist":
            page = results.artists
        else:
            page = results.playlists

        table = self.query_one("#search-results", SearchResultsTable)
        if not append:
            self._items = []
            table.clear()

        start_idx = len(self._items) + 1
        new_items: list[Track | Album | Artist | Playlist] = list(page.items)
        self._items.extend(new_items)
        self._offset = page.offset + len(new_items)
        self._total = page.total
        self._has_more = page.has_more and bool(new_items)
        self._loading = False

        for idx, item in enumerate(new_items, start=start_idx):
            table.add_row(*self._format_result_row(idx, item))

        if not self._items:
            status.update(f"No {kind}s found for “{query}”.")
        else:
            more_hint = " (scroll for more)" if self._has_more else ""
            status.update(
                f"Showing {len(self._items)} of {max(self._total, len(self._items))} {kind}s{more_hint}"
            )

    def _format_result_row(
        self, index: int, item: Track | Album | Artist | Playlist
    ) -> tuple[str, ...]:
        if isinstance(item, Track):
            return (
                str(index),
                item.name,
                item.artist_names,
                item.album_name,
                item.duration_formatted,
            )
        if isinstance(item, Album):
            return (
                str(index),
                item.name,
                item.artist_names,
                item.release_date or "—",
                str(item.total_tracks),
            )
        if isinstance(item, Artist):
            return (
                str(index),
                item.name or "Unknown Artist",
                item.genres_formatted,
            )
        return (
            str(index),
            item.name or "Untitled",
            item.owner_name or "—",
            str(item.total_items),
        )

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if (
            self._has_more
            and not self._loading
            and self._items
            and event.cursor_row >= len(self._items) - 3
        ):
            self._run_search(
                self._query.strip(),
                self._active_kind,
                offset=self._offset,
                append=True,
            )

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        idx = event.cursor_row
        if 0 <= idx < len(self._items):
            selected = self._items[idx]
            self.dismiss(SearchSelection(kind=self._active_kind, item=selected))
