# Project Specification: `spotifx` — Asynchronous Python Spotify TUI Client

You are an expert Python systems and TUI engineer. Build **`spotifx`**, a fast, keyboard-first, asynchronous terminal-based Spotify client in Python.

Follow every architectural rule, API constraint, and phased verification step below strictly. Do **not** use `spotipy`, `requests`, or any synchronous/blocking network I/O inside the application.

---

## 1. Tech Stack & Packaging

- **Python Version:** 3.11+ (use stdlib `tomllib`, `asyncio`, `secrets`, `hashlib`, `base64`, `io`, `time`).
- **Build & Packaging:** `pyproject.toml` using `hatchling` (compatible with `uv` and `pip`), exposing a console script entry point: `spotifx = "spotifx.main:cli"`.
- **Core Dependencies:**
  - `textual` — async TUI framework (`@work`, TCSS, `ModalScreen`, `DataTable`, `ListView`, `ProgressBar`).
  - `httpx` — async HTTP client with connection pooling.
  - `pydantic` (v2) — defensive JSON payload validation and typed models.
  - `platformdirs` — cross-platform XDG config/state/cache directories.
  - `textual-image[textual]` + `pillow` — in-terminal album art rendering (auto-detecting Kitty TGP, Sixel, and Unicode half-block fallback).
  - `websockets` — real-time push event client for optional `go-librespot` local audio daemon mode.
- **Dev Dependencies:** `pytest`, `pytest-asyncio`, `respx` (for mocking `httpx`), `ruff`.

---

## 2. Project Directory Layout

Create the following exact package structure:

```text
spotifx/
├── pyproject.toml
├── README.md
├── config.example.toml
├── tests/
│   ├── test_pkce.py
│   ├── test_client.py
│   ├── test_models.py
│   └── test_store.py
└── src/
    └── spotifx/
        ├── __init__.py
        ├── main.py                  # CLI entry point (argparse: run, auth, logout, config)
        ├── config.py                # TOML config loader + defaults + platformdirs paths
        ├── auth/
        │   ├── __init__.py
        │   ├── pkce.py              # PKCE verifier/challenge, state token, token exchange & refresh
        │   ├── callback.py          # Single-request 127.0.0.1 HTTP callback listener
        │   └── storage.py           # Token persistence with 0600 file permissions
        ├── api/
        │   ├── __init__.py
        │   ├── errors.py            # Typed exceptions (NoActiveDeviceError, VolumeNotSupportedError, AuthError, RateLimitError)
        │   ├── models.py            # Pydantic v2 models (Track, Album, Playlist, Device, PlaybackState, SearchResults)
        │   ├── client.py            # Async httpx client, double-checked asyncio.Lock refresh, status handling
        │   └── endpoints.py         # High-level typed methods for player, search, playlists, library
        ├── audio/
        │   ├── __init__.py
        │   ├── protocol.py          # PlaybackController typing.Protocol interface
        │   ├── web_backend.py       # Pure Spotify Web API remote implementation
        │   └── librespot.py         # Optional go-librespot local REST + WebSocket push backend
        ├── state/
        │   ├── __init__.py
        │   └── store.py             # Central PlayerState store + monotonic local progress interpolation
        └── ui/
            ├── __init__.py
            ├── app.py               # Main Textual App, global bindings, workers, polling/WS lifecycle
            ├── art.py               # Async album art fetcher + in-memory BytesIO/PIL LRU cache
            ├── styles.tcss          # Textual CSS layout, focus borders, theme variables
            ├── screens/
            │   ├── __init__.py
            │   ├── search_modal.py  # Debounced search modal (tracks, albums, playlists) with pagination
            │   ├── device_modal.py  # Active Spotify Connect device picker modal
            │   └── help_modal.py    # Keybindings cheat-sheet overlay
            └── widgets/
                ├── __init__.py
                ├── sidebar.py       # Toggleable navigation panel (Liked Songs, Recently Played, User Playlists)
                ├── track_table.py   # Scrollable DataTable with Vim keys & auto-pagination on scroll
                └── player_bar.py    # Docked bottom bar with album art, track metadata, seek bar, volume, device
```

---

## 3. Mandatory Spotify API Rules (Post-2025 / 2026 Compliance)

You MUST implement against Spotify's current API rules—do not fall back to deprecated legacy endpoints:

1. **OAuth 2.0 PKCE Only:**
   - Never use Implicit Grant or require a `client_secret`.
   - Default redirect URI MUST be an explicit loopback IP: `http://127.0.0.1:8888/callback` (never `localhost`, which Spotify rejects).
