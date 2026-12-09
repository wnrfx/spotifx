# spotifx

A fast, keyboard-first, asynchronous terminal-based Spotify client written in Python.

Built with **Textual**, **httpx**, **Pydantic v2**, **textual-image**, and **websockets**, `spotifx` uses 100% non-blocking async I/O, OAuth 2.0 PKCE authentication (no `client_secret` required), smooth local progress bar interpolation, in-memory album art rendering, and optional zero-quota local playback via `go-librespot`.

---

## Features

- **Post-2025/2026 Spotify Web API Compliant:**
  - OAuth 2.0 PKCE with explicit `127.0.0.1` loopback redirect URI and strict CSRF `state` validation.
  - Unified URI library endpoints (`/v1/me/library`, `/v1/me/library/contains`).
  - Updated playlist endpoints (`/v1/playlists/{id}/items`, `POST /v1/me/playlists`) with graceful Development Mode `403` handling.
  - Context-aware playback (`context_uri` + `offset.uri` for playlists/albums, standalone `uris` for Liked Songs/search).
  - Safe local-track rendering (`[local]` dimmed, blocked from remote playback/save/queue calls).
- **Zero-Blocking Async Architecture:** Persistent `httpx.AsyncClient`, double-checked `asyncio.Lock` token refresh, automatic `429 Retry-After` backoff, and `@work(exclusive=True)` request cancellation for rapid navigation and search.
- **Smooth Progress & Optimistic UI:** Local monotonic progress interpolation ticks smoothly every 300ms while polling Spotify only every 4 seconds (or zero polling with `go-librespot` WebSocket push events).
- **Automatic Device Recovery:** If playback fails with `404 No Active Device`, the Spotify Connect Device Picker modal pops up automatically and retries your command once you pick a device.
- **In-Terminal Album Art:** Decodes cover art in memory via `BytesIO` + Pillow with a 20-entry LRU cache (never writes temporary files to disk) and auto-detects Kitty TGP, Sixel, or Unicode half-block rendering.

---

## Prerequisites

1. **Python 3.11+**
2. **Spotify Premium Account** — Spotify requires Premium for Web API playback control endpoints (`play`, `pause`, `seek`, `volume`, `transfer`, `queue`).
3. **Spotify Developer App (`Client ID`):**
   1. Open the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) and click **Create app**.
   2. Under **Redirect URIs**, add the **exact** loopback IP URI:
      ```text
      http://127.0.0.1:8888/callback
      ```
      > **Important:** Spotify rejects `http://localhost:...`. You **must** use the explicit loopback IP `127.0.0.1`.
   3. Enable **Web API** under *Which API/SDKs are you planning to use?* and save.
   4. Copy your **Client ID** (you do **not** need a Client Secret—`spotifx` uses OAuth 2.0 PKCE).

---

## Installation

### Using `uv` (recommended — available globally)

Install `spotifx` into an isolated environment so the `spotifx` command works from any directory without activating a virtualenv:

```bash
uv tool install .
```

For an **editable global install** (recommended during development so local code changes take effect immediately without reinstalling):

```bash
uv tool install -e .
```

> **Tip:** Make sure `uv`'s tool bin directory (`~/.local/bin` on macOS/Linux) is in your `PATH`. Run `uv tool update-shell` if `spotifx` is not found in a new terminal.
>
> To remove the global executable later, run `uv tool uninstall spotifx`.

### Using `pip` (editable / development install)

```bash
pip install -e .
```

With test and lint dependencies:

```bash
pip install -e ".[dev]"
```

---

## Quick Start & Configuration

1. **Generate starter configuration and inspect resolved XDG paths:**

   ```bash
   spotifx config
   ```

   This creates `~/.config/spotifx/config.toml` (Linux/macOS XDG config path) if it does not already exist and prints the token state path (`~/.local/state/spotifx/tokens.json`).

2. **Set your Spotify Client ID:**

   Either edit `config.toml` and fill in `client_id = "<your-client-id>"`, or export an environment variable:

   ```bash
   export SPOTIFX_CLIENT_ID="your-spotify-client-id"
   ```

3. **Authenticate via OAuth 2.0 PKCE:**

   ```bash
   spotifx auth
   ```

   `spotifx` starts a single-request listener on `http://127.0.0.1:8888/callback`, prints the authorization URL to your terminal (handy over SSH/headless sessions), and opens your browser. Tokens are saved with `0600` POSIX permissions.

4. **Launch the TUI:**

   ```bash
   spotifx
   ```

5. **Log out (remove cached tokens):**

   ```bash
   spotifx logout
   ```

### Configuration Options (`config.toml`)

See [`config.example.toml`](config.example.toml) for all options:

