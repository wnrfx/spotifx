"""Scrollable main Track DataTable with Vim keys, local track dimming, and auto-pagination."""

from __future__ import annotations

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.coordinate import Coordinate
from textual.message import Message
from textual.widgets import DataTable, Static

from spotifx.api.models import Track

# Matches $accent in styles.tcss (cell renderables cannot reference CSS variables).
PLAYING_STYLE = "bold #1db954"
PLAYING_MARKER = "▶"


class TrackDataTable(DataTable[object]):
    """DataTable enhanced with Vim j/k row navigation and explicit user-selection tracking."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.user_has_selected: bool = False

    def on_key(self, event: events.Key) -> None:
        if event.key in {"j", "k", "up", "down", "pageup", "pagedown", "home", "end"}:
            self.user_has_selected = True

    def on_click(self) -> None:
        self.user_has_selected = True


class TrackTableView(Vertical):
    """Main content pane displaying a view header and paginated track DataTable."""

    class TrackActivated(Message):
        """Posted when the user presses Enter on a track row."""

        def __init__(self, track: Track, context_uri: str | None, index: int) -> None:
            super().__init__()
            self.track = track
            self.context_uri = context_uri
            self.index = index

    class LoadMoreRequested(Message):
        """Posted when the cursor approaches within 3 rows of the bottom and more pages exist."""

    def __init__(self, *, id: str | None = "content-pane") -> None:
        super().__init__(id=id)
        self._view_title: str = "Liked Songs"
        self._tracks: list[Track] = []
        self._context_uri: str | None = None
        self._total: int = 0
        self._has_more: bool = False
        self._loading_more: bool = False
        self._playing_uri: str | None = None

    def compose(self) -> ComposeResult:
        yield Static("Liked Songs", id="content-header")
        yield TrackDataTable(id="track-table", cursor_type="row")

    def on_mount(self) -> None:
        table = self.table
        table.add_columns("#", "Title", "Artist", "Album", "Time")

    @property
    def table(self) -> TrackDataTable:
        return self.query_one("#track-table", TrackDataTable)

    @property
    def tracks(self) -> list[Track]:
        return self._tracks

    @property
    def context_uri(self) -> str | None:
        return self._context_uri

    @property
    def has_more(self) -> bool:
        return self._has_more

    @property
    def user_has_selected(self) -> bool:
        return self.table.user_has_selected

    def focus_table(self) -> None:
        self.table.focus()

    def set_loading(self, title: str) -> None:
        self._view_title = title
        self._loading_more = True
        self.query_one("#content-header", Static).update(f"{title}  [dim](loading…)[/dim]")

    def set_tracks(
        self,
        *,
        title: str,
        tracks: list[Track],
        context_uri: str | None = None,
        total: int | None = None,
        has_more: bool = False,
    ) -> None:
        """Replace table rows with a new view's tracks."""
        self._view_title = title
        self._tracks = list(tracks)
        self._context_uri = context_uri
        self._total = total if total is not None else len(self._tracks)
        self._has_more = has_more
        self._loading_more = False

        table = self.table
        table.user_has_selected = False
        table.clear()
        for idx, track in enumerate(self._tracks, start=1):
            table.add_row(*self._format_row(idx, track))
        self._refresh_header()

    def append_tracks(
        self,
        tracks: list[Track],
        *,
        total: int | None = None,
        has_more: bool = False,
    ) -> None:
        """Append the next page of tracks without losing cursor position."""
        start_idx = len(self._tracks) + 1
        self._tracks.extend(tracks)
        if total is not None:
            self._total = total
        else:
            self._total = max(self._total, len(self._tracks))
        self._has_more = has_more
        self._loading_more = False

        table = self.table
        for idx, track in enumerate(tracks, start=start_idx):
            table.add_row(*self._format_row(idx, track))
        self._refresh_header()

    def set_playing_uri(self, uri: str | None) -> None:
        """Highlight the row(s) for the current track, restoring the previously playing ones."""
        uri = uri or None
        if uri == self._playing_uri:
            return
        previous_uri = self._playing_uri
        self._playing_uri = uri
        table = self.table
        for row, track in enumerate(self._tracks):
            if track.uri and track.uri in (previous_uri, uri):
                for column, value in enumerate(self._format_row(row + 1, track)):
                    table.update_cell_at(Coordinate(row, column), value)

    def selected_track(self) -> Track | None:
        """Return the currently highlighted track, or None if table is empty."""
        if not self._tracks:
            return None
        row_idx = self.table.cursor_row
        if 0 <= row_idx < len(self._tracks):
            return self._tracks[row_idx]
        return None

    def _format_row(self, index: int, track: Track) -> tuple[object, ...]:
        if self._playing_uri is not None and track.uri == self._playing_uri:
            title = f"{track.name} [local]" if track.is_local_track else track.name
            return tuple(
                Text(value, style=PLAYING_STYLE)
                for value in (
                    PLAYING_MARKER,
                    title,
                    track.artist_names,
                    track.album_name,
                    track.duration_formatted,
                )
            )
        if track.is_local_track:
            return (
                Text(str(index), style="dim"),
                Text(f"{track.name} [local]", style="dim italic"),
                Text(track.artist_names, style="dim"),
                Text(track.album_name, style="dim"),
                Text(track.duration_formatted, style="dim"),
            )
        return (
            str(index),
            track.name,
            track.artist_names,
            track.album_name,
            track.duration_formatted,
        )

    def _refresh_header(self) -> None:
        loaded = len(self._tracks)
        total = max(self._total, loaded)
        count_text = f"{loaded}/{total} tracks" if loaded < total else f"{total} tracks"
        suffix = "  [dim](loading more…)[/dim]" if self._loading_more else ""
        self.query_one("#content-header", Static).update(
            f"{self._view_title}  [dim]— {count_text}[/dim]{suffix}"
        )

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if (
            self._has_more
            and not self._loading_more
            and self._tracks
            and event.cursor_row >= len(self._tracks) - 3
        ):
            self._loading_more = True
            self._refresh_header()
            self.post_message(self.LoadMoreRequested())

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        idx = event.cursor_row
        if 0 <= idx < len(self._tracks):
            self.post_message(self.TrackActivated(self._tracks[idx], self._context_uri, idx))
