"""Playback backend protocol and implementations."""

from spotifx.audio.librespot import LibrespotPlaybackController
from spotifx.audio.protocol import PlaybackController
from spotifx.audio.web_backend import WebPlaybackController

__all__ = [
    "LibrespotPlaybackController",
    "PlaybackController",
    "WebPlaybackController",
]