| Key | Env Override | Default | Description |
| :--- | :--- | :--- | :--- |
| `client_id` | `SPOTIFX_CLIENT_ID` | `""` | Spotify Developer App Client ID (required) |
| `redirect_uri` | `SPOTIFX_REDIRECT_URI` | `"http://127.0.0.1:8888/callback"` | Explicit loopback PKCE redirect URI |
| `backend` | `SPOTIFX_BACKEND` | `"web"` | Playback backend: `"web"` or `"librespot"` |
| `librespot_url` | `SPOTIFX_LIBRESPOT_URL` | `"http://127.0.0.1:3678"` | Local `go-librespot` REST/WS server URL |
| `poll_interval_seconds` | `SPOTIFX_POLL_INTERVAL_SECONDS` | `4.0` | Playback state polling interval in Web mode |
| `album_art_mode` | `SPOTIFX_ALBUM_ART_MODE` | `"auto"` | `"auto"`, `"tgp"`, `"sixel"`, `"halfcell"`, or `"off"` |
| `volume_step` | `SPOTIFX_VOLUME_STEP` | `5` | Volume change step (`%`) for `-` / `+` |
| `seek_step_ms` | `SPOTIFX_SEEK_STEP_MS` | `10000` | Seek step (`ms`) for `[` / `]` |

---

## Keybindings

All playback shortcuts are automatically disabled while typing in the search input.

| Key | Action |
| :--- | :--- |
| `j` / `k` or `↑` / `↓` | Navigate rows and sidebar items |
| `h` / `l` or `Tab` | Switch focus between Sidebar and Track Table |
| `Enter` | Play selected track (in context) or open selected playlist/album |
| `Space` | Toggle Play / Pause |
| `n` / `p` | Next / Previous track |
| `[` / `]` | Seek backward / forward by `seek_step_ms` |
| `-` / `+` (or `=`) | Decrease / Increase volume by `volume_step` |
| `/` | Open debounced Search modal (Tracks / Albums / Playlists) |
| `d` | Open Spotify Connect Device Switcher modal |
| `a` | Add selected track to playback queue |
| `f` | Toggle Save / Unsave selected (or currently playing) track |
| `s` / `r` | Toggle Shuffle / Cycle Repeat (`off` → `context` → `track`) |
| `b` | Toggle Sidebar visibility |
| `?` | Open Help / Keybindings overlay |
| `q` | Quit cleanly (closes HTTP clients and WebSocket connections) |

---

## Optional `go-librespot` Local Daemon Mode

For instant, zero-quota local audio playback with real-time WebSocket push updates (no 4-second polling), you can run [`go-librespot`](https://github.com/devgianlu/go-librespot) in the background as a local Spotify Connect receiver with its HTTP/WebSocket API enabled:

1. Configure `go-librespot` (e.g. `~/.config/go-librespot/config.yml`):

   ```yaml
   device_name: "spotifx"
   server:
     enabled: true
     address: "127.0.0.1"
     port: 3678
   ```

2. Start the daemon:

   ```bash
   go-librespot
   ```

3. Enable the `librespot` backend in `~/.config/spotifx/config.toml`:

   ```toml
   backend = "librespot"
   librespot_url = "http://127.0.0.1:3678"
   ```

In this mode, playback commands (`play`, `pause`, `seek`, `volume`, `shuffle`, `repeat`, `queue`) go straight to `http://127.0.0.1:3678`, real-time state updates arrive over `ws://127.0.0.1:3678/events`, and browsing/search/library actions continue using the Spotify Web API seamlessly.

---

## Terminal Album Art Notes

`spotifx` uses `textual-image` and probes terminal graphics capabilities at startup before entering Textual's full-screen mode:

- **Ghostty / Kitty / WezTerm:** Automatically uses the **Kitty Terminal Graphics Protocol (TGP)** for crisp full-resolution cover art (`album_art_mode = "auto"` or `"tgp"`).
- **Foot / XTerm / Mintty / mlterm:** Automatically uses **Sixel** graphics when supported (`album_art_mode = "sixel"`).
- **Universal Fallback:** Terminals without TGP or Sixel automatically fall back to **Unicode half-block** rendering (`album_art_mode = "halfcell"`).
- **Disable Album Art:** Set `album_art_mode = "off"` in `config.toml` to hide the thumbnail entirely.
- **`tmux` Users:** To allow Kitty TGP or Sixel graphics sequences to pass through `tmux` to your outer terminal, add the following to `~/.tmux.conf` and reload `tmux`:

  ```tmux
  set -g allow-passthrough on
  ```

---

## Development & Verification

Run the test suite and linter:

```bash
pytest
ruff check src tests
```
