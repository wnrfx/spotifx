"""Async LRCLIB lyrics client, LRC timestamp parser, and in-memory LRU cache."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import httpx

from spotifx import __version__
from spotifx.api.errors import SpotifxError
from spotifx.api.models import Track

LRCLIB_BASE_URL = "https://lrclib.net/api"
LRCLIB_USER_AGENT = f"spotifx/{__version__} (https://github.com/wnrfx/spotifx)"

_LRC_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")


class LyricsError(SpotifxError):
    """Raised when fetching lyrics fails due to a network or upstream error."""


@dataclass(frozen=True, slots=True)
class LyricLine:
    """A single time-synced lyric line."""

    timestamp_ms: int
    text: str


@dataclass(slots=True)
class LyricsResult:
    """Parsed lyrics payload for a track (synced, plain, or instrumental)."""

    track_name: str
    artist_name: str
    synced_lines: list[LyricLine] = field(default_factory=list)
    plain_lyrics: str | None = None
    instrumental: bool = False
    _timestamps: list[int] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._timestamps = [line.timestamp_ms for line in self.synced_lines]

    @property
    def is_synced(self) -> bool:
        return bool(self.synced_lines)

    @property
    def has_lyrics(self) -> bool:
        return bool(self.synced_lines or (self.plain_lyrics and self.plain_lyrics.strip()) or self.instrumental)

    def active_line_index(self, position_ms: int) -> int | None:
        """Return the index of the lyric line active at ``position_ms``, or None if before the first line."""
        if not self._timestamps:
            return None
        idx = bisect_right(self._timestamps, max(0, position_ms)) - 1
        return idx if idx >= 0 else None


def parse_lrc(lrc_text: str) -> list[LyricLine]:
    """Parse LRC-formatted synced lyrics into chronologically sorted LyricLine entries."""
    lines: list[LyricLine] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_LRC_TIMESTAMP_RE.finditer(raw_line))
        if not matches:
            continue
        text = _LRC_TIMESTAMP_RE.sub("", raw_line).strip()
        for match in matches:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            frac = match.group(3)
            if frac is None:
                millis = 0
            elif len(frac) == 1:
                millis = int(frac) * 100
            elif len(frac) == 2:
                millis = int(frac) * 10
            else:
                millis = int(frac[:3])
            timestamp_ms = (minutes * 60 + seconds) * 1000 + millis
            lines.append(LyricLine(timestamp_ms=timestamp_ms, text=text))
    lines.sort(key=lambda item: item.timestamp_ms)
    return lines


def _parse_payload(payload: dict[str, Any], fallback_track: Track) -> LyricsResult | None:
    instrumental = bool(payload.get("instrumental", False))
    raw_synced = payload.get("syncedLyrics")
    raw_plain = payload.get("plainLyrics")

    synced_lines = parse_lrc(raw_synced) if isinstance(raw_synced, str) and raw_synced.strip() else []
    plain_lyrics = raw_plain.strip() if isinstance(raw_plain, str) and raw_plain.strip() else None

    if not synced_lines and not plain_lyrics and not instrumental:
        return None

    return LyricsResult(
        track_name=str(payload.get("trackName") or fallback_track.name or ""),
        artist_name=str(payload.get("artistName") or fallback_track.artist_names or ""),
        synced_lines=synced_lines,
        plain_lyrics=plain_lyrics,
        instrumental=instrumental,
    )


def _select_best_search_match(
    candidates: list[dict[str, Any]],
    track: Track,
) -> LyricsResult | None:
    target_duration = track.duration_ms / 1000.0 if track.duration_ms > 0 else None
    best_result: LyricsResult | None = None
    best_key: tuple[int, float] | None = None

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        parsed = _parse_payload(candidate, track)
        if parsed is None:
            continue
        # Lower rank is better: synced (0) > plain (1) > instrumental (2)
        if parsed.is_synced:
            kind_rank = 0
        elif parsed.plain_lyrics:
            kind_rank = 1
        else:
            kind_rank = 2

        cand_dur = candidate.get("duration")
        if target_duration is not None and isinstance(cand_dur, (int, float)):
            dur_diff = abs(float(cand_dur) - target_duration)
        else:
            dur_diff = 9999.0

        score = (kind_rank, dur_diff)
        if best_key is None or score < best_key:
            best_key = score
            best_result = parsed

    return best_result


def _cache_key(track: Track) -> str:
    if track.uri:
        return track.uri
    return f"{track.artist_names.lower()}::{track.name.lower()}::{track.duration_ms // 1000}"


class LyricsClient:
    """Async LRCLIB lyrics fetcher with an in-memory LRU cache."""

    def __init__(
        self,
        *,
        max_entries: int = 50,
        http_client: httpx.AsyncClient | None = None,
        base_url: str = LRCLIB_BASE_URL,
    ) -> None:
        self._max_entries = max(1, max_entries)
        self._base_url = base_url.rstrip("/")
        self._cache: OrderedDict[str, LyricsResult | None] = OrderedDict()
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers={"User-Agent": LRCLIB_USER_AGENT},
        )

    def get_cached(self, track: Track) -> tuple[bool, LyricsResult | None]:
        """Return ``(hit, result)`` from the LRU cache."""
        key = _cache_key(track)
        if key in self._cache:
            self._cache.move_to_end(key)
            return True, self._cache[key]
        return False, None

    def _store_cache(self, key: str, result: LyricsResult | None) -> None:
        self._cache[key] = result
        self._cache.move_to_end(key)
        while len(self._cache) > self._max_entries:
            self._cache.popitem(last=False)

    async def fetch(self, track: Track) -> LyricsResult | None:
        """Fetch lyrics for ``track`` from LRCLIB (exact match, then search fallback)."""
        key = _cache_key(track)
        hit, cached = self.get_cached(track)
        if hit:
            return cached

        track_name = track.name.strip()
        primary_artist = (
            track.artists[0].name.strip()
            if track.artists and track.artists[0].name.strip()
            else track.artist_names.strip()
        )
        if not track_name or not primary_artist:
            self._store_cache(key, None)
            return None

        params: dict[str, str | int] = {
            "track_name": track_name,
            "artist_name": primary_artist,
        }
        if track.album and track.album.name.strip():
            params["album_name"] = track.album.name.strip()
        if track.duration_ms > 0:
            params["duration"] = round(track.duration_ms / 1000)

        result: LyricsResult | None = None
        try:
            resp = await self._client.get(f"{self._base_url}/get", params=params)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    result = _parse_payload(data, track)
            elif resp.status_code != 404:
                raise LyricsError(f"LRCLIB returned HTTP {resp.status_code}")

            if result is None:
                search_resp = await self._client.get(
                    f"{self._base_url}/search",
                    params={
                        "track_name": track_name,
                        "artist_name": primary_artist,
                    },
                )
                if search_resp.status_code == 200:
                    candidates = search_resp.json()
                    if isinstance(candidates, list):
                        result = _select_best_search_match(candidates, track)
                elif search_resp.status_code != 404:
                    raise LyricsError(f"LRCLIB search returned HTTP {search_resp.status_code}")
        except LyricsError:
            raise
        except httpx.HTTPError as exc:
            raise LyricsError(f"Could not reach lyrics service: {exc}") from exc
        except ValueError as exc:
            raise LyricsError(f"Invalid response from lyrics service: {exc}") from exc

        self._store_cache(key, result)
        return result

    def __len__(self) -> int:
        return len(self._cache)

    async def aclose(self) -> None:
        """Close the underlying HTTP client if owned by this instance."""
        if self._owns_client:
            await self._client.aclose()
