"""Phase 1 tests: PKCE challenge generation, state validation, callback server, token storage, config."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import stat
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from spotifx.api.errors import AuthError, StateMismatchError
from spotifx.auth.callback import wait_for_callback
from spotifx.auth.pkce import (
    REQUIRED_SCOPES,
    TOKEN_URL,
    TokenData,
    build_authorize_url,
    exchange_code_for_tokens,
    generate_code_challenge,
    generate_code_verifier,
    generate_state,
    refresh_access_token,
    validate_state,
)
from spotifx.auth.storage import TokenStorage
from spotifx.config import SpotifxConfig, ensure_config_file, load_config


def test_code_verifier_length_and_charset() -> None:
    verifier = generate_code_verifier(80)
    assert len(verifier) == 80
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    assert set(verifier) <= allowed

    with pytest.raises(ValueError):
        generate_code_verifier(32)
    with pytest.raises(ValueError):
        generate_code_verifier(120)


def test_code_challenge_s256_unpadded() -> None:
    # RFC 7636 Appendix B test vector
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    challenge = generate_code_challenge(verifier)
    assert challenge == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    assert "=" not in challenge

    # Verify against a fresh generated verifier
    generated = generate_code_verifier(64)
    expected = base64.urlsafe_b64encode(hashlib.sha256(generated.encode("ascii")).digest()).rstrip(
        b"="
    ).decode("ascii")
    assert generate_code_challenge(generated) == expected


def test_build_authorize_url() -> None:
    verifier = generate_code_verifier(64)
    challenge = generate_code_challenge(verifier)
    state = generate_state()
    url = build_authorize_url(
        client_id="test_client_id",
        redirect_uri="http://127.0.0.1:8888/callback",
        code_challenge=challenge,
        state=state,
    )
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert parsed.netloc == "accounts.spotify.com"
    assert params["client_id"] == ["test_client_id"]
    assert params["response_type"] == ["code"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"] == [challenge]
    assert params["state"] == [state]
    assert params["redirect_uri"] == ["http://127.0.0.1:8888/callback"]
    assert set(params["scope"][0].split()) == set(REQUIRED_SCOPES)


def test_validate_state_rejects_mismatch() -> None:
    state = generate_state()
    validate_state(state, state)

    with pytest.raises(StateMismatchError):
        validate_state(state, "tampered-state")

    with pytest.raises(StateMismatchError):
        validate_state(state, None)


@pytest.mark.asyncio
async def test_callback_server_accepts_valid_and_ignores_favicon() -> None:
    expected_state = generate_state()
    ready = asyncio.Event()
    bound_port: list[int] = []

    def on_listening(port: int) -> None:
        bound_port.append(port)
        ready.set()

    task = asyncio.create_task(
        wait_for_callback(
            redirect_uri="http://127.0.0.1:0/callback",
            expected_state=expected_state,
            timeout_seconds=5.0,
            on_listening=on_listening,
        )
    )
    await ready.wait()
    port = bound_port[0]

    async with httpx.AsyncClient() as client:
        # Unrelated path should get 404 and not terminate the listener
        fav_resp = await client.get(f"http://127.0.0.1:{port}/favicon.ico")
        assert fav_resp.status_code == 404

        cb_resp = await client.get(
            f"http://127.0.0.1:{port}/callback",
            params={"code": "auth_code_123", "state": expected_state},
        )
        assert cb_resp.status_code == 200
        assert "Authentication complete" in cb_resp.text

    result = await task
    assert result.code == "auth_code_123"
    assert result.state == expected_state


@pytest.mark.asyncio
async def test_callback_server_rejects_state_mismatch() -> None:
    ready = asyncio.Event()
    bound_port: list[int] = []

    def on_listening(port: int) -> None:
        bound_port.append(port)
        ready.set()

    task = asyncio.create_task(
        wait_for_callback(
            redirect_uri="http://127.0.0.1:0/callback",
            expected_state="expected-secret-state",
            timeout_seconds=5.0,
            on_listening=on_listening,
        )
    )
    await ready.wait()
    port = bound_port[0]

    async with httpx.AsyncClient() as client:
        await client.get(
            f"http://127.0.0.1:{port}/callback",
            params={"code": "auth_code_123", "state": "wrong-state"},
        )

    with pytest.raises(StateMismatchError):
        await task


@pytest.mark.asyncio
async def test_callback_rejects_localhost_redirect_uri() -> None:
    with pytest.raises(AuthError):
        await wait_for_callback(
            redirect_uri="http://localhost:8888/callback",
            expected_state="state",
            timeout_seconds=1.0,
        )


@pytest.mark.asyncio
@respx.mock
async def test_exchange_and_refresh_tokens() -> None:
    respx.post(TOKEN_URL).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "access_token": "acc_1",
                    "refresh_token": "ref_1",
                    "expires_in": 3600,
                    "scope": "user-read-playback-state",
                },
            ),
            # Refresh response omitting refresh_token (Spotify may omit it)
            httpx.Response(
                200,
                json={
                    "access_token": "acc_2",
                    "expires_in": 3600,
                    "scope": "user-read-playback-state",
                },
            ),
        ]
    )

    token = await exchange_code_for_tokens(
        client_id="cid",
        code="code123",
        redirect_uri="http://127.0.0.1:8888/callback",
        code_verifier=generate_code_verifier(),
    )
    assert token.access_token == "acc_1"
    assert token.refresh_token == "ref_1"
    assert not token.is_expired()

    refreshed = await refresh_access_token(client_id="cid", refresh_token=token.refresh_token)
    assert refreshed.access_token == "acc_2"
    assert refreshed.refresh_token == "ref_1"


def test_token_storage_permissions_and_roundtrip(tmp_path: Path) -> None:
    token_path = tmp_path / "state" / "tokens.json"
    storage = TokenStorage(path=token_path)

    assert storage.load() is None
    assert storage.delete() is False

    token = TokenData(
        access_token="secret_access",
        refresh_token="secret_refresh",
        expires_at=time.time() + 3600,
        scope=" ".join(REQUIRED_SCOPES),
    )
    storage.save(token)
    assert token_path.is_file()

    if os.name == "posix":
        mode = stat.S_IMODE(token_path.stat().st_mode)
        assert mode == 0o600

    loaded = storage.load()
    assert loaded is not None
    assert loaded.access_token == "secret_access"
    assert loaded.refresh_token == "secret_refresh"
    assert loaded.scope == token.scope

    assert storage.delete() is True
    assert not token_path.exists()


def test_config_loading_and_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "config.toml"
    path, created = ensure_config_file(cfg_path)
    assert path == cfg_path
    assert created is True

    _, created_again = ensure_config_file(cfg_path)
    assert created_again is False

    monkeypatch.setenv("SPOTIFX_CLIENT_ID", "env_client_123")
    monkeypatch.setenv("SPOTIFX_VOLUME_STEP", "10")
    cfg = load_config(cfg_path)
    assert cfg.client_id == "env_client_123"
    assert cfg.redirect_uri == "http://127.0.0.1:8888/callback"
    assert cfg.volume_step == 10
    assert cfg.backend == "web"

    with pytest.raises(ValueError):
        SpotifxConfig(redirect_uri="http://localhost:8888/callback")
