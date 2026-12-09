"""Scrollable keybindings cheat-sheet overlay modal."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

KEYBINDINGS_HELP: tuple[tuple[str, str], ...] = (
    ("j / k  or  ↑ / ↓", "Navigate rows and sidebar items"),
    ("h / l  or  Tab", "Switch focus between Sidebar, Track Table, and Lyrics"),
    ("Enter", "Play selected track (in context) or open playlist / album"),
    ("Space", "Toggle Play / Pause"),
    ("n / p", "Next / Previous track"),
    ("[ / ]", "Seek backward / forward by seek_step_ms"),
    ("- / +", "Decrease / Increase volume by volume_step"),
    ("/", "Open Search modal (Tracks / Albums / Playlists)"),
    ("d", "Open Spotify Connect Device Switcher modal"),
    ("a", "Add selected track to playback queue"),
    ("f", "Toggle Save / Unsave selected (or playing) track"),
    ("s / r", "Toggle Shuffle / Cycle Repeat (off → context → track)"),
    ("b", "Toggle Sidebar visibility"),
    ("c", "Toggle Lyrics panel (synced / plain)"),
    ("g", "Go to album / Go to artist for selected or playing track"),
    ("?", "Open / Close this Help overlay"),
    ("q", "Quit spotifx cleanly"),
)


class HelpModal(ModalScreen[None]):
    """Scrollable table of all spotifx keybindings."""

    BINDINGS = [
        Binding("escape", "close_modal", "Close", show=False),
        Binding("question_mark", "close_modal", "Close", show=False),
        Binding("q", "close_modal", "Close", show=False),
        Binding("j", "scroll_down", "Down", show=False),
        Binding("k", "scroll_up", "Up", show=False),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(id="help-dialog"):
            yield Static("spotifx Keybindings", id="help-title")
            yield DataTable(id="help-table", cursor_type="row")
            yield Static("Press Esc, ?, or q to close", id="help-footer")

    def on_mount(self) -> None:
        table = self.query_one("#help-table", DataTable)
        table.add_columns("Key", "Action")
        for key, desc in KEYBINDINGS_HELP:
            table.add_row(key, desc)
        table.focus()

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def action_scroll_down(self) -> None:
        self.query_one("#help-table", DataTable).action_cursor_down()

    def action_scroll_up(self) -> None:
        self.query_one("#help-table", DataTable).action_cursor_up()