2. **Required OAuth Scopes:**
   - `user-read-playback-state`
   - `user-modify-playback-state`
   - `user-read-currently-playing`
   - `playlist-read-private`
   - `playlist-read-collaborative`
   - `playlist-modify-private`
   - `user-library-read`
   - `user-library-modify`
3. **Updated Library Endpoints:**
   - Use unified URI-based library endpoints for save/unsave/check:
     - `PUT /v1/me/library?uris=spotify:track:<id>`
     - `DELETE /v1/me/library?uris=spotify:track:<id>`
     - `GET /v1/me/library/contains?uris=spotify:track:<id>,...`
   - Use `GET /v1/me/tracks` for reading the user's Liked Songs list.
4. **Updated Playlist Endpoints:**
   - Read/modify playlist contents via `/v1/playlists/{playlist_id}/items` (parse the `items` field, gracefully falling back if a payload contains legacy shapes).
   - Create playlists via `POST /v1/me/playlists`.
   - Handle `403 Forbidden` gracefully when attempting to read items of non-owned/non-collaborative playlists in Development Mode (show an informative toast instead of crashing).
5. **Search & Pagination:**
   - Default `GET /v1/search` page size to `limit=10` (Spotify Dev Mode cap) and support incremental `offset` pagination.
   - Do **not** depend on removed fields (such as `popularity`) or deprecated batch entity endpoints.
6. **Context-Aware Playback:**
   - When playing a track from a playlist or album, send `{"context_uri": "<playlist_or_album_uri>", "offset": {"uri": "<track_uri>"}}` so Spotify continues through the rest of the playlist/album.
   - Only send `{"uris": ["<track_uri>"]}` when playing a standalone track outside a playlist/album context (e.g., search track result or Liked Songs).
7. **Local Tracks Safety:**
   - Playlists may include local files (`is_local: true`) where `id` is `None` and URIs are `spotify:local:...`. Display them dimmed/marked `[local]` and prevent sending them to playable/save endpoints.

---

## 4. Detailed Module Specifications

### A. Configuration & CLI (`config.py`, `main.py`)
- Store user config at `platformdirs.user_config_path("spotifx") / "config.toml"`.
- Store OAuth tokens at `platformdirs.user_state_path("spotifx") / "tokens.json"`.
- Configurable fields in `config.toml` (with sane defaults and env var overrides like `SPOTIFX_CLIENT_ID`):
  - `client_id` (required to authenticate)
  - `redirect_uri` (default: `"http://127.0.0.1:8888/callback"`)
  - `backend` (`"web"` default, or `"librespot"`)
  - `librespot_url` (default: `"http://127.0.0.1:3678"`)
  - `poll_interval_seconds` (default: `4.0`)
  - `album_art_mode` (`"auto"`, `"tgp"`, `"sixel"`, `"halfcell"`, or `"off"`)
  - `volume_step` (default: `5`)
  - `seek_step_ms` (default: `10000`)
- CLI subcommands via `argparse`:
  - `spotifx` — launch the TUI (if no token exists, prompt or guide user to run `spotifx auth`).
  - `spotifx auth` — run interactive PKCE OAuth flow, print authorization URL to terminal as fallback for SSH/headless users, open browser via `webbrowser.open()`, and save tokens.
  - `spotifx logout` — securely remove cached `tokens.json`.
  - `spotifx config` — print resolved config/state file paths and create a starter `config.toml` if missing.

### B. Authentication (`auth/`)
- `pkce.py`:
  - Generate `code_verifier` (64–96 chars, URL-safe via `secrets.token_urlsafe`) and `code_challenge` = unpadded base64url(`sha256(verifier)`).
  - Generate random `state` token and strictly validate it on callback to prevent CSRF.
  - Implement `exchange_code_for_tokens()` and `refresh_access_token()` against `https://accounts.spotify.com/api/token` using `httpx.AsyncClient`.
- `callback.py`:
  - Run an async TCP/HTTP listener (`asyncio.start_server` or lightweight `http.server` in a thread) bound strictly to `127.0.0.1` on the port parsed from `redirect_uri`.
  - Parse query params (`code`, `state`, `error`), return a clean minimal HTML page ("Authentication complete — you may close this tab and return to spotifx"), and shut down immediately after one request (or timeout after 120s).
- `storage.py`:
  - Save JSON `{access_token, refresh_token, expires_at, scope}`.
  - Ensure parent directories exist and enforce `os.chmod(path, 0o600)` on POSIX systems.

