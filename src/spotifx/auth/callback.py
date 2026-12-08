"""Single-request 127.0.0.1 HTTP callback listener for Spotify OAuth PKCE."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from spotifx.api.errors import AuthError
from spotifx.auth.pkce import validate_state

SUCCESS_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>spotifx — Authentication Complete</title>
<style>
body { font-family: system-ui, sans-serif; background: #121212; color: #f0f0f0;
       display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
.card { background: #1e1e1e; border: 1px solid #333; border-radius: 10px; padding: 2rem 2.5rem;
        text-align: center; max-width: 440px; }
h1 { color: #1db954; margin-top: 0; font-size: 1.4rem; }
p { color: #ccc; line-height: 1.5; }
</style></head>
<body><div class="card">
<h1>Authentication complete</h1>
<p>You may close this tab and return to <strong>spotifx</strong>.</p>
</div></body></html>
"""

ERROR_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>spotifx — Authentication Failed</title>
<style>
body { font-family: system-ui, sans-serif; background: #121212; color: #f0f0f0;
       display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; }
.card { background: #1e1e1e; border: 1px solid #522; border-radius: 10px; padding: 2rem 2.5rem;
        text-align: center; max-width: 440px; }
h1 { color: #ff5555; margin-top: 0; font-size: 1.4rem; }
p { color: #ccc; line-height: 1.5; }
</style></head>
<body><div class="card">
<h1>Authentication failed</h1>
<p>Return to your terminal for details.</p>
</div></body></html>
"""


@dataclass(slots=True)
class CallbackResult:
    """Parsed query parameters from the Spotify OAuth redirect callback."""

    code: str | None = None
    state: str | None = None
    error: str | None = None
    error_description: str | None = None


def _build_http_response(status_line: str, body: str, content_type: str = "text/html; charset=utf-8") -> bytes:
    encoded = body.encode("utf-8")
    headers = (
        f"HTTP/1.1 {status_line}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(encoded)}\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).encode("ascii")
    return headers + encoded


async def wait_for_callback(
    *,
    redirect_uri: str,
    expected_state: str,
    timeout_seconds: float = 120.0,
    on_listening: Callable[[int], None] | None = None,
) -> CallbackResult:
    """Start a temporary 127.0.0.1 HTTP server, wait for one OAuth callback, and validate state.

    Always binds strictly to 127.0.0.1 on the port parsed from ``redirect_uri``.
    """
    parsed_uri = urlparse(redirect_uri)
    if parsed_uri.hostname != "127.0.0.1":
        raise AuthError(
            f"Callback listener must bind to 127.0.0.1; got redirect_uri={redirect_uri!r}"
        )
    port = parsed_uri.port if parsed_uri.port is not None else 8888
    expected_path = parsed_uri.path or "/callback"

    loop = asyncio.get_running_loop()
    result_future: asyncio.Future[CallbackResult] = loop.create_future()

    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw = await asyncio.wait_for(reader.read(8192), timeout=10.0)
            if not raw:
                return
            first_line = raw.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
            parts = first_line.split(" ")
            if len(parts) < 2:
                writer.write(_build_http_response("400 Bad Request", ERROR_HTML))
                await writer.drain()
                return

            target = urlparse(parts[1])
            if target.path != expected_path:
                writer.write(_build_http_response("404 Not Found", "Not found", "text/plain"))
                await writer.drain()
                return

            params = parse_qs(target.query)
            callback_result = CallbackResult(
                code=params.get("code", [None])[0],
                state=params.get("state", [None])[0],
                error=params.get("error", [None])[0],
                error_description=params.get("error_description", [None])[0],
            )

            if callback_result.error or not callback_result.code:
                writer.write(_build_http_response("400 Bad Request", ERROR_HTML))
            else:
                writer.write(_build_http_response("200 OK", SUCCESS_HTML))
            await writer.drain()

            if not result_future.done():
                result_future.set_result(callback_result)
        except Exception as exc:
            if not result_future.done():
                result_future.set_exception(exc)
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    try:
        server = await asyncio.start_server(handle_client, host="127.0.0.1", port=port)
    except OSError as exc:
        raise AuthError(f"Failed to bind callback listener on 127.0.0.1:{port}: {exc}") from exc

    try:
        async with server:
            if on_listening is not None and server.sockets:
                bound_port = server.sockets[0].getsockname()[1]
                on_listening(bound_port)
            try:
                async with asyncio.timeout(timeout_seconds):
                    callback = await result_future
            except TimeoutError as exc:
                raise AuthError(
                    f"Timed out after {int(timeout_seconds)}s waiting for Spotify OAuth callback."
                ) from exc
    finally:
        server.close()

    if callback.error:
        detail = callback.error_description or callback.error
        raise AuthError(f"Spotify authorization denied: {detail}")

    validate_state(expected_state, callback.state)

    if not callback.code:
        raise AuthError("Spotify callback did not include an authorization code.")

    return callback
