"""Phase 3 tests: PlayerStateStore interpolation, optimistic updates, stale guard, and audio backends."""

from __future__ import annotations

import httpx
import pytest
import respx

from spotifx.api.models import Device, PlaybackState, Track
from spotifx.audio.librespot import LibrespotPlaybackController
from spotifx.audio.protocol import PlaybackController
from spotifx.audio.web_backend import WebPlaybackController
from spotifx.state.store import PlayerStateStore


class FakeClock:
    """Deterministic monotonic clock for testing interpolation."""

    def __init__(self, initial: float = 100.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _sample_state(*, is_playing: bool = True, progress_ms: int = 10_000, duration_ms: int = 60_000) -> PlaybackState:
    return PlaybackState(
        device=Device(id="dev1", name="Laptop", is_active=True, volume_percent=50, supports_volume=True),
        repeat_state="off",
        shuffle_state=False,
        progress_ms=progress_ms,
        is_playing=is_playing,
        item=Track(id="t1", name="Track 1", uri="spotify:track:t1", duration_ms=duration_ms),
    )


def test_monotonic_interpolation_and_clamping() -> None:
    clock = FakeClock(10.0)
    store = PlayerStateStore(clock=clock)
    store.apply_server_state(_sample_state(is_playing=True, progress_ms=10_000, duration_ms=15_000))

    assert store.interpolated_progress_ms() == 10_000
    assert store.has_track_ended() is False

    clock.advance(2.5)
    assert store.interpolated_progress_ms() == 12_500
    assert store.has_track_ended() is False

    # Advancing beyond track duration clamps at duration_ms and flags track ended.
    clock.advance(10.0)
    assert store.interpolated_progress_ms() == 15_000
    assert store.has_track_ended() is True


def test_paused_freeze_behavior() -> None:
    clock = FakeClock(50.0)
    store = PlayerStateStore(clock=clock)
    store.apply_server_state(_sample_state(is_playing=True, progress_ms=20_000, duration_ms=180_000))

    clock.advance(3.0)
    assert store.interpolated_progress_ms() == 23_000

    # Optimistic pause freezes progress at the interpolated value
    store.optimistic_pause()
    assert store.is_playing is False
    assert store.progress_ms == 23_000

    clock.advance(20.0)
    assert store.interpolated_progress_ms() == 23_000

    # Resuming continues from frozen position
    store.optimistic_play()
    clock.advance(1.5)
    assert store.interpolated_progress_ms() == 24_500


def test_optimistic_updates_and_repeat_cycle() -> None:
    clock = FakeClock(1.0)
    store = PlayerStateStore(clock=clock)
    events = 0
    unsub = store.subscribe(lambda: nonlocal_inc())

    def nonlocal_inc() -> None:
        nonlocal events
        events += 1

    store.apply_server_state(_sample_state(is_playing=True, progress_ms=5_000, duration_ms=100_000))
    store.optimistic_seek(45_000)
    assert store.interpolated_progress_ms() == 45_000

    store.optimistic_volume(80)
    assert store.volume_percent == 80
    assert store.active_device is not None
    assert store.active_device.volume_percent == 80

    store.optimistic_shuffle(True)
    assert store.shuffle_state is True

    assert store.next_repeat_mode() == "context"
    store.optimistic_repeat("context")
    assert store.next_repeat_mode() == "track"
    store.optimistic_repeat("track")
    assert store.next_repeat_mode() == "off"
    store.optimistic_repeat("off")
    assert store.repeat_state == "off"
    assert events >= 7
    unsub()


def test_stale_poll_guard_ignores_older_in_flight_sync() -> None:
    clock = FakeClock(100.0)
    store = PlayerStateStore(clock=clock)
    store.apply_server_state(_sample_state(is_playing=True, progress_ms=10_000))

    # Poll starts at t=101.0
    poll_started = clock()
    clock.advance(0.2)
    # User presses Pause at t=101.2
    store.optimistic_pause()
    assert store.is_playing is False

    # Stale poll (started at t=101.0) returns old is_playing=True -> must be ignored
    applied = store.apply_server_state(
        _sample_state(is_playing=True, progress_ms=10_200),
        sync_started_at=poll_started,
    )
    assert applied is False
    assert store.is_playing is False

    # Reconciliation poll started at t=101.7 applies cleanly
    clock.advance(0.5)
    reconcile_started = clock()
    applied_fresh = store.apply_server_state(
        _sample_state(is_playing=False, progress_ms=10_200),
        sync_started_at=reconcile_started,
    )
    assert applied_fresh is True
    assert store.is_playing is False


def test_librespot_push_events_update_store() -> None:
    clock = FakeClock(200.0)
    store = PlayerStateStore(clock=clock)

    store.apply_librespot_event(
        "metadata",
        {
            "uri": "spotify:track:abc",
            "name": "Midnight City",
            "artist_names": ["M83"],
            "album_name": "Hurry Up, We're Dreaming",
            "album_cover_url": "https://img/cover.jpg",
            "duration": 243_000,
            "position": 0,
        },
    )
    assert store.current_track is not None
    assert store.current_track.name == "Midnight City"
    assert store.current_track.artist_names == "M83"
    assert store.duration_ms == 243_000

    store.apply_librespot_event("playing", {"position": 1000})
    assert store.is_playing is True
    clock.advance(2.0)
    assert store.interpolated_progress_ms() == 3000

    store.apply_librespot_event("seek", {"position": 50_000})
    assert store.interpolated_progress_ms() == 50_000

    store.apply_librespot_event("volume", {"value": 32, "max": 64})
    assert store.volume_percent == 50

    store.apply_librespot_event("paused", {"position": 50_500})
    assert store.is_playing is False
    assert store.interpolated_progress_ms() == 50_500

    store.apply_librespot_event("stopped", {})
    assert store.is_playing is False
    assert store.progress_ms == 0


@pytest.mark.asyncio
@respx.mock
async def test_librespot_rest_controller_and_protocol() -> None:
    controller = LibrespotPlaybackController("http://127.0.0.1:3678")
    assert isinstance(controller, PlaybackController)
    assert issubclass(WebPlaybackController, PlaybackController)
    assert controller.ws_url == "ws://127.0.0.1:3678/events"

    respx.get("http://127.0.0.1:3678/status").mock(
        return_value=httpx.Response(
            200,
            json={
                "device_name": "spotifx-local",
                "device_id": "local1",
                "paused": False,
                "stopped": False,
                "volume": 75,
                "volume_steps": 100,
                "shuffle_context": True,
                "repeat_context": False,
                "repeat_track": True,
                "track": {
                    "uri": "spotify:track:xyz",
                    "name": "Local Daemon Track",
                    "artist_names": ["Artist A"],
                    "album_name": "Album A",
                    "duration": 200_000,
                    "position": 12_000,
                },
            },
        )
    )
    respx.post("http://127.0.0.1:3678/player/pause").mock(return_value=httpx.Response(200))
    respx.post("http://127.0.0.1:3678/player/seek").mock(return_value=httpx.Response(200))
    respx.post("http://127.0.0.1:3678/player/volume").mock(return_value=httpx.Response(200))

    try:
        state = await controller.get_state()
        assert state is not None
        assert state.is_playing is True
        assert state.repeat_state == "track"
        assert state.shuffle_state is True
        assert state.device is not None
        assert state.device.name == "spotifx-local"
        assert state.device.volume_percent == 75
        assert state.item is not None
        assert state.item.name == "Local Daemon Track"

        await controller.pause()
        await controller.seek(30_000)
        await controller.set_volume(60)
    finally:
        await controller.aclose()
