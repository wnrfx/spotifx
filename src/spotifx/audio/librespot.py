"""Optional go-librespot local REST + WebSocket push playback controller."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
import websockets

from spotifx.api.endpoints import RepeatMode
from spotifx.api.errors import NoActiveDeviceError, SpotifyAPIError
from spotifx.api.models import Album, Artist, Device, ImageObject, PlaybackState, Track
from spotifx.state.store import PlayerStateStore


def _to_websocket_url(base_url: str) -> str:
    parsed = urlparse(base_url.rstrip("/"))
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    path = f"{parsed.path.rstrip('/')}/events"
    return urlunparse((ws_scheme, parsed.netloc, path, "", "", ""))


class LibrespotPlaybackController:
    """Playback controller communicating with a local go-librespot daemon via REST + WebSocket."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:3678",
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=10.0,
        )
        self._ws_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def ws_url(self) -> str:
        return _to_websocket_url(self._base_url)

    async def _request(self, method: str, path: str, *, json_body: Any | None = None) -> Any:
        try:
            response = await self._client.request(method, path, json=json_body)
        except httpx.HTTPError as exc:
            raise SpotifyAPIError(
                f"Cannot reach go-librespot daemon at {self._base_url}: {exc}"
            ) from exc

        if response.status_code == 204 or not response.content.strip():
            return None
        if response.status_code == 404:
            raise NoActiveDeviceError(
                "go-librespot reports no active playback session.",
                status_code=404,
            )
        if response.status_code >= 400:
            raise SpotifyAPIError(
                f"go-librespot error ({response.status_code}): {response.text.strip()}",
                status_code=response.status_code,
            )
        try:
            return response.json()
        except ValueError:
            return None

    async def get_state(self) -> PlaybackState | None:
        data = await self._request("GET", "/status")
        if not isinstance(data, dict):
            return None
        return _playback_state_from_status(data)

    async def play(
        self,
        *,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        offset_uri: str | None = None,
        position_ms: int | None = None,
        device_id: str | None = None,
    ) -> None:
        if context_uri:
            payload: dict[str, Any] = {"uri": context_uri}
            if offset_uri:
                payload["skip_to_uri"] = offset_uri
            await self._request("POST", "/player/play", json_body=payload)
        elif uris:
            target_uri = offset_uri or uris[0]
            await self._request("POST", "/player/play", json_body={"uri": target_uri})
        else:
            await self._request("POST", "/player/resume")

        if position_ms is not None and position_ms > 0:
            await self.seek(position_ms)

    async def pause(self, *, device_id: str | None = None) -> None:
        await self._request("POST", "/player/pause")

    async def next_track(self, *, device_id: str | None = None) -> None:
        await self._request("POST", "/player/next")

    async def previous_track(self, *, device_id: str | None = None) -> None:
        await self._request("POST", "/player/prev")

    async def seek(self, position_ms: int, *, device_id: str | None = None) -> None:
        await self._request("POST", "/player/seek", json_body={"position": max(0, position_ms)})

    async def set_volume(self, percent: int, *, device_id: str | None = None) -> None:
        clamped = max(0, min(100, int(percent)))
        await self._request("POST", "/player/volume", json_body={"volume": clamped})

    async def set_shuffle(self, state: bool, *, device_id: str | None = None) -> None:
        await self._request(
            "POST",
            "/player/shuffle_context",
            json_body={"shuffle_context": state},
        )

    async def set_repeat(self, mode: RepeatMode, *, device_id: str | None = None) -> None:
        if mode == "off":
            await self._request("POST", "/player/repeat_context", json_body={"repeat_context": False})
            await self._request("POST", "/player/repeat_track", json_body={"repeat_track": False})
        elif mode == "context":
            await self._request("POST", "/player/repeat_track", json_body={"repeat_track": False})
            await self._request("POST", "/player/repeat_context", json_body={"repeat_context": True})
        else:
            await self._request("POST", "/player/repeat_context", json_body={"repeat_context": False})
            await self._request("POST", "/player/repeat_track", json_body={"repeat_track": True})

    async def add_to_queue(self, uri: str, *, device_id: str | None = None) -> None:
        if not uri or uri.startswith("spotify:local:"):
            raise SpotifyAPIError("Local tracks cannot be added to queue.")
        await self._request("POST", "/player/add_to_queue", json_body={"uri": uri})

    def start_event_listener(
        self,
        store: PlayerStateStore,
        *,
        on_error: Callable[[str], None] | None = None,
    ) -> asyncio.Task[None]:
        """Start a background reconnecting WebSocket task pushing events into store."""
        self._stop_event.clear()
        self._ws_task = asyncio.create_task(self._ws_loop(store, on_error=on_error))
        return self._ws_task

    async def _ws_loop(
        self,
        store: PlayerStateStore,
        *,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(self.ws_url) as ws:
                    backoff = 1.0
                    async for raw_message in ws:
                        if self._stop_event.is_set():
                            break
                        self._handle_ws_message(raw_message, store)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if on_error is not None:
                    on_error(f"go-librespot WebSocket disconnected ({exc}); reconnecting...")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                except TimeoutError:
                    backoff = min(30.0, backoff * 2.0)

    def _handle_ws_message(self, raw_message: str | bytes, store: PlayerStateStore) -> None:
        try:
            text = raw_message.decode("utf-8") if isinstance(raw_message, bytes) else raw_message
            payload = json.loads(text)
        except (UnicodeDecodeError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        event_type = payload.get("type")
        event_data = payload.get("data")
        if isinstance(event_type, str):
            store.apply_librespot_event(event_type, event_data if isinstance(event_data, dict) else {})

    async def aclose(self) -> None:
        """Stop WebSocket listener and close HTTP client."""
        self._stop_event.set()
        if self._ws_task is not None:
            self._ws_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ws_task
            self._ws_task = None
        if self._owns_client:
            await self._client.aclose()


def _playback_state_from_status(data: dict[str, Any]) -> PlaybackState:
    track_raw = data.get("track")
    track: Track | None = None
    if isinstance(track_raw, dict) and (track_raw.get("uri") or track_raw.get("name")):
        uri = str(track_raw.get("uri") or "")
        artists = [Artist(name=str(a)) for a in (track_raw.get("artist_names") or []) if a]
        cover_url = track_raw.get("album_cover_url")
        images = [ImageObject(url=str(cover_url))] if cover_url else []
        track = Track(
            id=uri.split(":")[-1] if uri.startswith("spotify:track:") else None,
            name=str(track_raw.get("name") or ""),
            uri=uri,
            duration_ms=int(track_raw.get("duration") or 0),
            artists=artists,
            album=Album(name=str(track_raw.get("album_name") or ""), images=images),
        )

    vol = data.get("volume")
    vol_steps = data.get("volume_steps") or 100
    volume_pct: int | None = None
    if vol is not None and vol_steps:
        volume_pct = max(0, min(100, round((float(vol) / float(vol_steps)) * 100)))

    repeat_state = "off"
    if data.get("repeat_track"):
        repeat_state = "track"
    elif data.get("repeat_context"):
        repeat_state = "context"

    device = Device(
        id=str(data.get("device_id") or "librespot"),
        is_active=not bool(data.get("stopped")),
        name=str(data.get("device_name") or "go-librespot"),
        type=str(data.get("device_type") or "Computer"),
        volume_percent=volume_pct,
        supports_volume=True,
    )

    is_playing = not bool(data.get("paused", True)) and not bool(data.get("stopped", False))
    position = 0
    if isinstance(track_raw, dict) and track_raw.get("position") is not None:
        position = int(track_raw["position"])
    elif data.get("position") is not None:
        position = int(data["position"])

    return PlaybackState(
        device=device,
        repeat_state=repeat_state,
        shuffle_state=bool(data.get("shuffle_context", False)),
        progress_ms=position,
        is_playing=is_playing,
        item=track,
    )
