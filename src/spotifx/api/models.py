"""Pydantic v2 models for Spotify Web API responses."""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

T = TypeVar("T")


def _none_to_empty_list(value: Any) -> Any:
    return [] if value is None else value


def _filter_non_null_list(value: Any) -> Any:
    if value is None:
        return []
    if isinstance(value, list):
        return [item for item in value if item is not None]
    return value


def select_cover_url(images: list[ImageObject], target_width: int = 300) -> str | None:
    """Pick the image closest to target_width (~300px), falling back to the first image."""
    if not images:
        return None
    sized = [img for img in images if img.width is not None]
    if sized:
        best = min(sized, key=lambda img: abs((img.width or 0) - target_width))
        return best.url
    return images[0].url


def format_duration_ms(duration_ms: int | None) -> str:
    """Format milliseconds as MM:SS."""
    total_seconds = max(0, (duration_ms or 0) // 1000)
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes:02d}:{seconds:02d}"


class SpotifyBaseModel(BaseModel):
    """Base model ignoring unknown or deprecated Spotify payload fields."""

    model_config = ConfigDict(extra="ignore")


class ImageObject(SpotifyBaseModel):
    """Spotify image asset metadata."""

    url: str
    height: int | None = None
    width: int | None = None


class Artist(SpotifyBaseModel):
    """Spotify artist object."""

    id: str | None = None
    name: str = ""
    uri: str | None = None
    genres: list[str] = Field(default_factory=list)
    images: list[ImageObject] = Field(default_factory=list)

    @field_validator("genres", "images", mode="before")
    @classmethod
    def _coerce_lists(cls, value: Any) -> Any:
        return _filter_non_null_list(value)

    @property
    def genres_formatted(self) -> str:
        return ", ".join(self.genres[:3]) if self.genres else "—"

    @property
    def cover_url(self) -> str | None:
        return select_cover_url(self.images)


class Album(SpotifyBaseModel):
    """Spotify album object."""

    id: str | None = None
    name: str = ""
    uri: str | None = None
    images: list[ImageObject] = Field(default_factory=list)
    artists: list[Artist] = Field(default_factory=list)
    release_date: str | None = None
    total_tracks: int = 0
    album_type: str | None = None

    @field_validator("images", "artists", mode="before")
    @classmethod
    def _coerce_lists(cls, value: Any) -> Any:
        return _filter_non_null_list(value)

    @property
    def artist_names(self) -> str:
        names = [a.name for a in self.artists if a.name]
        return ", ".join(names) if names else "Unknown Artist"

    @property
    def cover_url(self) -> str | None:
        return select_cover_url(self.images)


class Track(SpotifyBaseModel):
    """Spotify track object (including safe support for local files)."""

    id: str | None = None
    name: str = ""
    uri: str = ""
    duration_ms: int = 0
    explicit: bool = False
    is_local: bool = False
    track_number: int = 0
    artists: list[Artist] = Field(default_factory=list)
    album: Album | None = None

    @field_validator("artists", mode="before")
    @classmethod
    def _coerce_artists(cls, value: Any) -> Any:
        return _filter_non_null_list(value)

    @field_validator("duration_ms", "track_number", mode="before")
    @classmethod
    def _coerce_ints(cls, value: Any) -> Any:
        return 0 if value is None else value

    @field_validator("uri", "name", mode="before")
    @classmethod
    def _coerce_strings(cls, value: Any) -> Any:
        return "" if value is None else value

    @property
    def artist_names(self) -> str:
        names = [a.name for a in self.artists if a.name]
        return ", ".join(names) if names else "Unknown Artist"

    @property
    def album_name(self) -> str:
        return self.album.name if self.album else ""

    @property
    def duration_formatted(self) -> str:
        return format_duration_ms(self.duration_ms)

    @property
    def cover_url(self) -> str | None:
        if self.album is None:
            return None
        return self.album.cover_url

    @property
    def is_local_track(self) -> bool:
        return self.is_local or self.uri.startswith("spotify:local:") or self.id is None


