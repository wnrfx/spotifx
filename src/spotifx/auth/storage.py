"""Secure OAuth token persistence with 0600 POSIX file permissions."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path

from spotifx.api.errors import AuthError
from spotifx.auth.pkce import TokenData
from spotifx.config import get_token_path


class TokenStorage:
    """Persist and load OAuth tokens in XDG state directory with 0600 permissions."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or get_token_path()

    def save(self, token: TokenData) -> None:
        """Atomically persist token JSON and enforce 0600 permissions on POSIX."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            with contextlib.suppress(OSError):
                os.chmod(self.path.parent, 0o700)

        payload = json.dumps(token.to_dict(), indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".tokens.", suffix=".tmp", dir=self.path.parent)
        tmp_path = Path(tmp_name)
        try:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_path, self.path)
            if os.name == "posix":
                os.chmod(self.path, 0o600)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def load(self) -> TokenData | None:
        """Load stored token data, or return None if no token file exists."""
        if not self.path.is_file():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AuthError(f"Failed to read token file {self.path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise AuthError(f"Malformed token file {self.path}: expected JSON object.")
        return TokenData.from_dict(raw)

    def delete(self) -> bool:
        """Remove stored token file if present. Returns True if a file was removed."""
        if not self.path.exists():
            return False
        self.path.unlink()
        return True
