"""High-level typed Spotify Web API endpoints (post-2025/2026 compliant)."""

from __future__ import annotations

from typing import Any, Literal

from spotifx.api.client import SpotifyClient
from spotifx.api.errors import SpotifyAPIError
from spotifx.api.models import (
    Album,
    Device,
    Page,
    PlaybackState,
    Playlist,
    QueueResponse,
    SearchResults,
    Track,
)

RepeatMode = Literal["off", "context", "track"]


def _is_local_uri(uri: str) -> bool:
    return not uri or uri.startswith("spotify:local:")


def _extract_track_from_entry(entry: Any) -> Track | None:
    """Extract a Track from playlist/library entries, supporting both `item` and legacy `track`."""
    if not isinstance(entry, dict):
        return None
    raw_track = entry.get("item")
    if raw_track is None:
        raw_track = entry.get("track")
    if raw_track is None and "uri" in entry and "name" in entry:
        raw_track = entry
    if not isinstance(raw_track, dict):
        return None
    # Skip non-track items (e.g. podcast episodes) if explicitly typed as something else.
    item_type = raw_track.get("type")
    if item_type is not None and item_type != "track":
        return None
    is_local = bool(entry.get("is_local") or raw_track.get("is_local"))
    if is_local and not raw_track.get("is_local"):
        raw_track = {**raw_track, "is_local": True}
    return Track.model_validate(raw_track)


def _extract_album_from_entry(entry: Any) -> Album | None:
    """Extract an Album from /me/albums entries (supports wrapped `album` or direct album object)."""
    if not isinstance(entry, dict):
        return None
    raw_album = entry.get("album")
    if raw_album is None and "uri" in entry and "name" in entry:
        raw_album = entry
    if not isinstance(raw_album, dict):
        return None
    return Album.model_validate(raw_album)


