"""Unit and Textual UI pilot tests for LRCLIB lyrics client, LRC parser, and LyricsPane."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest
import respx

from spotifx.api.client import SPOTIFY_API_BASE_URL, SpotifyClient
from spotifx.api.endpoints import SpotifyAPI
from spotifx.api.lyrics import (
    LRCLIB_BASE_URL,
    LyricsClient,
    LyricsError,
    LyricsResult,
    parse_lrc,
)
from spotifx.api.models import Album, Artist, Track
from spotifx.audio.web_backend import WebPlaybackController
from spotifx.auth.pkce import TokenData
from spotifx.auth.storage import TokenStorage
from spotifx.config import SpotifxConfig
from spotifx.ui.app import SpotifxApp
from spotifx.ui.widgets.lyrics_pane import LyricsPane


def _sample_track(
    *,
    uri: str = "spotify:track:t1",
    name: str = "Midnight City",
    artist: str = "M83",
    album: str = "Hurry Up, We're Dreaming",
    duration_ms: int = 243_000,
) -> Track:
    return Track(
        id=uri.split(":")[-1],
        uri=uri,
        name=name,
        duration_ms=duration_ms,
        artists=[Artist(name=artist)],
        album=Album(name=album),
    )


def test_parse_lrc_formats_multi_tags_and_sorts() -> None:
    lrc = """
