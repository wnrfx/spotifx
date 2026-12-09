<div align="center">

# spotifx

**A fast, keyboard-first, asynchronous terminal Spotify client built in Python.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Textual](https://img.shields.io/badge/TUI-Textual-1DB954?style=for-the-badge&logo=spotify&logoColor=white)](https://textual.textualize.io/)
[![OAuth 2.0 PKCE](https://img.shields.io/badge/Auth-OAuth%202.0%20PKCE-24292F?style=for-the-badge)](https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow)
[![License: MIT](https://img.shields.io/badge/License-MIT-F7DF1E?style=for-the-badge)](LICENSE)

<p>
  <a href="#features">Features</a> •
  <a href="#installation">Installation</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#keybindings">Keybindings</a> •
  <a href="#configuration">Configuration</a> •
  <a href="#local-playback-with-go-librespot">Local Daemon</a> •
  <a href="#terminal-album-art">Album Art</a>
</p>

</div>

---

Built with **[Textual](https://textual.textualize.io/)**, **[httpx](https://www.python-httpx.org/)**, **[Pydantic v2](https://docs.pydantic.dev/)**, **[textual-image](https://github.com/lnqs/textual-image)**, and **[websockets](https://websockets.readthedocs.io/)**, `spotifx` delivers 100% non-blocking async I/O, passwordless OAuth 2.0 PKCE authentication (no `client_secret` required), buttery-smooth local progress interpolation, crisp in-memory album art, and optional zero-quota local playback via `go-librespot`.

---

## Features

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>Zero-Blocking Async Engine</h3>
      Persistent <code>httpx.AsyncClient</code>, double-checked <code>asyncio.Lock</code> token refresh, automatic <code>429 Retry-After</code> backoff, and <code>@work(exclusive=True)</code> cancellation for instant navigation and search.
    </td>
    <td width="50%" valign="top">
      <h3>Modern Spotify Web API Ready</h3>
      Fully compliant with post-2025/2026 endpoints: OAuth 2.0 PKCE with <code>127.0.0.1</code> loopback &amp; CSRF <code>state</code>, unified <code>/v1/me/library</code>, updated <code>/v1/playlists/{id}/items</code>, and graceful Dev Mode <code>403</code> handling.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Smooth Progress &amp; Optimistic UI</h3>
      Local monotonic progress ticks smoothly every <code>300ms</code> while polling Spotify only every <code>4s</code> — or with <strong>zero polling</strong> via <code>go-librespot</code> WebSocket push events.
    </td>
    <td width="50%" valign="top">
      <h3>In-Memory Terminal Album Art</h3>
      Decodes cover art in memory via <code>BytesIO</code> + Pillow with a 20-entry LRU cache (zero temp files on disk) and auto-detects Kitty TGP, Sixel, or Unicode half-block rendering.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Automatic Device Recovery</h3>
      If playback fails with <code>404 No Active Device</code>, the Spotify Connect Device Picker modal pops up automatically and retries your command as soon as you pick a device.
    </td>
    <td width="50%" valign="top">
      <h3>Context-Aware &amp; Safe Playback</h3>
      Uses <code>context_uri</code> + <code>offset.uri</code> for playlists and albums, standalone <code>uris</code> for Liked Songs and search, and safely dims <code>[local]</code> tracks to block unsupported remote API calls.
    </td>
  </tr>
</table>

---

## Prerequisites

1. **Python 3.11+**
2. **Spotify Premium Account** — required by Spotify for Web API playback control endpoints (`play`, `pause`, `seek`, `volume`, `transfer`, `queue`).
3. **Spotify Developer App (`Client ID`)**:
   1. Open the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) and click **Create app**.
   2. Under **Redirect URIs**, add this exact loopback IP URI:
      ```text
      http://127.0.0.1:8888/callback
      ```
   3. Enable **Web API** under *Which API/SDKs are you planning to use?* and save.
   4. Copy your **Client ID** (no Client Secret needed — `spotifx` uses OAuth 2.0 PKCE).

> [!IMPORTANT]
> Spotify rejects `http://localhost:...` redirect URIs. You **must** register the explicit loopback IP `http://127.0.0.1:8888/callback`.

---

## Installation

### Using `uv` *(recommended — installs globally)*

Install `spotifx` into an isolated environment so the `spotifx` command is available from any directory:

```bash
uv tool install .
```

For an **editable global install** (great for local development — code changes take effect immediately):

```bash
uv tool install -e .
```

> [!TIP]
> Ensure `uv`'s tool bin directory (`~/.local/bin` on macOS/Linux) is in your `PATH`. Run `uv tool update-shell` if `spotifx` is not found in a new terminal. To uninstall later, run `uv tool uninstall spotifx`.

### Using `pip` *(virtual environment / development)*

```bash
# Editable install
pip install -e .

# Editable install with test & lint dependencies
pip install -e ".[dev]"
```

---

## Quick Start

**1. Generate starter config and check XDG paths**

```bash
spotifx config
```

Creates `~/.config/spotifx/config.toml` if missing and prints your token state path (`~/.local/state/spotifx/tokens.json`).

**2. Set your Spotify Client ID**

Set `client_id = "<your-client-id>"` in `config.toml`, or export it via environment variable:

```bash
export SPOTIFX_CLIENT_ID="your-spotify-client-id"
```

**3. Authenticate with OAuth 2.0 PKCE**

```bash
spotifx auth
```

Starts a single-request listener on `http://127.0.0.1:8888/callback`, prints the authorization URL (handy over SSH/headless sessions), opens your browser, and stores tokens with `0600` POSIX permissions.

**4. Launch the TUI**

```bash
spotifx
```

<details>
<summary><strong>Need to sign out?</strong></summary>

Remove cached OAuth tokens at any time:

```bash
spotifx logout
```

</details>

---

## Keybindings

> [!NOTE]
> All playback shortcuts are automatically disabled while typing in the search input.

| Category | Key | Action |
| :--- | :--- | :--- |
| **Navigation** | <kbd>j</kbd> / <kbd>k</kbd> or <kbd>↑</kbd> / <kbd>↓</kbd> | Navigate rows and sidebar items |
| | <kbd>h</kbd> / <kbd>l</kbd> or <kbd>Tab</kbd> | Switch focus between Sidebar, Track Table, and Lyrics |
| | <kbd>Enter</kbd> | Play selected track (in context) or open playlist/album |
| **Playback** | <kbd>Space</kbd> | Toggle Play / Pause |
| | <kbd>n</kbd> / <kbd>p</kbd> | Next / Previous track |
| | <kbd>[</kbd> / <kbd>]</kbd> | Seek backward / forward by `seek_step_ms` |
| | <kbd>-</kbd> / <kbd>+</kbd> (or <kbd>=</kbd>) | Decrease / Increase volume by `volume_step` |
| | <kbd>s</kbd> / <kbd>r</kbd> | Toggle Shuffle / Cycle Repeat (`off` → `context` → `track`) |
| **Library & Search** | <kbd>/</kbd> | Open debounced Search modal (Tracks / Albums / Playlists) |
| | <kbd>a</kbd> | Add selected track to playback queue |
| | <kbd>f</kbd> | Toggle Save / Unsave selected (or currently playing) track |
| **Interface** | <kbd>d</kbd> | Open Spotify Connect Device Switcher modal |
| | <kbd>b</kbd> | Toggle Sidebar visibility |
| | <kbd>c</kbd> | Toggle Lyrics panel (live-synced / plain via LRCLIB) |
| | <kbd>g</kbd> | Open Go To modal (Go to album / Go to artist) |
| | <kbd>?</kbd> | Open Help / Keybindings overlay |
| | <kbd>q</kbd> | Quit cleanly (closes HTTP clients and WebSockets) |

---

## Configuration

`spotifx` reads `~/.config/spotifx/config.toml` and supports environment variable overrides for every option. See [`config.example.toml`](config.example.toml) for a ready-to-copy template.

| Option | Env Override | Default | Description |
| :--- | :--- | :--- | :--- |
| `client_id` | `SPOTIFX_CLIENT_ID` | `""` | Spotify Developer App Client ID *(required)* |
| `redirect_uri` | `SPOTIFX_REDIRECT_URI` | `"http://127.0.0.1:8888/callback"` | Explicit loopback PKCE redirect URI |
| `backend` | `SPOTIFX_BACKEND` | `"web"` | Playback backend: `"web"` or `"librespot"` |
| `librespot_url` | `SPOTIFX_LIBRESPOT_URL` | `"http://127.0.0.1:3678"` | Local `go-librespot` REST/WS server URL |
| `poll_interval_seconds` | `SPOTIFX_POLL_INTERVAL_SECONDS` | `4.0` | Playback state polling interval in Web mode |
| `album_art_mode` | `SPOTIFX_ALBUM_ART_MODE` | `"auto"` | `"auto"`, `"tgp"`, `"sixel"`, `"halfcell"`, or `"off"` |
| `volume_step` | `SPOTIFX_VOLUME_STEP` | `5` | Volume change step (`%`) for `-` / `+` |
| `seek_step_ms` | `SPOTIFX_SEEK_STEP_MS` | `10000` | Seek step (`ms`) for `[` / `]` |

---

## Local Playback with `go-librespot`

For instant, zero-quota local audio playback with real-time WebSocket push updates (eliminating the 4-second polling loop), pair `spotifx` with [`go-librespot`](https://github.com/devgianlu/go-librespot):

```mermaid
flowchart LR
    TUI["spotifx TUI"] -->|Playback REST| Daemon["go-librespot (127.0.0.1:3678)"]
    Daemon -->|Live WS Events| TUI
    TUI -->|Search, Library & Playlists| API["Spotify Web API"]
```

<details>
<summary><strong>Setup instructions for <code>go-librespot</code></strong></summary>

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

In this mode, playback commands (`play`, `pause`, `seek`, `volume`, `shuffle`, `repeat`, `queue`) go directly to `http://127.0.0.1:3678`, real-time state updates stream over `ws://127.0.0.1:3678/events`, and browsing/search/library actions continue using the Spotify Web API seamlessly.

</details>

---

## Terminal Album Art

`spotifx` uses `textual-image` and probes your terminal's graphics capabilities at startup before entering Textual's full-screen mode:

| Terminal | Protocol | `album_art_mode` |
| :--- | :--- | :--- |
| **Ghostty**, **Kitty**, **WezTerm** | Kitty Terminal Graphics Protocol (TGP) — crisp full-res | `"auto"` or `"tgp"` |
| **Foot**, **XTerm**, **Mintty**, **mlterm** | Sixel graphics | `"auto"` or `"sixel"` |
| **Any other terminal** | Unicode half-block fallback | `"auto"` or `"halfcell"` |
| **Text-only / Minimal** | Disabled (hides thumbnail) | `"off"` |

> [!TIP]
> **`tmux` users:** Enable graphics passthrough in `~/.tmux.conf` and reload `tmux` so Kitty TGP and Sixel sequences reach your outer terminal:
> ```tmux
> set -g allow-passthrough on
> ```

---

## Development

Run the test suite and linter:

```bash
pytest
ruff check src tests
```

---

<div align="center">
  <sub>Licensed under the <a href="LICENSE">MIT License</a>.</sub>
</div>
