"""Toggleable left navigation sidebar (Liked Songs, Recently Played, Queue, Playlists)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Label, ListItem, ListView, Static

from spotifx.api.models import Playlist

NavKind = Literal["liked", "recent", "queue", "playlist"]


@dataclass(slots=True)
class NavItem:
    """Descriptor for a selectable sidebar navigation entry."""

    kind: NavKind
    label: str
    playlist: Playlist | None = None


class SidebarListItem(ListItem):
    """ListItem carrying a NavItem payload."""

    def __init__(self, nav_item: NavItem) -> None:
        super().__init__(Label(nav_item.label))
        self.nav_item = nav_item


class SidebarListView(ListView):
    """ListView enhanced with Vim j/k navigation."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]


class Sidebar(Vertical):
    """Left navigation panel with Library views and user playlists."""

    class ItemSelected(Message):
        """Posted when the user activates a sidebar item."""

        def __init__(self, nav_item: NavItem) -> None:
            super().__init__()
            self.nav_item = nav_item

    def __init__(self, *, id: str | None = "sidebar") -> None:
        super().__init__(id=id)
        self._playlists: list[Playlist] = []

    def compose(self) -> ComposeResult:
        yield Static("SPOTIFX", id="sidebar-title")
        yield SidebarListView(
            SidebarListItem(NavItem(kind="liked", label="♥  Liked Songs")),
            SidebarListItem(NavItem(kind="recent", label="⏱  Recently Played")),
            SidebarListItem(NavItem(kind="queue", label="≡  Queue")),
            id="sidebar-list",
        )

    @property
    def list_view(self) -> SidebarListView:
        return self.query_one("#sidebar-list", SidebarListView)

    def focus_list(self) -> None:
        self.list_view.focus()

    def set_playlists(self, playlists: list[Playlist]) -> None:
        """Replace user playlists below the built-in library views."""
        self._playlists = list(playlists)
        lv = self.list_view
        lv.clear()
        lv.append(SidebarListItem(NavItem(kind="liked", label="♥  Liked Songs")))
        lv.append(SidebarListItem(NavItem(kind="recent", label="⏱  Recently Played")))
        lv.append(SidebarListItem(NavItem(kind="queue", label="≡  Queue")))
        for playlist in self._playlists:
            title = playlist.name or "Untitled Playlist"
            lv.append(
                SidebarListItem(
                    NavItem(
                        kind="playlist",
                        label=f"♪  {title}",
                        playlist=playlist,
                    )
                )
            )

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        event.stop()
        if isinstance(event.item, SidebarListItem):
            self.post_message(self.ItemSelected(event.item.nav_item))