[ti:Midnight City]
[ar:M83]
[00:20.50]Second line
[00:10.5][01:05.125]Repeated chorus
[00:05]First line
"""
    lines = parse_lrc(lrc)
    assert [(line.timestamp_ms, line.text) for line in lines] == [
        (5_000, "First line"),
        (10_500, "Repeated chorus"),
        (20_500, "Second line"),
        (65_125, "Repeated chorus"),
    ]


def test_active_line_index_binary_search() -> None:
    lines = parse_lrc("[00:10.00]Line 0\n[00:20.00]Line 1\n[00:35.00]Line 2\n")
    result = LyricsResult(track_name="Test", artist_name="Artist", synced_lines=lines)
    assert result.is_synced is True
    assert result.active_line_index(0) is None
    assert result.active_line_index(9_999) is None
    assert result.active_line_index(10_000) == 0
    assert result.active_line_index(19_999) == 0
    assert result.active_line_index(20_000) == 1
    assert result.active_line_index(99_999) == 2


@respx.mock
async def test_lyrics_client_get_and_lru_cache() -> None:
    route = respx.get(f"{LRCLIB_BASE_URL}/get").mock(
        return_value=httpx.Response(
            200,
            json={
                "trackName": "Midnight City",
                "artistName": "M83",
                "duration": 243.0,
                "instrumental": False,
                "plainLyrics": "Waiting in a car",
                "syncedLyrics": "[00:10.00]Waiting in a car\n[00:15.00]Waiting for a ride in the dark",
            },
        )
    )
    client = LyricsClient(max_entries=2)
    try:
        track = _sample_track()
        res1 = await client.fetch(track)
        assert res1 is not None
        assert res1.is_synced
        assert len(res1.synced_lines) == 2
        assert route.call_count == 1

        # Second fetch hits LRU cache
        res2 = await client.fetch(track)
        assert res2 is res1
        assert route.call_count == 1
    finally:
        await client.aclose()


@respx.mock
async def test_lyrics_client_falls_back_to_search_and_prefers_synced_closest_duration() -> None:
    respx.get(f"{LRCLIB_BASE_URL}/get").mock(return_value=httpx.Response(404, json={"message": "Not found"}))
    respx.get(f"{LRCLIB_BASE_URL}/search").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "trackName": "Midnight City",
                    "artistName": "M83",
                    "duration": 243.0,
                    "plainLyrics": "Plain only",
                    "syncedLyrics": None,
                },
                {
                    "trackName": "Midnight City (Extended)",
                    "artistName": "M83",
                    "duration": 360.0,
                    "syncedLyrics": "[00:10.00]Extended version",
                },
                {
                    "trackName": "Midnight City",
                    "artistName": "M83",
                    "duration": 244.0,
                    "syncedLyrics": "[00:10.00]Album version",
                },
            ],
        )
    )
    client = LyricsClient()
    try:
        res = await client.fetch(_sample_track(duration_ms=243_000))
        assert res is not None
        assert res.is_synced
        assert res.synced_lines[0].text == "Album version"
    finally:
        await client.aclose()


@respx.mock
async def test_lyrics_client_caches_not_found_and_raises_on_500() -> None:
    get_route = respx.get(f"{LRCLIB_BASE_URL}/get").mock(return_value=httpx.Response(404))
    search_route = respx.get(f"{LRCLIB_BASE_URL}/search").mock(return_value=httpx.Response(200, json=[]))

    client = LyricsClient()
    try:
        track = _sample_track(uri="spotify:track:missing")
        assert await client.fetch(track) is None
        assert await client.fetch(track) is None
        assert get_route.call_count == 1
        assert search_route.call_count == 1

        # Upstream 500 raises LyricsError and does not cache
        respx.get(f"{LRCLIB_BASE_URL}/get").mock(return_value=httpx.Response(500))
        err_track = _sample_track(uri="spotify:track:err")
        with pytest.raises(LyricsError):
            await client.fetch(err_track)
        hit, _ = client.get_cached(err_track)
        assert hit is False
    finally:
        await client.aclose()


def _build_test_app(tmp_path: Path) -> SpotifxApp:
    storage = TokenStorage(path=tmp_path / "tokens.json")
    storage.save(
        TokenData(
            access_token="tok_lyrics",
            refresh_token="ref_lyrics",
            expires_at=time.time() + 3600,
            scope="user-read-playback-state",
        )
    )
    client = SpotifyClient(client_id="cid_lyrics", token_storage=storage)
    api = SpotifyAPI(client)
    controller = WebPlaybackController(api)
    config = SpotifxConfig(
        client_id="cid_lyrics",
        album_art_mode="off",
        poll_interval_seconds=60.0,
    )
    return SpotifxApp(
        config=config,
        api=api,
        controller=controller,
        enable_polling=False,
    )


def _mock_spotify_with_playing_track(*, progress_ms: int = 16_000) -> None:
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/playlists").mock(
        return_value=httpx.Response(200, json={"items": [], "total": 0, "limit": 50, "offset": 0})
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/albums").mock(
        return_value=httpx.Response(200, json={"items": [], "total": 0, "limit": 50, "offset": 0})
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(200, json={"items": [], "total": 0, "limit": 30, "offset": 0})
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/library/contains").mock(
        return_value=httpx.Response(200, json=[False])
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player").mock(
        return_value=httpx.Response(
            200,
            json={
                "is_playing": True,
                "progress_ms": progress_ms,
                "shuffle_state": False,
                "repeat_state": "off",
                "device": {
                    "id": "dev1",
                    "name": "MacBook",
                    "type": "Computer",
                    "is_active": True,
                    "volume_percent": 70,
                    "supports_volume": True,
                },
                "item": {
                    "id": "t1",
                    "name": "Midnight City",
                    "uri": "spotify:track:t1",
                    "duration_ms": 243_000,
                    "artists": [{"name": "M83"}],
                    "album": {"name": "Hurry Up", "images": []},
                },
            },
        )
    )


@respx.mock
async def test_press_c_toggles_lyrics_pane_and_highlights_synced_line(tmp_path: Path) -> None:
    _mock_spotify_with_playing_track(progress_ms=16_000)
    lrclib_route = respx.get(f"{LRCLIB_BASE_URL}/get").mock(
        return_value=httpx.Response(
            200,
            json={
                "trackName": "Midnight City",
                "artistName": "M83",
                "duration": 243.0,
                "instrumental": False,
                "syncedLyrics": (
                    "[00:10.00]Waiting in a car\n"
                    "[00:15.00]Waiting for a ride in the dark\n"
                    "[00:25.00]The night city grows\n"
                ),
            },
        )
    )

    app = _build_test_app(tmp_path)
    async with app.run_test(size=(120, 32)) as pilot:
        await pilot.pause(0.2)

        pane = app.query_one(LyricsPane)
        # Hidden by default and no lyrics request made until user presses 'c'
        assert pane.has_class("hidden")
        assert lrclib_route.call_count == 0

        # Press 'c' to show lyrics
        await pilot.press("c")
        await pilot.pause(0.2)

        assert not pane.has_class("hidden")
        assert lrclib_route.call_count == 1
        assert pane.active_line_index == 1

        # Simulate seeking forward to 26s -> active line advances to index 2
        app.store.optimistic_seek(26_000)
        await pilot.pause(0.1)
        assert pane.active_line_index == 2

        # Press 'l' from track table -> focuses LyricsPane; press 'l' again -> loops to Sidebar
        await pilot.press("l")
        await pilot.pause(0.05)
        assert app.focused is pane.scroll_view

        await pilot.press("l")
        await pilot.pause(0.05)
        assert app.focused is not pane.scroll_view

        # Press 'h' from Sidebar -> loops back to rightmost LyricsPane
        await pilot.press("h")
        await pilot.pause(0.05)
        assert app.focused is pane.scroll_view

        # Press 'h' from LyricsPane -> moves to TrackTableView
        await pilot.press("h")
        await pilot.pause(0.05)
        assert app.focused is not pane.scroll_view

        # Press 'c' again to hide lyrics
        await pilot.press("c")
        await pilot.pause(0.1)
        assert pane.has_class("hidden")
