"""Pure Spotify Web API remote playback controller implementation."""

from __future__ import annotations

from spotifx.api.endpoints import RepeatMode, SpotifyAPI
from spotifx.api.models import PlaybackState


class WebPlaybackController:
    """Routes all playback commands through Spotify Web API endpoints."""

    def __init__(self, api: SpotifyAPI) -> None:
        self._api = api

    async def get_state(self) -> PlaybackState | None:
        return await self._api.get_playback_state()

    async def play(
        self,
        *,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        offset_uri: str | None = None,
        position_ms: int | None = None,
        device_id: str | None = None,
    ) -> None:
        await self._api.play(
            context_uri=context_uri,
            uris=uris,
            offset_uri=offset_uri,
            position_ms=position_ms,
            device_id=device_id,
        )

    async def pause(self, *, device_id: str | None = None) -> None:
        await self._api.pause(device_id=device_id)

    async def next_track(self, *, device_id: str | None = None) -> None:
        await self._api.next_track(device_id=device_id)

    async def previous_track(self, *, device_id: str | None = None) -> None:
        await self._api.previous_track(device_id=device_id)

    async def seek(self, position_ms: int, *, device_id: str | None = None) -> None:
        await self._api.seek(position_ms, device_id=device_id)

    async def set_volume(self, percent: int, *, device_id: str | None = None) -> None:
        await self._api.set_volume(percent, device_id=device_id)

    async def set_shuffle(self, state: bool, *, device_id: str | None = None) -> None:
        await self._api.set_shuffle(state, device_id=device_id)

    async def set_repeat(self, mode: RepeatMode, *, device_id: str | None = None) -> None:
        await self._api.set_repeat(mode, device_id=device_id)

    async def add_to_queue(self, uri: str, *, device_id: str | None = None) -> None:
        await self._api.add_to_queue(uri, device_id=device_id)

    async def aclose(self) -> None:
        # SpotifyAPI lifecycle is owned by the application.
        return None
