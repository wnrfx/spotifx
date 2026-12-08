"""CLI entry point for spotifx (run, auth, logout, config)."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
import webbrowser
from collections.abc import Sequence

from spotifx import __version__
from spotifx.api.client import SpotifyClient
from spotifx.api.endpoints import SpotifyAPI
from spotifx.api.errors import AuthError, SpotifxError
from spotifx.audio.librespot import LibrespotPlaybackController
from spotifx.audio.protocol import PlaybackController
from spotifx.audio.web_backend import WebPlaybackController
from spotifx.auth.callback import wait_for_callback
from spotifx.auth.pkce import (
    build_authorize_url,
    exchange_code_for_tokens,
    generate_code_challenge,
    generate_code_verifier,
    generate_state,
)
from spotifx.auth.storage import TokenStorage
from spotifx.config import (
    SpotifxConfig,
    ensure_config_file,
    get_config_path,
    get_token_path,
    load_config,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spotifx",
        description="A fast, keyboard-first, asynchronous terminal Spotify client.",
    )
    parser.add_argument("--version", action="version", version=f"spotifx {__version__}")

    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("run", help="Launch the spotifx TUI (default).")
    subparsers.add_parser("auth", help="Authenticate with Spotify via OAuth 2.0 PKCE.")
    subparsers.add_parser("logout", help="Remove stored OAuth tokens.")
    subparsers.add_parser("config", help="Print resolved config/state paths and create starter config.")
    return parser


def _cmd_config() -> int:
    config_path, created = ensure_config_file()
    token_path = get_token_path()
    status = "created starter file" if created else "exists"
    print(f"Config file: {config_path} ({status})")
    print(f"Token file:  {token_path} ({'exists' if token_path.exists() else 'not authenticated'})")
    if created:
        print("\nEdit config.toml to set your Spotify Developer Dashboard `client_id`,")
        print("or export SPOTIFX_CLIENT_ID=<your-client-id>, then run `spotifx auth`.")
    return 0


def _cmd_logout() -> int:
    storage = TokenStorage()
    if storage.delete():
        print(f"Removed cached OAuth tokens at {storage.path}.")
    else:
        print(f"No cached tokens found at {storage.path}.")
    return 0


async def _run_auth_flow(config: SpotifxConfig) -> int:
    if not config.client_id:
        config_path = get_config_path()
        print(
            "Error: No Spotify `client_id` configured.\n"
            f"Run `spotifx config` and set `client_id` in {config_path}, "
            "or set the SPOTIFX_CLIENT_ID environment variable.",
            file=sys.stderr,
        )
        return 1

    verifier = generate_code_verifier(64)
    challenge = generate_code_challenge(verifier)
    state = generate_state()
    auth_url = build_authorize_url(
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
        code_challenge=challenge,
        state=state,
    )

    def on_listening(port: int) -> None:
        print(f"Listening for Spotify OAuth callback on http://127.0.0.1:{port} ...")
        print("\nOpen this URL in your browser to authorize spotifx:\n")
        print(f"  {auth_url}\n")
        with contextlib.suppress(Exception):
            webbrowser.open(auth_url)

    try:
        callback = await wait_for_callback(
            redirect_uri=config.redirect_uri,
            expected_state=state,
            timeout_seconds=120.0,
            on_listening=on_listening,
        )
        assert callback.code is not None
        token = await exchange_code_for_tokens(
            client_id=config.client_id,
            code=callback.code,
            redirect_uri=config.redirect_uri,
            code_verifier=verifier,
        )
    except AuthError as exc:
        print(f"Authentication failed: {exc}", file=sys.stderr)
        return 1

    storage = TokenStorage()
    storage.save(token)
    print(f"Authentication successful! Tokens saved securely to {storage.path} (mode 0600).")
    return 0


def _cmd_run(config: SpotifxConfig) -> int:
    if not config.client_id:
        print(
            "Error: Missing Spotify `client_id`.\n"
            "Run `spotifx config` to create config.toml (or set SPOTIFX_CLIENT_ID), "
            "then run `spotifx auth`.",
            file=sys.stderr,
        )
        return 1

    storage = TokenStorage()
    token = storage.load()
    if token is None:
        print(
            "Not authenticated yet. Run `spotifx auth` first to connect your Spotify account.",
            file=sys.stderr,
        )
        return 1

    # Import SpotifxApp (and top-level textual_image.widget probe) strictly BEFORE app.run().
    from spotifx.ui.app import SpotifxApp

    client = SpotifyClient(
        client_id=config.client_id,
        token_storage=storage,
        token=token,
    )
    api = SpotifyAPI(client)
    controller: PlaybackController
    if config.backend == "librespot":
        controller = LibrespotPlaybackController(config.librespot_url)
    else:
        controller = WebPlaybackController(api)

    app = SpotifxApp(config=config, api=api, controller=controller)
    app.run()
    return 0


def cli(argv: Sequence[str] | None = None) -> int:
    """Console script entry point for `spotifx`."""
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "run"

    if command == "config":
        return _cmd_config()
    if command == "logout":
        return _cmd_logout()

    try:
        config = load_config()
    except Exception as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    if command == "auth":
        return asyncio.run(_run_auth_flow(config))

    try:
        return _cmd_run(config)
    except SpotifxError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