### C. Async Spotify API Client (`api/`)
- Hold a single persistent `httpx.AsyncClient(base_url="https://api.spotify.com/v1", timeout=15.0)` closed cleanly on app shutdown.
- **Double-Checked Token Refresh Lock:**
  - Protect token refresh with an `asyncio.Lock`.
  - When a token is expired (within a 60-second safety buffer) or a `401` is received, acquire the lock, re-check whether another coroutine already refreshed the token, refresh only if still expired, persist the updated token, and retry the original request once.
- **Explicit Status Code Handling:**
  - `204 No Content` (or empty body): return `None`—never call `response.json()` blindly.
  - `401 Unauthorized`: trigger locked refresh + single retry; raise `AuthError` if retry fails.
  - `403 Forbidden`: detect `VOLUME_CONTROL_DISALLOW` and raise `VolumeNotSupportedError`; detect Premium/Dev-Mode restriction and raise descriptive error.
  - `404 Not Found` on `/me/player/*`: raise `NoActiveDeviceError`.
  - `429 Too Many Requests`: read `Retry-After` header (default 2s if missing), `await asyncio.sleep(retry_after)`, and retry up to 3 times.
- **Pydantic Models (`models.py`):**
  - Use `ConfigDict(extra="ignore")` and safe defaults for optional/nullable fields (`images`, `album`, `artists`, `device`, `item`, `progress_ms`).
  - Include helper properties like `Track.artist_names`, `Track.duration_formatted` (`MM:SS`), `Track.cover_url` (selecting the ~300px image when available).

### D. Playback Backend Abstraction (`audio/`)
- Define a `PlaybackController` protocol covering: `get_state()`, `play()`, `pause()`, `next_track()`, `previous_track()`, `seek(position_ms)`, `set_volume(percent)`, `set_shuffle(state)`, `set_repeat(mode)`, `add_to_queue(uri)`.
- **`web_backend.py` (Default):** Routes all commands through `api/endpoints.py`.
- **`librespot.py` (Optional):**
  - Sends playback commands to `go-librespot`'s local REST API (`librespot_url`) for instant zero-quota control.
  - Opens a reconnecting `websockets` listener to `go-librespot`'s WebSocket endpoint to push real-time events (`playing`, `paused`, `stopped`, `metadata`, `volume`, `seek`) directly into the central state store.
  - Falls back cleanly to Web API search/playlists/library endpoints for browsing.

### E. State Store & Smooth Progress Sync (`state/store.py`)
- Single source of truth holding: `current_track`, `is_playing`, `progress_ms`, `duration_ms`, `last_synced_monotonic`, `shuffle_state`, `repeat_state`, `volume_percent`, `active_device`, `is_current_track_saved`.
- **Local Progress Interpolation:**
  - Record `last_synced_monotonic = time.monotonic()` on every server sync.
  - Compute `interpolated_progress_ms()` locally as `min(duration_ms, progress_ms + int((time.monotonic() - last_synced_monotonic) * 1000))` when `is_playing` is `True`.
  - Tick the UI progress bar every `250ms–500ms` locally while polling Spotify only every `poll_interval_seconds` (4s) in Web API mode.
