"""Configuration loader, defaults, and XDG directory resolution for spotifx."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from platformdirs import user_config_path, user_state_path
from pydantic import BaseModel, ConfigDict, Field, field_validator

APP_NAME = "spotifx"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
DEFAULT_LIBRESPOT_URL = "http://127.0.0.1:3678"

STARTER_CONFIG_TOML = """\
# spotifx configuration
# See https://developer.spotify.com/dashboard to create an app and obtain a Client ID.

# Required to authenticate (can also be set via SPOTIFX_CLIENT_ID)
client_id = ""

# OAuth PKCE redirect URI (must be an explicit loopback IP, never "localhost")
redirect_uri = "http://127.0.0.1:8888/callback"

# Playback backend: "web" (Spotify Web API) or "librespot" (local go-librespot daemon)
backend = "web"

# Local go-librespot server URL (only used when backend = "librespot")
librespot_url = "http://127.0.0.1:3678"

# Polling interval in seconds for Web API playback state sync
poll_interval_seconds = 4.0

# Album art rendering mode: "auto", "tgp", "sixel", "halfcell", or "off"
album_art_mode = "auto"

# Volume adjustment step (%) for +/- keys
volume_step = 5

# Seek adjustment step (ms) for [/] keys
seek_step_ms = 10000
"""


def get_config_path() -> Path:
    """Return the XDG config file path for spotifx."""
    override = os.environ.get("SPOTIFX_CONFIG_PATH")
    if override:
        return Path(override).expanduser()
    return user_config_path(APP_NAME) / "config.toml"


def get_token_path() -> Path:
    """Return the XDG state file path for stored OAuth tokens."""
    override = os.environ.get("SPOTIFX_TOKEN_PATH")
    if override:
        return Path(override).expanduser()
    return user_state_path(APP_NAME) / "tokens.json"


class SpotifxConfig(BaseModel):
    """Typed runtime configuration for spotifx."""

    model_config = ConfigDict(extra="ignore")

    client_id: str = ""
    redirect_uri: str = DEFAULT_REDIRECT_URI
    backend: Literal["web", "librespot"] = "web"
    librespot_url: str = DEFAULT_LIBRESPOT_URL
    poll_interval_seconds: float = Field(default=4.0, ge=1.0, le=60.0)
    album_art_mode: Literal["auto", "tgp", "sixel", "halfcell", "off"] = "auto"
    volume_step: int = Field(default=5, ge=1, le=50)
    seek_step_ms: int = Field(default=10000, ge=1000, le=120000)

    @field_validator("redirect_uri")
    @classmethod
    def validate_redirect_uri(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.hostname == "localhost":
            raise ValueError(
                "redirect_uri must use an explicit loopback IP (e.g. http://127.0.0.1:8888/callback), "
                "never 'localhost'."
            )
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"Invalid redirect_uri: {value!r}")
        return value


def ensure_config_file(config_path: Path | None = None) -> tuple[Path, bool]:
    """Create starter config.toml if missing. Returns (path, created)."""
    path = config_path or get_config_path()
    if path.exists():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STARTER_CONFIG_TOML, encoding="utf-8")
    return path, True


def load_config(config_path: Path | None = None) -> SpotifxConfig:
    """Load configuration from TOML file and apply SPOTIFX_* environment overrides."""
    path = config_path or get_config_path()
    raw: dict[str, object] = {}
    if path.is_file():
        with path.open("rb") as fh:
            raw = tomllib.load(fh)

    env_map: dict[str, tuple[str, type]] = {
        "SPOTIFX_CLIENT_ID": ("client_id", str),
        "SPOTIFX_REDIRECT_URI": ("redirect_uri", str),
        "SPOTIFX_BACKEND": ("backend", str),
        "SPOTIFX_LIBRESPOT_URL": ("librespot_url", str),
        "SPOTIFX_POLL_INTERVAL_SECONDS": ("poll_interval_seconds", float),
        "SPOTIFX_ALBUM_ART_MODE": ("album_art_mode", str),
        "SPOTIFX_VOLUME_STEP": ("volume_step", int),
        "SPOTIFX_SEEK_STEP_MS": ("seek_step_ms", int),
    }

    for env_var, (field_name, caster) in env_map.items():
        env_val = os.environ.get(env_var)
        if env_val is not None and env_val != "":
            raw[field_name] = caster(env_val)

    return SpotifxConfig.model_validate(raw)
