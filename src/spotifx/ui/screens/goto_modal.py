"""Modal dialog to jump to the selected or playing track's album or artist."""

from __future__ import annotations

from typing import Literal

from rich.markup import escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Label, ListItem, ListView, Static

from spotifx.api.models import Track

GoToTarget = Literal["album", "artist"]


class GoToListItem(ListItem):
    """ListItem representing either Go to album or Go to artist."""

    def __init__(self, target: GoToTarget, label: str) -> None:
        super().__init__(Label(label, markup=False))
        self.target: GoToTarget = target


class GoToListView(ListView):
    """ListView enhanced with Vim j/k navigation."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]


class GoToModal(ModalScreen[GoToTarget | None]):
    """Modal picker with 'Go to album' and 'Go to artist' actions."""

    BINDINGS = [
        Binding("escape", "close_modal", "Close", show=False),
        Binding("q", "close_modal", "Close", show=False),
        Binding("g", "close_modal", "Close", show=False),
    ]

    def __init__(self, track: Track) -> None:
        super().__init__()
        self._track = track

    def compose(self) -> ComposeResult:
        album_label = "Go to album"
        if self._track.album and self._track.album.name:
            album_label = f"Go to album  —  {self._track.album.name}"

        artist_label = "Go to artist"
        if self._track.artists and self._track.artists[0].name:
            artist_label = f"Go to artist  —  {self._track.artists[0].name}"

        safe_track = escape(self._track.name or "Unknown Track")
        safe_artist = escape(self._track.artist_names)

        with Vertical(id="goto-dialog"):
            yield Static("Go To  [dim](j/k navigate, Enter select, Esc close)[/dim]", id="goto-title")
            yield Static(f"{safe_track}  [dim]— {safe_artist}[/dim]", id="goto-subtitle")
            yield GoToListView(
                GoToListItem("album", album_label),
                GoToListItem("artist", artist_label),
                id="goto-list",
            )

    def on_mount(self) -> None:
        lv = self.query_one("#goto-list", GoToListView)
        lv.index = 0
        lv.focus()

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        event.stop()
        if isinstance(event.item, GoToListItem):
            self.dismiss(event.item.target)