class PlaylistOwner(SpotifyBaseModel):
    """Owner metadata for a Spotify playlist."""

    id: str | None = None
    display_name: str | None = None


class PlaylistItemsRef(SpotifyBaseModel):
    """Reference object holding playlist item count (supports both items and legacy tracks)."""

    href: str | None = None
    total: int = 0

    @field_validator("total", mode="before")
    @classmethod
    def _coerce_total(cls, value: Any) -> Any:
        return 0 if value is None else value


class Playlist(SpotifyBaseModel):
    """Spotify playlist object."""

    id: str
    name: str = ""
    uri: str = ""
    description: str | None = None
    public: bool | None = None
    collaborative: bool = False
    owner: PlaylistOwner | None = None
    images: list[ImageObject] = Field(default_factory=list)
    items: PlaylistItemsRef | None = None
    tracks: PlaylistItemsRef | None = None

    @field_validator("images", mode="before")
    @classmethod
    def _coerce_images(cls, value: Any) -> Any:
        return _filter_non_null_list(value)

    @property
    def total_items(self) -> int:
        if self.items is not None:
            return self.items.total
        if self.tracks is not None:
            return self.tracks.total
        return 0

    @property
    def owner_name(self) -> str:
        if self.owner and self.owner.display_name:
            return self.owner.display_name
        if self.owner and self.owner.id:
            return self.owner.id
        return ""

    @property
    def cover_url(self) -> str | None:
        return select_cover_url(self.images)


class Device(SpotifyBaseModel):
    """Active or available Spotify Connect device."""

    id: str | None = None
    is_active: bool = False
    is_private_session: bool = False
    is_restricted: bool = False
    name: str = "Unknown Device"
    type: str = "Computer"
    volume_percent: int | None = None
    supports_volume: bool = True


class PlaybackContext(SpotifyBaseModel):
    """Playback context (playlist, album, artist, etc.)."""

    type: str | None = None
    uri: str | None = None


class PlaybackState(SpotifyBaseModel):
    """Current Spotify playback state from GET /v1/me/player."""

    device: Device | None = None
    repeat_state: str = "off"
    shuffle_state: bool = False
    context: PlaybackContext | None = None
    timestamp: int = 0
    progress_ms: int | None = None
    is_playing: bool = False
    item: Track | None = None
    currently_playing_type: str | None = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def _coerce_timestamp(cls, value: Any) -> Any:
        return 0 if value is None else value


class Page(SpotifyBaseModel, Generic[T]):
    """Generic paginated Spotify collection."""

    items: list[T] = Field(default_factory=list)
    total: int = 0
    limit: int = 20
    offset: int = 0
    next: str | None = None
    previous: str | None = None

    @field_validator("items", mode="before")
    @classmethod
    def _coerce_items(cls, value: Any) -> Any:
        return _filter_non_null_list(value)

    @property
    def has_more(self) -> bool:
        return bool(self.next) or (self.offset + len(self.items) < self.total)


class SearchResults(SpotifyBaseModel):
    """Typed search results for tracks, albums, artists, and playlists."""

    tracks: Page[Track] = Field(default_factory=lambda: Page[Track](limit=10))
    albums: Page[Album] = Field(default_factory=lambda: Page[Album](limit=10))
    artists: Page[Artist] = Field(default_factory=lambda: Page[Artist](limit=10))
    playlists: Page[Playlist] = Field(default_factory=lambda: Page[Playlist](limit=10))


class QueueResponse(SpotifyBaseModel):
    """Response from GET /v1/me/player/queue."""

    currently_playing: Track | None = None
    queue: list[Track] = Field(default_factory=list)

    @field_validator("queue", mode="before")
    @classmethod
    def _coerce_queue(cls, value: Any) -> Any:
        return _filter_non_null_list(value)
