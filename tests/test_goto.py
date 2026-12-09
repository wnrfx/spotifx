"""Textual UI pilot tests for the Go To (album / artist) modal."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import respx

from spotifx.api.client import SPOTIFY_API_BASE_URL, SpotifyClient
from spotifx.api.endpoints import SpotifyAPI
from spotifx.audio.web_backend import WebPlaybackController
from spotifx.auth.pkce import TokenData
from spotifx.auth.storage import TokenStorage
from spotifx.config import SpotifxConfig
from spotifx.ui.app import SpotifxApp
from spotifx.ui.screens.goto_modal import GoToListView, GoToModal
from spotifx.ui.widgets.track_table import TrackTableView


def _build_test_app(tmp_path: Path) -> SpotifxApp:
    storage = TokenStorage(path=tmp_path / "tokens.json")
    storage.save(
        TokenData(
            access_token="tok_goto",
            refresh_token="ref_goto",
            expires_at=time.time() + 3600,
            scope="user-read-playback-state",
        )
    )
    client = SpotifyClient(client_id="cid_goto", token_storage=storage)
    api = SpotifyAPI(client)
    controller = WebPlaybackController(api)
    config = SpotifxConfig(
        client_id="cid_goto",
        album_art_mode="off",
        poll_interval_seconds=60.0,
    )
    return SpotifxApp(
        config=config,
        api=api,
        controller=controller,
        enable_polling=False,
    )


def _mock_base_routes() -> None:
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/playlists").mock(
        return_value=httpx.Response(200, json={"items": [], "total": 0, "limit": 50, "offset": 0})
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/albums").mock(
        return_value=httpx.Response(200, json={"items": [], "total": 0, "limit": 50, "offset": 0})
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player").mock(return_value=httpx.Response(204))
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "track": {
                            "id": "t1",
                            "name": "Midnight City",
                            "uri": "spotify:track:t1",
                            "duration_ms": 243_000,
                            "artists": [{"id": "art1", "name": "M83", "uri": "spotify:artist:art1"}],
                            "album": {
                                "id": "alb1",
                                "name": "Hurry Up, We're Dreaming",
                                "uri": "spotify:album:alb1",
                                "artists": [{"id": "art1", "name": "M83"}],
                                "images": [],
                            },
                        }
                    }
                ],
                "total": 1,
                "limit": 30,
                "offset": 0,
            },
        )
    )


@respx.mock
async def test_goto_modal_navigate_jk_and_go_to_album(tmp_path: Path) -> None:
    _mock_base_routes()
    album_route = respx.get(f"{SPOTIFY_API_BASE_URL}/albums/alb1/tracks").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "t1",
                        "name": "Intro",
                        "uri": "spotify:track:intro",
                        "duration_ms": 322_000,
                        "artists": [{"id": "art1", "name": "M83"}],
                    },
                    {
                        "id": "t2",
                        "name": "Midnight City",
                        "uri": "spotify:track:t1",
                        "duration_ms": 243_000,
                        "artists": [{"id": "art1", "name": "M83"}],
                    },
                ],
                "total": 2,
                "limit": 30,
                "offset": 0,
            },
        )
    )

    app = _build_test_app(tmp_path)
    async with app.run_test(size=(120, 32)) as pilot:
        await pilot.pause(0.15)

        # Press 'g' to open GoToModal
        await pilot.press("g")
        await pilot.pause(0.05)
        assert isinstance(app.screen, GoToModal)

        lv = app.screen.query_one("#goto-list", GoToListView)
        assert lv.index == 0  # Go to album

        # Test j/k navigation
        await pilot.press("j")
        await pilot.pause(0.05)
        assert lv.index == 1  # Go to artist

        await pilot.press("k")
        await pilot.pause(0.05)
        assert lv.index == 0  # Back to Go to album

        # Press Enter -> loads album view
        await pilot.press("enter")
        await pilot.pause(0.15)

        assert not isinstance(app.screen, GoToModal)
        assert album_route.called
        table_view = app.query_one(TrackTableView)
        assert table_view.context_uri == "spotify:album:alb1"
        assert [t.name for t in table_view.tracks] == ["Intro", "Midnight City"]


@respx.mock
async def test_goto_modal_go_to_artist_and_escape(tmp_path: Path) -> None:
    _mock_base_routes()
    artist_route = respx.get(f"{SPOTIFY_API_BASE_URL}/artists/art1/top-tracks").mock(
        return_value=httpx.Response(
            200,
            json={
                "tracks": [
                    {
                        "id": "t9",
                        "name": "Wait",
                        "uri": "spotify:track:t9",
                        "duration_ms": 343_000,
                        "artists": [{"id": "art1", "name": "M83"}],
                        "album": {"id": "alb1", "name": "Hurry Up, We're Dreaming", "images": []},
                    }
                ]
            },
        )
    )

    app = _build_test_app(tmp_path)
    async with app.run_test(size=(120, 32)) as pilot:
        await pilot.pause(0.15)

        # Open and dismiss with Escape
        await pilot.press("g")
        await pilot.pause(0.05)
        assert isinstance(app.screen, GoToModal)
        await pilot.press("escape")
        await pilot.pause(0.05)
        assert not isinstance(app.screen, GoToModal)

        # Open, navigate down to 'Go to artist' with 'j', press Enter
        await pilot.press("g")
        await pilot.pause(0.05)
        await pilot.press("j")
        await pilot.press("enter")
        await pilot.pause(0.15)

        assert not isinstance(app.screen, GoToModal)
        assert artist_route.called
        table_view = app.query_one(TrackTableView)
        assert [t.name for t in table_view.tracks] == ["Wait"]


@respx.mock
async def test_goto_defaults_to_currently_playing_on_startup_and_switches_sources(
    tmp_path: Path,
) -> None:
    _mock_base_routes()
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/library/contains").mock(
        return_value=httpx.Response(200, json=[False])
    )
    # Different song is currently playing (not in Liked Songs at all)
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player").mock(
        return_value=httpx.Response(
            200,
            json={
                "is_playing": True,
                "progress_ms": 30_000,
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
                    "id": "playing1",
                    "name": "Digital Love",
                    "uri": "spotify:track:playing1",
                    "duration_ms": 298_000,
                    "artists": [{"id": "art_dp", "name": "Daft Punk", "uri": "spotify:artist:art_dp"}],
                    "album": {
                        "id": "alb_disc",
                        "name": "Discovery",
                        "uri": "spotify:album:alb_disc",
                        "artists": [{"id": "art_dp", "name": "Daft Punk"}],
                        "images": [],
                    },
                },
            },
        )
    )
    playing_album_route = respx.get(f"{SPOTIFY_API_BASE_URL}/albums/alb_disc/tracks").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "playing1",
                        "name": "Digital Love",
                        "uri": "spotify:track:playing1",
                        "duration_ms": 298_000,
                        "artists": [{"id": "art_dp", "name": "Daft Punk"}],
                    }
                ],
                "total": 1,
                "limit": 30,
                "offset": 0,
            },
        )
    )

    app = _build_test_app(tmp_path)
    async with app.run_test(size=(120, 32)) as pilot:
        await pilot.pause(0.2)

        # Without navigating Liked Songs, pressing 'g' defaults to the currently playing track
        await pilot.press("g")
        await pilot.pause(0.05)
        assert isinstance(app.screen, GoToModal)
        assert app.screen.active_source == "playing"
        assert app.screen.active_track is not None
        assert app.screen.active_track.name == "Digital Love"

        # Can toggle to Selected track via Tab and back to Now Playing via h
        await pilot.press("tab")
        await pilot.pause(0.05)
        assert app.screen.active_source == "selected"
        assert app.screen.active_track is not None
        assert app.screen.active_track.name == "Midnight City"

        await pilot.press("h")
        await pilot.pause(0.05)
        assert app.screen.active_source == "playing"

        # Enter jumps to the currently playing song's album (Discovery)
        await pilot.press("enter")
        await pilot.pause(0.15)
        assert playing_album_route.called
        assert app.query_one(TrackTableView).context_uri == "spotify:album:alb_disc"

        # After explicitly navigating in the track table, 'g' defaults to Selected,
        # while still letting the user switch to Now Playing if different
        await pilot.press("j")
        await pilot.pause(0.05)
        assert app.query_one(TrackTableView).user_has_selected is True

