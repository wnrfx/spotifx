"""Modal dialog to jump to the currently playing or selected track's album or artist."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from rich.markup import escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, ListItem, ListView, Static

from spotifx.api.models import Track

GoToTarget = Literal["album", "artist"]
GoToSource = Literal["playing", "selected"]


@dataclass(frozen=True, slots=True)
class GoToSelection:
    """Result returned when the user chooses an action in GoToModal."""

    target: GoToTarget
    track: Track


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


def _same_track(a: Track | None, b: Track | None) -> bool:
    if a is None or b is None:
        return False
    if a.uri and b.uri:
        return a.uri == b.uri
    return a.name == b.name and a.artist_names == b.artist_names


class GoToModal(ModalScreen[GoToSelection | None]):
    """Modal picker with 'Go to album' and 'Go to artist' actions."""

    BINDINGS = [
        Binding("escape", "close_modal", "Close", show=False),
        Binding("q", "close_modal", "Close", show=False),
        Binding("g", "close_modal", "Close", show=False),
        Binding("tab", "toggle_source", "Switch Track", show=False),
        Binding("h", "select_playing", "Now Playing", show=False),
        Binding("l", "select_selected", "Selected", show=False),
        Binding("left", "select_playing", "Now Playing", show=False),
        Binding("right", "select_selected", "Selected", show=False),
    ]

    def __init__(
        self,
        *,
        playing_track: Track | None = None,
        selected_track: Track | None = None,
        default_source: GoToSource = "playing",
    ) -> None:
        super().__init__()
        self._playing_track = playing_track
        self._selected_track = selected_track
        self._has_both = (
            playing_track is not None
            and selected_track is not None
            and not _same_track(playing_track, selected_track)
        )
        if self._has_both:
            self._active_source: GoToSource = default_source
        elif playing_track is not None:
            self._active_source = "playing"
        else:
            self._active_source = "selected"

    @property
    def active_source(self) -> GoToSource:
        return self._active_source

    @property
    def active_track(self) -> Track | None:
        if self._active_source == "playing":
            return self._playing_track or self._selected_track
        return self._selected_track or self._playing_track

    def compose(self) -> ComposeResult:
        with Vertical(id="goto-dialog"):
            yield Static("Go To", id="goto-title")
            if self._has_both:
                with Horizontal(id="goto-tabs"):
                    yield Button(
                        "Now Playing",
                        id="goto-tab-playing",
                        classes="active-tab" if self._active_source == "playing" else "",
                    )
                    yield Button(
                        "Selected",
                        id="goto-tab-selected",
                        classes="active-tab" if self._active_source == "selected" else "",
                    )
            yield Static("", id="goto-subtitle")
            yield GoToListView(id="goto-list")

    def on_mount(self) -> None:
        self._refresh_options()
        self.query_one("#goto-list", GoToListView).focus()

    def _refresh_options(self) -> None:
        track = self.active_track
        subtitle = self.query_one("#goto-subtitle", Static)
        lv = self.query_one("#goto-list", GoToListView)

        if self._has_both:
            self.query_one("#goto-tab-playing", Button).set_class(
                self._active_source == "playing", "active-tab"
            )
            self.query_one("#goto-tab-selected", Button).set_class(
                self._active_source == "selected", "active-tab"
            )

        if track is None:
            subtitle.update("No track available")
            lv.clear()
            return

        safe_track = escape(track.name or "Unknown Track")
        safe_artist = escape(track.artist_names)
        subtitle.update(f"{safe_track}  [dim]— {safe_artist}[/dim]")

        album_label = "Go to album"
        if track.album and track.album.name:
            album_label = f"Go to album  —  {track.album.name}"

        artist_label = "Go to artist"
        if track.artists and track.artists[0].name:
            artist_label = f"Go to artist  —  {track.artists[0].name}"

        prev_idx = lv.index if lv.index is not None else 0
        lv.clear()
        lv.append(GoToListItem("album", album_label))
        lv.append(GoToListItem("artist", artist_label))
        lv.index = min(prev_idx, 1)

    def _set_source(self, source: GoToSource) -> None:
        if not self._has_both or source == self._active_source:
            return
        self._active_source = source
        self._refresh_options()
        self.query_one("#goto-list", GoToListView).focus()

    def action_toggle_source(self) -> None:
        if not self._has_both:
            return
        self._set_source("selected" if self._active_source == "playing" else "playing")

    def action_select_playing(self) -> None:
        self._set_source("playing")

    def action_select_selected(self) -> None:
        self._set_source("selected")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "goto-tab-playing":
            self._set_source("playing")
        elif event.button.id == "goto-tab-selected":
            self._set_source("selected")

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        event.stop()
        track = self.active_track
        if isinstance(event.item, GoToListItem) and track is not None:
            self.dismiss(GoToSelection(target=event.item.target, track=track))