- **Optimistic Updates & Stale-State Guard:**
  - Update local state immediately on play/pause, volume, shuffle, repeat, and seek actions.
  - Schedule a reconciliation sync **500ms after** playback-mutating commands complete (avoiding Spotify's ~300–500ms backend cache lag).
  - Trigger an immediate sync when interpolated progress reaches `duration_ms`.

### F. Textual UI & Album Art (`ui/`)
- **CRITICAL `textual-image` Import Rule:**
  - Import `textual_image.widget` (`Image`, `TGPImage`, `SixelImage`, `HalfcellImage`) at **module top level before `App.run()` is ever called** so its terminal graphics capability probe succeeds cleanly.
- **In-Memory Album Art (`ui/art.py`):**
  - Download cover URLs asynchronously via `httpx` inside a Textual `@work(exclusive=True)` task.
  - Decode bytes in memory using `PIL.Image.open(io.BytesIO(resp.content))`—never write temporary image files to disk.
  - Maintain an in-memory LRU cache (`OrderedDict`, max 20 entries keyed by URL) so tracks on the same album update instantly.
  - Respect `album_art_mode` from config (`auto`, `tgp`, `sixel`, `halfcell`, `off`).
- **Layout (`styles.tcss`):**
  - Clean dark editorial terminal theme with distinct focus borders (`$accent` when focused, muted border when unfocused).
  - **Left Sidebar (`width: 28`, toggleable with `b`):** *Liked Songs*, *Recently Played*, *Queue*, and the user's playlists.
  - **Main Content Pane (`1fr`):** `DataTable(cursor_type="row")` with columns `#`, `Title`, `Artist`, `Album`, `Time`, plus a header showing the active view name and item count. Automatically fetch the next page when the cursor moves within 3 rows of the bottom.
  - **Docked Bottom Player Bar (`dock: bottom`, `height: 6`):**
    - Left: Album art thumbnail (`width: 12; height: 5`, hidden if `album_art_mode == "off"`) + Track title, Artist name, and saved heart indicator (`♥` / `♡`).
    - Center: Play/Pause icon, elapsed time, `ProgressBar`, total time, `[SHUF]` and `[REP]` status indicators.
    - Right: Active device name and volume percentage (or `Vol: N/A` if `supports_volume` is `False`).
- **Modals (`ui/screens/`):**
  - **Search Modal (`/`):** Text `Input` with **300ms debounce**, selectable result type (Tracks / Albums / Playlists), paginated `DataTable`, `Enter` to play/open, `Esc` to close.
  - **Device Switcher Modal (`d`):** Lists devices from `GET /me/player/devices` with active marker; selecting one calls `PUT /me/player` to transfer playback.
  - **Automatic Device Recovery:** If any play command raises `NoActiveDeviceError`, automatically push `DeviceModal`, and once the user picks a device, immediately retry the original playback action.
  - **Help Modal (`?`):** Scrollable table of all keybindings.
- **Textual Concurrency Rules:**
  - Every network/IO call MUST run in `@work` (use `@work(exclusive=True)` for view switching, search, and album art fetching so rapid user input cancels stale requests).
  - Surface recoverable errors (`RateLimitError`, `VolumeNotSupportedError`, `403`, network drops) using `self.notify(..., severity="warning" | "error")`—never allow uncaught tracebacks to crash the TUI.

### G. Keybindings
Implement these bindings consistently across the app (disabled while typing inside an `Input` widget):

| Key | Action |
| :--- | :--- |
| `j` / `k` or `↑` / `↓` | Navigate rows/items |
| `h` / `l` or `Tab` | Switch focus between Sidebar and Track Table |
| `Enter` | Play selected track (in context) or open selected playlist/album |
| `Space` | Toggle Play / Pause |
| `n` / `p` | Next / Previous track |
| `[` / `]` | Seek backward / forward by `seek_step_ms` |
| `-` / `+` | Decrease / Increase volume by `volume_step` |
| `/` | Open Search modal |
| `d` | Open Device Switcher modal |
| `a` | Add selected track to playback queue |
| `f` | Toggle Save / Unsave selected (or currently playing) track via `/v1/me/library` |
| `s` / `r` | Toggle Shuffle / Cycle Repeat (`off` -> `context` -> `track`) |
| `b` | Toggle Sidebar visibility |
| `?` | Open Help / Keybindings modal |
| `q` | Quit cleanly (closing HTTP client and WebSocket connections) |

---

## 5. Phased Execution & Verification Plan

Build and verify sequentially—do not skip tests:

1. **Phase 1 (Scaffolding & Auth):** Create `pyproject.toml`, `config.example.toml`, `config.py`, `auth/*`, and `tests/test_pkce.py`. Verify PKCE challenge generation, state mismatch rejection, and token storage permissions.
2. **Phase 2 (API Client & Models):** Implement `api/*` and `tests/test_models.py` + `tests/test_client.py` (using `respx` to verify `204` handling, concurrent `401` single-refresh locking, `429 Retry-After` backoff, `404 NoActiveDeviceError`, local track parsing, and updated `/me/library` & `/playlists/{id}/items` endpoints).
3. **Phase 3 (Audio Backends & State Store):** Implement `audio/*`, `state/store.py`, and `tests/test_store.py` (verifying monotonic interpolation, paused freeze behavior, and optimistic state updates).
4. **Phase 4 (Textual UI & Album Art):** Implement `ui/*` (`app.py`, `art.py`, `styles.tcss`, widgets, and modals). Verify the app launches cleanly in headless/pilot test mode (`async with app.run_test()`) with mocked API responses.
5. **Phase 5 (Docs & Final Checks):** Write a thorough `README.md` covering:
   - Spotify Developer Dashboard setup (including the mandatory `http://127.0.0.1:8888/callback` redirect URI and Premium requirement).
   - Installation (`uv tool install .` / `pip install -e .`) and `spotifx auth` usage.
   - Optional `go-librespot` background daemon setup.
   - Terminal image notes (Ghostty/Kitty TGP, Sixel, half-block fallback, and adding `set -g allow-passthrough on` in `~/.tmux.conf` for `tmux` users).
   - Run `pytest` and `ruff check` and ensure all tests and lint checks pass before finishing.
