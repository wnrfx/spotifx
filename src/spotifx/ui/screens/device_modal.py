"""Spotify Connect device switcher modal."""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Label, ListItem, ListView, Static

from spotifx.api.endpoints import SpotifyAPI
from spotifx.api.errors import SpotifxError
from spotifx.api.models import Device


class DeviceListItem(ListItem):
    """ListItem wrapping a Spotify Connect Device."""

    def __init__(self, device: Device) -> None:
        marker = "●" if device.is_active else "○"
        vol = f"{device.volume_percent}%" if device.supports_volume and device.volume_percent is not None else "Vol N/A"
        label = f"{marker}  {device.name}  ({device.type})  [{vol}]"
        super().__init__(Label(label))
        self.device = device


class DeviceListView(ListView):
    """ListView enhanced with Vim j/k bindings."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]


class DeviceModal(ModalScreen[Device | None]):
    """Modal picker listing available Spotify Connect devices."""

    BINDINGS = [
        Binding("escape", "close_modal", "Close", show=False),
        Binding("q", "close_modal", "Close", show=False),
        Binding("r", "refresh_devices", "Refresh", show=False),
    ]

    def __init__(self, api: SpotifyAPI, *, prompt_reason: str | None = None) -> None:
        super().__init__()
        self._api = api
        self._prompt_reason = prompt_reason

    def compose(self) -> ComposeResult:
        with Vertical(id="device-dialog"):
            yield Static("Spotify Connect Devices  [dim](Enter select, r refresh, Esc close)[/dim]", id="device-title")
            status_text = self._prompt_reason or "Loading devices…"
            yield Static(status_text, id="device-status")
            yield DeviceListView(id="device-list")

    def on_mount(self) -> None:
        self.query_one("#device-list", DeviceListView).focus()
        self._load_devices()

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def action_refresh_devices(self) -> None:
        self._load_devices()

    @work(exclusive=True)
    async def _load_devices(self) -> None:
        status = self.query_one("#device-status", Static)
        lv = self.query_one("#device-list", DeviceListView)
        status.update(self._prompt_reason or "Fetching available devices…")
        try:
            devices = await self._api.get_devices()
        except SpotifxError as exc:
            status.update(f"Failed to fetch devices: {exc}")
            self.app.notify(str(exc), severity="error")
            return

        lv.clear()
        if not devices:
            status.update(
                "No devices found. Open Spotify on any device (or start go-librespot) and press r."
            )
            return

        active_idx = 0
        for idx, dev in enumerate(devices):
            lv.append(DeviceListItem(dev))
            if dev.is_active:
                active_idx = idx

        lv.index = active_idx
        status.update(
            self._prompt_reason
            or f"{len(devices)} device(s) available — select one to transfer playback."
        )

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        event.stop()
        if isinstance(event.item, DeviceListItem):
            self.dismiss(event.item.device)
