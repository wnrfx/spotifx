"""Phase 4 tests: Textual UI pilot tests, modals, album art LRU cache, device recovery, CLI."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import httpx
import pytest
import respx
from PIL import Image as PILImage

from spotifx.api.client import SPOTIFY_API_BASE_URL, SpotifyClient
from spotifx.api.endpoints import SpotifyAPI
from spotifx.audio.web_backend import WebPlaybackController
from spotifx.auth.pkce import TokenData
from spotifx.auth.storage import TokenStorage
from spotifx.config import SpotifxConfig
from spotifx.main import cli
from spotifx.ui.app import SpotifxApp
from spotifx.ui.art import AlbumArtCache
from spotifx.ui.screens.device_modal import DeviceModal
from spotifx.ui.screens.help_modal import HelpModal
from spotifx.ui.screens.search_modal import SearchModal
from spotifx.ui.widgets.sidebar import Sidebar
from spotifx.ui.widgets.track_table import TrackTableView


def _make_png_bytes(color: tuple[int, int, int] = (29, 185, 84)) -> bytes:
    buf = io.BytesIO()
    PILImage.new("RGB", (16, 16), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _build_app(tmp_path: Path, *, album_art_mode: str = "off") -> SpotifxApp:
    storage = TokenStorage(path=tmp_path / "tokens.json")
    storage.save(
        TokenData(
            access_token="tok_ui",
            refresh_token="ref_ui",
            expires_at=time.time() + 3600,
            scope="user-read-playback-state",
        )
    )
    client = SpotifyClient(client_id="cid_ui", token_storage=storage)
    api = SpotifyAPI(client)
    controller = WebPlaybackController(api)
    config = SpotifxConfig(
        client_id="cid_ui",
        album_art_mode=album_art_mode,  # type: ignore[arg-type]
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
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "pl1",
                        "name": "Deep Focus",
                        "uri": "spotify:playlist:pl1",
                        "items": {"total": 10},
                    }
                ],
                "total": 1,
                "limit": 50,
                "offset": 0,
            },
        )
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/albums").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "added_at": "2025-01-10T00:00:00Z",
                        "album": {
                            "id": "alb1",
                            "name": "Discovery",
                            "uri": "spotify:album:alb1",
                            "artists": [{"name": "Daft Punk"}],
                            "images": [],
                            "total_tracks": 2,
                        },
                    }
                ],
                "total": 1,
                "limit": 50,
                "offset": 0,
            },
        )
    )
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
                            "artists": [{"name": "M83"}],
                            "album": {"name": "Hurry Up", "images": []},
                        }
                    },
                    {
                        "track": {
                            "id": None,
                            "name": "Local Jam",
                            "uri": "spotify:local:Artist:Album:Local+Jam:120",
                            "duration_ms": 120_000,
                            "is_local": True,
                            "artists": [{"name": "Local"}],
                            "album": {"name": "Disk", "images": []},
                        }
                    },
                ],
                "total": 2,
                "limit": 30,
                "offset": 0,
            },
        )
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player").mock(
        return_value=httpx.Response(
            200,
            json={
                "device": {
                    "id": "dev1",
                    "name": "Workstation",
                    "type": "Computer",
                    "is_active": True,
                    "volume_percent": 60,
                    "supports_volume": True,
                },
                "is_playing": True,
                "progress_ms": 30_000,
                "shuffle_state": False,
                "repeat_state": "off",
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
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/library/contains").mock(
        return_value=httpx.Response(200, json=[True])
    )


@pytest.mark.asyncio
@respx.mock
async def test_album_art_lru_cache_in_memory() -> None:
    png_1 = _make_png_bytes((10, 20, 30))
    png_2 = _make_png_bytes((40, 50, 60))
    png_3 = _make_png_bytes((70, 80, 90))

    r1 = respx.get("https://img.example/1.png").mock(return_value=httpx.Response(200, content=png_1))
    respx.get("https://img.example/2.png").mock(return_value=httpx.Response(200, content=png_2))
    respx.get("https://img.example/3.png").mock(return_value=httpx.Response(200, content=png_3))

    cache = AlbumArtCache(max_entries=2)
    try:
        img1 = await cache.fetch("https://img.example/1.png")
        assert img1.size == (16, 16)
        # Second fetch hits cache -> no second HTTP call
        img1_cached = await cache.fetch("https://img.example/1.png")
        assert img1_cached is img1
        assert r1.call_count == 1

        await cache.fetch("https://img.example/2.png")
        # Access 1 again so 2 becomes least recently used
        assert cache.get_cached("https://img.example/1.png") is img1
        await cache.fetch("https://img.example/3.png")

        assert len(cache) == 2
        assert cache.get_cached("https://img.example/1.png") is not None
        assert cache.get_cached("https://img.example/2.png") is None
        assert cache.get_cached("https://img.example/3.png") is not None
    finally:
        await cache.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_app_headless_pilot_navigation_and_controls(tmp_path: Path) -> None:
    _mock_base_routes()
    pause_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/pause").mock(
        return_value=httpx.Response(204)
    )
    shuffle_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/shuffle").mock(
        return_value=httpx.Response(204)
    )
    repeat_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/repeat").mock(
        return_value=httpx.Response(204)
    )
    vol_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/volume").mock(
        return_value=httpx.Response(204)
    )
    del_lib_route = respx.delete(f"{SPOTIFY_API_BASE_URL}/me/library").mock(
        return_value=httpx.Response(200)
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player/devices").mock(
        return_value=httpx.Response(
            200,
            json={"devices": [{"id": "dev1", "name": "Workstation", "is_active": True}]},
        )
    )

    app = _build_app(tmp_path, album_art_mode="off")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause(0.1)

        table_view = app.query_one(TrackTableView)
        assert len(table_view.tracks) == 2
        assert table_view.tracks[1].is_local_track is True
        assert app.store.is_playing is True
        assert app.store.volume_percent == 60

        # Toggle sidebar visibility with 'b'
        sidebar = app.query_one(Sidebar)
        assert not sidebar.has_class("hidden")
        await pilot.press("b")
        assert sidebar.has_class("hidden")
        await pilot.press("b")
        assert not sidebar.has_class("hidden")

        # Space pauses playback optimistically
        await pilot.press("space")
        await pilot.pause(0.05)
        assert app.store.is_playing is False
        assert pause_route.called

        # Shuffle 's' and Repeat 'r'
        await pilot.press("s")
        await pilot.press("r")
        await pilot.pause(0.05)
        assert app.store.shuffle_state is True
        assert app.store.repeat_state == "context"
        assert shuffle_route.called
        assert repeat_route.called

        # Volume '+'
        await pilot.press("+")
        await pilot.pause(0.05)
        assert app.store.volume_percent == 65
        assert vol_route.called

        # Unsave track with 'f' (uses updated DELETE /v1/me/library)
        await pilot.press("f")
        await pilot.pause(0.05)
        assert del_lib_route.called

        # Help modal '?' and Esc
        await pilot.press("?")
        await pilot.pause(0.05)
        assert isinstance(app.screen, HelpModal)
        await pilot.press("escape")
        await pilot.pause(0.05)
        assert not isinstance(app.screen, HelpModal)

        # Device modal 'd' and Esc
        await pilot.press("d")
        await pilot.pause(0.05)
        assert isinstance(app.screen, DeviceModal)
        await pilot.press("escape")
        await pilot.pause(0.05)

        # Search modal '/' and Esc
        await pilot.press("/")
        await pilot.pause(0.05)
        assert isinstance(app.screen, SearchModal)
        await pilot.press("escape")
        await pilot.pause(0.05)


@pytest.mark.asyncio
@respx.mock
async def test_no_active_device_triggers_automatic_device_recovery(tmp_path: Path) -> None:
    _mock_base_routes()

    # First pause returns 404 NO_ACTIVE_DEVICE, retry with device_id succeeds
    pause_calls = 0

    def pause_handler(request: httpx.Request) -> httpx.Response:
        nonlocal pause_calls
        pause_calls += 1
        if pause_calls == 1:
            return httpx.Response(
                404,
                json={"error": {"status": 404, "message": "No active device", "reason": "NO_ACTIVE_DEVICE"}},
            )
        return httpx.Response(204)

    respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/pause").mock(side_effect=pause_handler)
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player/devices").mock(
        return_value=httpx.Response(
            200,
            json={"devices": [{"id": "dev_recover", "name": "Living Room Speaker", "is_active": False}]},
        )
    )
    transfer_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player").mock(
        return_value=httpx.Response(204)
    )

    app = _build_app(tmp_path, album_art_mode="off")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause(0.1)
        await pilot.press("space")
        await pilot.pause(0.1)

        # DeviceModal should automatically appear
        assert isinstance(app.screen, DeviceModal)

        # Press Enter to choose the speaker -> transfers and retries pause
        await pilot.press("enter")
        await pilot.pause(0.15)
        assert not isinstance(app.screen, DeviceModal)
        assert transfer_route.called
        assert pause_calls == 2


@pytest.mark.asyncio
@respx.mock
async def test_search_modal_debounce_and_halfcell_art_and_vol_na(tmp_path: Path) -> None:
    _mock_base_routes()
    # Override /me/player with supports_volume=False and a cover URL
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player").mock(
        return_value=httpx.Response(
            200,
            json={
                "device": {
                    "id": "dev2",
                    "name": "iPhone",
                    "type": "Smartphone",
                    "is_active": True,
                    "volume_percent": None,
                    "supports_volume": False,
                },
                "is_playing": True,
                "progress_ms": 5_000,
                "item": {
                    "id": "t1",
                    "name": "Midnight City",
                    "uri": "spotify:track:t1",
                    "duration_ms": 243_000,
                    "artists": [{"name": "M83"}],
                    "album": {
                        "name": "Hurry Up",
                        "images": [{"url": "https://img.example/cover.png", "width": 300, "height": 300}],
                    },
                },
            },
        )
    )
    respx.get("https://img.example/cover.png").mock(
        return_value=httpx.Response(200, content=_make_png_bytes())
    )
    search_route = respx.get(f"{SPOTIFY_API_BASE_URL}/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "tracks": {
                    "items": [
                        {
                            "id": "t_found",
                            "name": "Wait",
                            "uri": "spotify:track:t_found",
                            "duration_ms": 343_000,
                            "artists": [{"name": "M83"}],
                            "album": {"name": "Hurry Up", "images": []},
                        }
                    ],
                    "total": 1,
                    "limit": 10,
                    "offset": 0,
                }
            },
        )
    )

    from textual.widgets import Static

    app = _build_app(tmp_path, album_art_mode="halfcell")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause(0.15)
        vol_label = app.query_one("#volume-label", Static)
        assert "Vol: N/A" in str(vol_label.render())
        assert app.art_cache.get_cached("https://img.example/cover.png") is not None

        # Open search modal and type query -> 300ms debounce fires /search?limit=10
        await pilot.press("/")
        await pilot.pause(0.05)
        assert isinstance(app.screen, SearchModal)
        await pilot.press("m", "8", "3")
        await pilot.pause(0.45)
        assert search_route.called
        assert search_route.calls.last.request.url.params["limit"] == "10"
        await pilot.press("escape")
        await pilot.pause(0.05)


@pytest.mark.asyncio
@respx.mock
async def test_sidebar_saved_albums_selection_and_playback(tmp_path: Path) -> None:
    _mock_base_routes()
    album_tracks_route = respx.get(f"{SPOTIFY_API_BASE_URL}/albums/alb1/tracks").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "at1",
                        "name": "One More Time",
                        "uri": "spotify:track:at1",
                        "duration_ms": 320_000,
                        "artists": [{"name": "Daft Punk"}],
                    },
                    {
                        "id": "at2",
                        "name": "Aerodynamic",
                        "uri": "spotify:track:at2",
                        "duration_ms": 212_000,
                        "artists": [{"name": "Daft Punk"}],
                    },
                ],
                "total": 2,
                "limit": 30,
                "offset": 0,
            },
        )
    )
    play_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/play").mock(
        return_value=httpx.Response(204)
    )

    app = _build_app(tmp_path, album_art_mode="off")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause(0.1)

        # Focus sidebar and navigate down through Liked -> Recent -> Queue -> Playlist -> Saved Album
        await pilot.press("h")
        await pilot.pause(0.05)
        for _ in range(4):
            await pilot.press("j")
        await pilot.press("enter")
        await pilot.pause(0.1)

        assert album_tracks_route.called
        table_view = app.query_one(TrackTableView)
        assert len(table_view.tracks) == 2
        assert table_view.tracks[0].name == "One More Time"
        assert table_view.tracks[0].album_name == "Discovery"
        assert table_view.context_uri == "spotify:album:alb1"

        # Press Enter on first track -> plays in album context
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert play_route.called
        body = json.loads(play_route.calls.last.request.content)
        assert body == {
            "context_uri": "spotify:album:alb1",
            "offset": {"uri": "spotify:track:at1"},
        }


@pytest.mark.asyncio
@respx.mock
async def test_liked_songs_plays_playable_uri_queue_with_offset(tmp_path: Path) -> None:
    _mock_base_routes()
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/tracks").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "track": {
                            "id": "t1",
                            "name": "Track One",
                            "uri": "spotify:track:t1",
                            "duration_ms": 180_000,
                            "artists": [{"name": "Artist A"}],
                            "album": {"name": "Album A", "images": []},
                        }
                    },
                    {
                        "track": {
                            "id": "t2",
                            "name": "Track Two",
                            "uri": "spotify:track:t2",
                            "duration_ms": 200_000,
                            "artists": [{"name": "Artist B"}],
                            "album": {"name": "Album B", "images": []},
                        }
                    },
                    {
                        "track": {
                            "id": None,
                            "name": "Local Only",
                            "uri": "spotify:local:Artist:Album:Local:120",
                            "duration_ms": 120_000,
                            "is_local": True,
                            "artists": [{"name": "Local"}],
                            "album": {"name": "Disk", "images": []},
                        }
                    },
                    {
                        "track": {
                            "id": "t3",
                            "name": "Track Three",
                            "uri": "spotify:track:t3",
                            "duration_ms": 210_000,
                            "artists": [{"name": "Artist C"}],
                            "album": {"name": "Album C", "images": []},
                        }
                    },
                ],
                "total": 4,
                "limit": 30,
                "offset": 0,
            },
        )
    )
    play_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/play").mock(
        return_value=httpx.Response(204)
    )

    app = _build_app(tmp_path, album_art_mode="off")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause(0.1)
        # Move to second track ("Track Two") and press Enter
        await pilot.press("j")
        await pilot.press("enter")
        await pilot.pause(0.1)

        assert play_route.called
        body = json.loads(play_route.calls.last.request.content)
        assert body == {
            "uris": ["spotify:track:t1", "spotify:track:t2", "spotify:track:t3"],
            "offset": {"uri": "spotify:track:t2"},
        }


@pytest.mark.asyncio
@respx.mock
async def test_search_modal_tab_cycles_types_and_artist_selection(tmp_path: Path) -> None:
    _mock_base_routes()

    def search_handler(request: httpx.Request) -> httpx.Response:
        kind = request.url.params.get("type", "")
        if kind == "album":
            return httpx.Response(
                200,
                json={
                    "albums": {
                        "items": [
                            {
                                "id": "alb_s1",
                                "name": "Homework",
                                "uri": "spotify:album:alb_s1",
                                "artists": [{"name": "Daft Punk"}],
                                "total_tracks": 16,
                            }
                        ],
                        "total": 1,
                        "limit": 10,
                        "offset": 0,
                    }
                },
            )
        if kind == "artist":
            return httpx.Response(
                200,
                json={
                    "artists": {
                        "items": [
                            {
                                "id": "ar_dp",
                                "name": "Daft Punk",
                                "uri": "spotify:artist:ar_dp",
                                "genres": ["french house", "electronic"],
                            }
                        ],
                        "total": 1,
                        "limit": 10,
                        "offset": 0,
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "tracks": {"items": [], "total": 0, "limit": 10, "offset": 0},
                "playlists": {"items": [], "total": 0, "limit": 10, "offset": 0},
            },
        )

    respx.get(f"{SPOTIFY_API_BASE_URL}/search").mock(side_effect=search_handler)
    top_tracks_route = respx.get(f"{SPOTIFY_API_BASE_URL}/artists/ar_dp/top-tracks").mock(
        return_value=httpx.Response(
            200,
            json={
                "tracks": [
                    {
                        "id": "dp1",
                        "name": "Around the World",
                        "uri": "spotify:track:dp1",
                        "duration_ms": 429_000,
                        "artists": [{"name": "Daft Punk"}],
                        "album": {"name": "Homework", "images": []},
                    }
                ]
            },
        )
    )

    from textual.widgets import Button

    app = _build_app(tmp_path, album_art_mode="off")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause(0.1)

        await pilot.press("/")
        await pilot.pause(0.05)
        assert isinstance(app.screen, SearchModal)

        await pilot.press("d", "a", "f", "t")
        # Tab -> Albums
        await pilot.press("tab")
        await pilot.pause(0.1)
        assert app.screen.query_one("#tab-album", Button).has_class("active-tab")

        # Tab -> Artists
        await pilot.press("tab")
        await pilot.pause(0.1)
        assert app.screen.query_one("#tab-artist", Button).has_class("active-tab")

        # Tab -> Playlists, then Shift+Tab -> back to Artists
        await pilot.press("tab")
        await pilot.pause(0.05)
        assert app.screen.query_one("#tab-playlist", Button).has_class("active-tab")
        await pilot.press("shift+tab")
        await pilot.pause(0.1)
        assert app.screen.query_one("#tab-artist", Button).has_class("active-tab")

        # Enter moves focus to results table; '/' refocuses search input to retype
        from textual.widgets import Input

        await pilot.press("enter")
        await pilot.pause(0.05)
        assert not isinstance(app.screen.focused, Input)

        await pilot.press("/")
        await pilot.pause(0.05)
        assert isinstance(app.screen, SearchModal)
        search_input = app.screen.query_one("#search-input", Input)
        assert app.screen.focused is search_input

        # Typing replaces the selected query and we can re-enter results to select Daft Punk
        await pilot.press("d", "a", "f", "t")
        await pilot.pause(0.4)
        assert search_input.value == "daft"

        # Enter moves focus to results table; Enter again selects Daft Punk
        await pilot.press("enter")
        await pilot.pause(0.05)
        await pilot.press("enter")
        await pilot.pause(0.15)

        assert not isinstance(app.screen, SearchModal)
        assert top_tracks_route.called
        table_view = app.query_one(TrackTableView)
        assert len(table_view.tracks) == 1
        assert table_view.tracks[0].name == "Around the World"


def test_cli_config_and_logout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cfg_path = tmp_path / "config.toml"
    tok_path = tmp_path / "tokens.json"
    monkeypatch.setenv("SPOTIFX_CONFIG_PATH", str(cfg_path))
    monkeypatch.setenv("SPOTIFX_TOKEN_PATH", str(tok_path))

    assert cli(["config"]) == 0
    assert cfg_path.is_file()
    out = capsys.readouterr().out
    assert str(cfg_path) in out
    assert str(tok_path) in out

    # Logout when no token exists
    assert cli(["logout"]) == 0
    # Logout after saving a token removes it
    TokenStorage(path=tok_path).save(
        TokenData(access_token="a", refresh_token="r", expires_at=time.time() + 100)
    )
    assert tok_path.exists()
    assert cli(["logout"]) == 0
    assert not tok_path.exists()


@pytest.mark.asyncio
@respx.mock
async def test_playing_track_is_highlighted_in_track_table(tmp_path: Path) -> None:
    _mock_base_routes()
    app = _build_app(tmp_path)
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause(0.1)
        view = app.query_one(TrackTableView)

        def markers() -> list[str]:
            return [str(view.table.get_row_at(i)[0]) for i in range(view.table.row_count)]

        assert markers() == ["▶", "2"]

        # Highlight follows track changes and keeps the cursor where it was
        await pilot.press("j")
        app.store.optimistic_track_change(view.tracks[1])
        assert markers() == ["1", "▶"]
        assert view.table.cursor_row == 1

        # Rows added while a track is already playing are highlighted too
        tracks = list(view.tracks)
        view.set_tracks(title="Album", tracks=tracks[:1])
        assert markers() == ["1"]
        view.append_tracks(tracks[1:])
        assert markers() == ["1", "▶"]

        view.set_playing_uri(None)
        assert markers() == ["1", "2"]