class SpotifyAPI:
    """High-level typed wrapper around SpotifyClient for player, library, playlists, and search."""

    def __init__(self, client: SpotifyClient) -> None:
        self.client = client

    async def aclose(self) -> None:
        await self.client.aclose()

    # --- Player Endpoints ---

    async def get_playback_state(self) -> PlaybackState | None:
        data = await self.client.get("/me/player")
        if data is None:
            return None
        return PlaybackState.model_validate(data)

    async def get_devices(self) -> list[Device]:
        data = await self.client.get("/me/player/devices")
        if not isinstance(data, dict):
            return []
        raw_devices = data.get("devices") or []
        return [Device.model_validate(d) for d in raw_devices if isinstance(d, dict)]

    async def transfer_playback(self, device_id: str, *, play: bool = True) -> None:
        await self.client.put(
            "/me/player",
            json={"device_ids": [device_id], "play": play},
        )

    async def play(
        self,
        *,
        context_uri: str | None = None,
        uris: list[str] | None = None,
        offset_uri: str | None = None,
        offset_position: int | None = None,
        position_ms: int | None = None,
        device_id: str | None = None,
    ) -> None:
        """Start or resume playback with context awareness and local track safety."""
        body: dict[str, Any] = {}
        if context_uri:
            body["context_uri"] = context_uri
            if offset_uri:
                if _is_local_uri(offset_uri):
                    raise SpotifyAPIError("Local tracks cannot be played via Spotify Web API.")
                body["offset"] = {"uri": offset_uri}
            elif offset_position is not None:
                body["offset"] = {"position": offset_position}
        elif uris is not None:
            playable = [u for u in uris if not _is_local_uri(u)]
            if not playable:
                raise SpotifyAPIError("Local tracks cannot be played via Spotify Web API.")
            body["uris"] = playable
            if offset_uri:
                if _is_local_uri(offset_uri):
                    raise SpotifyAPIError("Local tracks cannot be played via Spotify Web API.")
                body["offset"] = {"uri": offset_uri}
            elif offset_position is not None:
                body["offset"] = {"position": offset_position}

        if position_ms is not None:
            body["position_ms"] = max(0, position_ms)

        await self.client.put(
            "/me/player/play",
            params={"device_id": device_id} if device_id else None,
            json=body or None,
        )

    async def pause(self, *, device_id: str | None = None) -> None:
        await self.client.put(
            "/me/player/pause",
            params={"device_id": device_id} if device_id else None,
        )

    async def next_track(self, *, device_id: str | None = None) -> None:
        await self.client.post(
            "/me/player/next",
            params={"device_id": device_id} if device_id else None,
        )

    async def previous_track(self, *, device_id: str | None = None) -> None:
        await self.client.post(
            "/me/player/previous",
            params={"device_id": device_id} if device_id else None,
        )

    async def seek(self, position_ms: int, *, device_id: str | None = None) -> None:
        await self.client.put(
            "/me/player/seek",
            params={"position_ms": max(0, position_ms), "device_id": device_id},
        )

    async def set_volume(self, volume_percent: int, *, device_id: str | None = None) -> None:
        clamped = max(0, min(100, int(volume_percent)))
        await self.client.put(
            "/me/player/volume",
            params={"volume_percent": clamped, "device_id": device_id},
        )

    async def set_shuffle(self, state: bool, *, device_id: str | None = None) -> None:
        await self.client.put(
            "/me/player/shuffle",
            params={"state": "true" if state else "false", "device_id": device_id},
        )

    async def set_repeat(self, mode: RepeatMode, *, device_id: str | None = None) -> None:
        await self.client.put(
            "/me/player/repeat",
            params={"state": mode, "device_id": device_id},
        )

    async def add_to_queue(self, uri: str, *, device_id: str | None = None) -> None:
        if _is_local_uri(uri):
            raise SpotifyAPIError("Local tracks cannot be added to the playback queue.")
        await self.client.post(
            "/me/player/queue",
            params={"uri": uri, "device_id": device_id},
        )

    async def get_queue(self) -> QueueResponse:
        data = await self.client.get("/me/player/queue")
        if not isinstance(data, dict):
            return QueueResponse()
        return QueueResponse.model_validate(data)

    async def get_recently_played(self, *, limit: int = 20) -> list[Track]:
        data = await self.client.get(
            "/me/player/recently-played",
            params={"limit": max(1, min(50, limit))},
        )
        if not isinstance(data, dict):
            return []
        tracks: list[Track] = []
        for entry in data.get("items") or []:
            track = _extract_track_from_entry(entry)
            if track is not None:
                tracks.append(track)
        return tracks

    # --- Unified Library Endpoints (Post-2025/2026) ---

    async def get_saved_tracks(self, *, limit: int = 20, offset: int = 0) -> Page[Track]:
        data = await self.client.get(
            "/me/tracks",
            params={"limit": max(1, min(50, limit)), "offset": max(0, offset)},
        )
        if not isinstance(data, dict):
            return Page[Track](limit=limit, offset=offset)
        tracks: list[Track] = []
        for entry in data.get("items") or []:
            track = _extract_track_from_entry(entry)
            if track is not None:
                tracks.append(track)
        return Page[Track](
            items=tracks,
            total=int(data.get("total") or 0),
            limit=int(data.get("limit") or limit),
            offset=int(data.get("offset") or offset),
            next=data.get("next"),
            previous=data.get("previous"),
        )

    async def get_saved_albums(self, *, limit: int = 20, offset: int = 0) -> Page[Album]:
        """Fetch the current user's saved albums via GET /v1/me/albums."""
        data = await self.client.get(
            "/me/albums",
            params={"limit": max(1, min(50, limit)), "offset": max(0, offset)},
        )
        if not isinstance(data, dict):
            return Page[Album](limit=limit, offset=offset)
        albums: list[Album] = []
        for entry in data.get("items") or []:
            album = _extract_album_from_entry(entry)
            if album is not None:
                albums.append(album)
        return Page[Album](
            items=albums,
            total=int(data.get("total") or 0),
            limit=int(data.get("limit") or limit),
            offset=int(data.get("offset") or offset),
            next=data.get("next"),
            previous=data.get("previous"),
        )

    async def save_to_library(self, uris: list[str]) -> None:
        valid = [u for u in uris if not _is_local_uri(u)]
        if not valid:
            raise SpotifyAPIError("Local tracks cannot be saved to your Spotify library.")
        await self.client.put("/me/library", params={"uris": ",".join(valid)})

    async def remove_from_library(self, uris: list[str]) -> None:
        valid = [u for u in uris if not _is_local_uri(u)]
        if not valid:
            raise SpotifyAPIError("Local tracks cannot be removed from your Spotify library.")
        await self.client.delete("/me/library", params={"uris": ",".join(valid)})

    async def check_library_contains(self, uris: list[str]) -> list[bool]:
        if not uris:
            return []
        valid_indices = [i for i, u in enumerate(uris) if not _is_local_uri(u)]
        if not valid_indices:
            return [False] * len(uris)
        valid_uris = [uris[i] for i in valid_indices]
        data = await self.client.get(
            "/me/library/contains",
            params={"uris": ",".join(valid_uris)},
        )
        results = [False] * len(uris)
        if isinstance(data, list):
            for idx, flag in zip(valid_indices, data, strict=False):
                results[idx] = bool(flag)
        return results

    # --- Playlist Endpoints (Post-2025/2026) ---

    async def get_user_playlists(self, *, limit: int = 20, offset: int = 0) -> Page[Playlist]:
        data = await self.client.get(
            "/me/playlists",
            params={"limit": max(1, min(50, limit)), "offset": max(0, offset)},
        )
        if not isinstance(data, dict):
            return Page[Playlist](limit=limit, offset=offset)
        return Page[Playlist].model_validate(data)

    async def get_playlist_items(
        self,
        playlist_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> Page[Track]:
        """Read playlist items via /v1/playlists/{playlist_id}/items (graceful fallback on legacy shapes)."""
        data = await self.client.get(
            f"/playlists/{playlist_id}/items",
            params={"limit": max(1, min(50, limit)), "offset": max(0, offset)},
        )
        if not isinstance(data, dict):
            return Page[Track](limit=limit, offset=offset)
        tracks: list[Track] = []
        for entry in data.get("items") or []:
            track = _extract_track_from_entry(entry)
            if track is not None:
                tracks.append(track)
        return Page[Track](
            items=tracks,
            total=int(data.get("total") or 0),
            limit=int(data.get("limit") or limit),
            offset=int(data.get("offset") or offset),
            next=data.get("next"),
            previous=data.get("previous"),
        )

    async def create_playlist(
        self,
        name: str,
        *,
        description: str = "",
        public: bool = False,
    ) -> Playlist:
        """Create a playlist via POST /v1/me/playlists."""
        data = await self.client.post(
            "/me/playlists",
            json={"name": name, "description": description, "public": public},
        )
        return Playlist.model_validate(data)

    async def add_items_to_playlist(self, playlist_id: str, uris: list[str]) -> None:
        valid = [u for u in uris if not _is_local_uri(u)]
        if not valid:
            raise SpotifyAPIError("Local tracks cannot be added to playlists.")
        await self.client.post(f"/playlists/{playlist_id}/items", json={"uris": valid})

    async def remove_items_from_playlist(self, playlist_id: str, uris: list[str]) -> None:
        valid = [u for u in uris if not _is_local_uri(u)]
        if not valid:
            raise SpotifyAPIError("Local tracks cannot be removed from playlists.")
        await self.client.delete(
            f"/playlists/{playlist_id}/items",
            json={"tracks": [{"uri": u} for u in valid]},
        )

    # --- Album Endpoints ---

    async def get_album(self, album_id: str) -> Album:
        data = await self.client.get(f"/albums/{album_id}")
        return Album.model_validate(data)

    async def get_album_tracks(
        self,
        album_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
        album: Album | None = None,
    ) -> Page[Track]:
        data = await self.client.get(
            f"/albums/{album_id}/tracks",
            params={"limit": max(1, min(50, limit)), "offset": max(0, offset)},
        )
        if not isinstance(data, dict):
            return Page[Track](limit=limit, offset=offset)
        page = Page[Track].model_validate(data)
        if album is not None:
            page.items = [
                t.model_copy(update={"album": album}) if t.album is None else t
                for t in page.items
            ]
        return page

    # --- Artist Endpoints ---

    async def get_artist_top_tracks(self, artist_id: str) -> list[Track]:
        """Fetch an artist's top tracks via GET /v1/artists/{artist_id}/top-tracks."""
        data = await self.client.get(f"/artists/{artist_id}/top-tracks")
        if not isinstance(data, dict):
            return []
        tracks: list[Track] = []
        for entry in data.get("tracks") or []:
            track = _extract_track_from_entry(entry)
            if track is not None:
                tracks.append(track)
        return tracks

    # --- Search Endpoint ---

    async def search(
        self,
        query: str,
        *,
        types: tuple[str, ...] = ("track", "album", "artist", "playlist"),
        limit: int = 10,
        offset: int = 0,
    ) -> SearchResults:
        """Search Spotify catalog with Dev Mode friendly limit=10 default and offset pagination."""
        cleaned = query.strip()
        if not cleaned:
            return SearchResults()
        data = await self.client.get(
            "/search",
            params={
                "q": cleaned,
                "type": ",".join(types),
                "limit": max(1, min(10, limit)),
                "offset": max(0, offset),
            },
        )
        if not isinstance(data, dict):
            return SearchResults()
        return SearchResults.model_validate(data)
