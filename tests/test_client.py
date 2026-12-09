"""Phase 2 tests: async SpotifyClient, locked refresh, status codes, and updated endpoints."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
import respx

from spotifx.api.client import SPOTIFY_API_BASE_URL, SpotifyClient
from spotifx.api.endpoints import SpotifyAPI
from spotifx.api.errors import (
    AuthError,
    ForbiddenError,
    NoActiveDeviceError,
    RateLimitError,
    SpotifyAPIError,
    VolumeNotSupportedError,
)
from spotifx.auth.pkce import TOKEN_URL, TokenData
from spotifx.auth.storage import TokenStorage


def _make_client(tmp_path: Path, *, access_token: str = "valid_tok", expires_in: float = 3600.0) -> SpotifyClient:
    storage = TokenStorage(path=tmp_path / "tokens.json")
    token = TokenData(
        access_token=access_token,
        refresh_token="ref_tok",
        expires_at=time.time() + expires_in,
        scope="user-read-playback-state",
    )
    storage.save(token)
    return SpotifyClient(client_id="cid_test", token_storage=storage)


@pytest.mark.asyncio
@respx.mock
async def test_204_no_content_returns_none(tmp_path: Path) -> None:
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player").mock(return_value=httpx.Response(204))

    async with _make_client(tmp_path) as client:
        api = SpotifyAPI(client)
        state = await api.get_playback_state()
        assert state is None


@pytest.mark.asyncio
@respx.mock
async def test_concurrent_401_triggers_single_refresh(tmp_path: Path) -> None:
    refresh_calls = 0

    def token_handler(request: httpx.Request) -> httpx.Response:
        nonlocal refresh_calls
        refresh_calls += 1
        return httpx.Response(
            200,
            json={
                "access_token": "refreshed_tok",
                "refresh_token": "ref_tok_2",
                "expires_in": 3600,
                "scope": "user-read-playback-state",
            },
        )

    def devices_handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") == "Bearer expired_tok":
            return httpx.Response(401, json={"error": {"status": 401, "message": "Token expired"}})
        return httpx.Response(200, json={"devices": [{"id": "d1", "name": "Desk", "is_active": True}]})

    respx.post(TOKEN_URL).mock(side_effect=token_handler)
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player/devices").mock(side_effect=devices_handler)

    async with _make_client(tmp_path, access_token="expired_tok") as client:
        api = SpotifyAPI(client)
        results = await asyncio.gather(
            api.get_devices(),
            api.get_devices(),
            api.get_devices(),
            api.get_devices(),
            api.get_devices(),
        )
        assert refresh_calls == 1
        assert all(len(devs) == 1 and devs[0].id == "d1" for devs in results)
        # Ensure new token was persisted
        saved = TokenStorage(path=tmp_path / "tokens.json").load()
        assert saved is not None
        assert saved.access_token == "refreshed_tok"


@pytest.mark.asyncio
@respx.mock
async def test_401_retry_failure_raises_auth_error(tmp_path: Path) -> None:
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "still_bad", "refresh_token": "ref_tok", "expires_in": 3600},
        )
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player").mock(
        return_value=httpx.Response(401, json={"error": {"status": 401, "message": "Unauthorized"}})
    )

    async with _make_client(tmp_path) as client:
        with pytest.raises(AuthError):
            await client.get("/me/player")


@pytest.mark.asyncio
@respx.mock
async def test_429_retry_after_backoff_and_eventual_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr("spotifx.api.client.asyncio.sleep", fake_sleep)

    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player/devices").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(429, headers={}),  # Missing header defaults to 2.0s
            httpx.Response(200, json={"devices": []}),
        ]
    )

    async with _make_client(tmp_path) as client:
        api = SpotifyAPI(client)
        devices = await api.get_devices()
        assert devices == []
        assert slept == [1.0, 2.0]


@pytest.mark.asyncio
@respx.mock
async def test_429_exhausted_raises_rate_limit_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr("spotifx.api.client.asyncio.sleep", fake_sleep)
    respx.get(f"{SPOTIFY_API_BASE_URL}/me/player/devices").mock(
        return_value=httpx.Response(429, headers={"Retry-After": "3"})
    )

    async with _make_client(tmp_path) as client:
        with pytest.raises(RateLimitError) as exc_info:
            await client.get("/me/player/devices")
        assert exc_info.value.retry_after == 3.0


@pytest.mark.asyncio
@respx.mock
async def test_404_on_player_raises_no_active_device(tmp_path: Path) -> None:
    respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/play").mock(
        return_value=httpx.Response(
            404,
            json={"error": {"status": 404, "message": "No active device", "reason": "NO_ACTIVE_DEVICE"}},
        )
    )

    async with _make_client(tmp_path) as client:
        api = SpotifyAPI(client)
        with pytest.raises(NoActiveDeviceError):
            await api.play()


@pytest.mark.asyncio
@respx.mock
async def test_403_volume_disallow_and_playlist_dev_mode(tmp_path: Path) -> None:
    respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/volume").mock(
        return_value=httpx.Response(
            403,
            json={
                "error": {
                    "status": 403,
                    "message": "Player command failed: Cannot control device volume",
                    "reason": "VOLUME_CONTROL_DISALLOW",
                }
            },
        )
    )
    respx.get(f"{SPOTIFY_API_BASE_URL}/playlists/other_pl/items").mock(
        return_value=httpx.Response(
            403,
            json={"error": {"status": 403, "message": "Forbidden"}},
        )
    )

    async with _make_client(tmp_path) as client:
        api = SpotifyAPI(client)
        with pytest.raises(VolumeNotSupportedError):
            await api.set_volume(50)
        with pytest.raises(ForbiddenError) as exc_info:
            await api.get_playlist_items("other_pl")
        assert "Development Mode" in str(exc_info.value)


@pytest.mark.asyncio
@respx.mock
async def test_updated_library_and_playlist_endpoints(tmp_path: Path) -> None:
    put_lib = respx.put(f"{SPOTIFY_API_BASE_URL}/me/library").mock(return_value=httpx.Response(200))
    del_lib = respx.delete(f"{SPOTIFY_API_BASE_URL}/me/library").mock(return_value=httpx.Response(200))
    chk_lib = respx.get(f"{SPOTIFY_API_BASE_URL}/me/library/contains").mock(
        return_value=httpx.Response(200, json=[True])
    )
    pl_items = respx.get(f"{SPOTIFY_API_BASE_URL}/playlists/pl_123/items").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "item": {
                            "id": "t1",
                            "name": "New Shape Track",
                            "uri": "spotify:track:t1",
                            "duration_ms": 180000,
                            "type": "track",
                        }
                    },
                    {
                        "is_local": True,
                        "track": {
                            "id": None,
                            "name": "Local Track",
                            "uri": "spotify:local:a:b:c:120",
                            "duration_ms": 120000,
                            "is_local": True,
                        },
                    },
                ],
                "total": 2,
                "limit": 20,
                "offset": 0,
            },
        )
    )
    create_pl = respx.post(f"{SPOTIFY_API_BASE_URL}/me/playlists").mock(
        return_value=httpx.Response(
            201,
            json={"id": "new_pl", "name": "Roadtrip", "uri": "spotify:playlist:new_pl"},
        )
    )
    search_route = respx.get(f"{SPOTIFY_API_BASE_URL}/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "tracks": {"items": [], "total": 0, "limit": 10, "offset": 0},
                "albums": {"items": [], "total": 0, "limit": 10, "offset": 0},
                "playlists": {"items": [], "total": 0, "limit": 10, "offset": 0},
            },
        )
    )

    async with _make_client(tmp_path) as client:
        api = SpotifyAPI(client)

        await api.save_to_library(["spotify:track:t1"])
        assert put_lib.calls.last.request.url.params["uris"] == "spotify:track:t1"

        await api.remove_from_library(["spotify:track:t1"])
        assert del_lib.calls.last.request.url.params["uris"] == "spotify:track:t1"

        contained = await api.check_library_contains(["spotify:track:t1", "spotify:local:a:b:c:1"])
        assert contained == [True, False]
        assert chk_lib.calls.last.request.url.params["uris"] == "spotify:track:t1"

        page = await api.get_playlist_items("pl_123")
        assert pl_items.called
        assert len(page.items) == 2
        assert page.items[0].name == "New Shape Track"
        assert page.items[1].is_local_track is True

        created = await api.create_playlist("Roadtrip", description="Highway tunes")
        assert create_pl.called
        assert created.id == "new_pl"

        await api.search("daft punk", offset=10)
        assert search_route.calls.last.request.url.params["limit"] == "10"
        assert search_route.calls.last.request.url.params["offset"] == "10"

        # Local track safety
        with pytest.raises(SpotifyAPIError):
            await api.save_to_library(["spotify:local:a:b:c:1"])
        with pytest.raises(SpotifyAPIError):
            await api.add_to_queue("spotify:local:a:b:c:1")


@pytest.mark.asyncio
@respx.mock
async def test_context_aware_playback_payloads(tmp_path: Path) -> None:
    play_route = respx.put(f"{SPOTIFY_API_BASE_URL}/me/player/play").mock(
        return_value=httpx.Response(204)
    )

    async with _make_client(tmp_path) as client:
        api = SpotifyAPI(client)

        # Playing inside a playlist context sends context_uri + offset.uri
        await api.play(
            context_uri="spotify:playlist:pl1",
            offset_uri="spotify:track:t5",
        )
        body_ctx = json.loads(play_route.calls.last.request.content)
        assert body_ctx == {
            "context_uri": "spotify:playlist:pl1",
            "offset": {"uri": "spotify:track:t5"},
        }

        # Playing standalone track sends uris list
        await api.play(uris=["spotify:track:t9"])
        body_uri = json.loads(play_route.calls.last.request.content)
        assert body_uri == {"uris": ["spotify:track:t9"]}

        # Playing from a track list (e.g. Liked Songs) sends uris + offset.uri
        await api.play(
            uris=["spotify:track:t1", "spotify:track:t2", "spotify:track:t3"],
            offset_uri="spotify:track:t2",
        )
        body_uris_offset = json.loads(play_route.calls.last.request.content)
        assert body_uris_offset == {
            "uris": ["spotify:track:t1", "spotify:track:t2", "spotify:track:t3"],
            "offset": {"uri": "spotify:track:t2"},
        }

        # Local tracks blocked
        with pytest.raises(SpotifyAPIError):
            await api.play(uris=["spotify:local:a:b:c:1"])


@pytest.mark.asyncio
@respx.mock
async def test_get_saved_albums(tmp_path: Path) -> None:
    route = respx.get(f"{SPOTIFY_API_BASE_URL}/me/albums").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "added_at": "2025-02-01T12:00:00Z",
                        "album": {
                            "id": "alb_1",
                            "name": "Discovery",
                            "uri": "spotify:album:alb_1",
                            "artists": [{"id": "ar1", "name": "Daft Punk"}],
                            "images": [{"url": "https://img.example/disc.jpg", "width": 300}],
                            "total_tracks": 14,
                        },
                    },
                    None,
                    {"added_at": "2025-02-02T12:00:00Z", "album": None},
                ],
                "total": 1,
                "limit": 20,
                "offset": 0,
                "next": None,
            },
        )
    )

    async with _make_client(tmp_path) as client:
        api = SpotifyAPI(client)
        page = await api.get_saved_albums(limit=20, offset=0)
        assert route.called
        assert page.total == 1
        assert len(page.items) == 1
        assert page.items[0].id == "alb_1"
        assert page.items[0].name == "Discovery"
        assert page.items[0].artist_names == "Daft Punk"
        assert page.items[0].uri == "spotify:album:alb_1"
