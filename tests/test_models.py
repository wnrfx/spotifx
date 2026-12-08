"""Phase 2 tests: Pydantic v2 Spotify models, helpers, null/extra field handling, local tracks."""

from __future__ import annotations

from spotifx.api.models import (
    Album,
    Device,
    PlaybackState,
    Playlist,
    SearchResults,
    Track,
    format_duration_ms,
)


def test_track_helpers_and_cover_selection() -> None:
    track = Track.model_validate(
        {
            "id": "t1",
            "name": "Starlight",
            "uri": "spotify:track:t1",
            "duration_ms": 245_000,
            "popularity": 88,  # Deprecated/extra field should be ignored cleanly
            "artists": [{"id": "a1", "name": "Muse"}, {"id": "a2", "name": "Guest"}],
            "album": {
                "id": "al1",
                "name": "Black Holes and Revelations",
                "images": [
                    {"url": "https://img/640.jpg", "width": 640, "height": 640},
                    {"url": "https://img/300.jpg", "width": 300, "height": 300},
                    {"url": "https://img/64.jpg", "width": 64, "height": 64},
                ],
            },
        }
    )
    assert track.artist_names == "Muse, Guest"
    assert track.album_name == "Black Holes and Revelations"
    assert track.duration_formatted == "04:05"
    assert track.cover_url == "https://img/300.jpg"
    assert track.is_local_track is False


def test_local_track_parsing_with_null_id() -> None:
    local = Track.model_validate(
        {
            "id": None,
            "name": "My Local Demo.mp3",
            "uri": "spotify:local:Artist:Album:My+Local+Demo:185",
            "duration_ms": 185_000,
            "is_local": True,
            "artists": [{"name": "Local Artist"}],
            "album": {"name": "Local Album", "images": None},
        }
    )
    assert local.id is None
    assert local.is_local is True
    assert local.is_local_track is True
    assert local.duration_formatted == "03:05"
    assert local.cover_url is None


def test_playlist_supports_items_and_legacy_tracks_and_null_images() -> None:
    pl_new = Playlist.model_validate(
        {
            "id": "pl1",
            "name": "Focus",
            "uri": "spotify:playlist:pl1",
            "images": None,
            "items": {"href": "https://api.spotify.com/v1/playlists/pl1/items", "total": 42},
            "owner": {"id": "u1", "display_name": "Alice"},
        }
    )
    assert pl_new.images == []
    assert pl_new.total_items == 42
    assert pl_new.owner_name == "Alice"

    pl_legacy = Playlist.model_validate(
        {
            "id": "pl2",
            "name": "Legacy",
            "uri": "spotify:playlist:pl2",
            "tracks": {"total": 17},
        }
    )
    assert pl_legacy.total_items == 17


def test_playback_state_nullable_fields() -> None:
    state = PlaybackState.model_validate(
        {
            "device": {
                "id": "dev1",
                "is_active": True,
                "name": "Workstation",
                "type": "Computer",
                "volume_percent": None,
                "supports_volume": False,
            },
            "repeat_state": "context",
            "shuffle_state": True,
            "progress_ms": None,
            "is_playing": False,
            "item": None,
        }
    )
    assert isinstance(state.device, Device)
    assert state.device.supports_volume is False
    assert state.item is None
    assert state.progress_ms is None


def test_search_results_skips_null_entries() -> None:
    results = SearchResults.model_validate(
        {
            "tracks": {
                "items": [
                    {"id": "t1", "name": "Track 1", "uri": "spotify:track:t1"},
                    None,
                ],
                "total": 25,
                "limit": 10,
                "offset": 0,
            },
            "albums": {
                "items": [None, {"id": "al1", "name": "Album 1", "uri": "spotify:album:al1"}],
                "total": 1,
                "limit": 10,
                "offset": 0,
            },
            "playlists": {
                "items": [None, {"id": "p1", "name": "Playlist 1", "uri": "spotify:playlist:p1"}],
                "total": 1,
                "limit": 10,
                "offset": 0,
            },
        }
    )
    assert len(results.tracks.items) == 1
    assert results.tracks.has_more is True
    assert len(results.albums.items) == 1
    assert isinstance(results.albums.items[0], Album)
    assert len(results.playlists.items) == 1


def test_format_duration_edge_cases() -> None:
    assert format_duration_ms(None) == "00:00"
    assert format_duration_ms(-5000) == "00:00"
    assert format_duration_ms(0) == "00:00"
    assert format_duration_ms(59_999) == "00:59"
    assert format_duration_ms(60_000) == "01:00"
