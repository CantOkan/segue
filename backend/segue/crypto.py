import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from segue.config import Settings, ensure_private_dir
from segue.errors import ConfigError, VaultError

_MIN_SECRET_LENGTH = 16
_SALT = b"segue-vault-v1"


def _derive(secret: str) -> bytes:
    raw = hashlib.pbkdf2_hmac("sha256", secret.encode(), _SALT, 200_000)
    return base64.urlsafe_b64encode(raw)


def _key_from_setting(secret: str) -> bytes:
    try:
        Fernet(secret.encode())
        return secret.encode()
    except ValueError:
        pass
    if len(secret) < _MIN_SECRET_LENGTH:
        raise ConfigError(
            f"APP_SECRET_KEY is too short: use a Fernet key or at least "
            f"{_MIN_SECRET_LENGTH} characters."
        )
    return _derive(secret)


def _write_key_file(path: Path, key: bytes) -> None:
    """Create `path` holding `key`, so that `path` only ever appears complete.

    The key is written and synced to a private temp file, then hard-linked to its
    final name; `link` fails if the target exists, so a key is never replaced.
    """
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            pass  # someone else made the key first; theirs wins
        except OSError:
            _create_without_link(path, key)  # e.g. a file system without hard links
    finally:
        tmp.unlink(missing_ok=True)


def _create_without_link(path: Path, key: bytes) -> None:
    """Fallback: create the file exclusively (never replacing a key); remove it if writing fails."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _read_key_file(path: Path) -> bytes:
    # Without hard links a starting process may briefly see the file before its key is written.
    for _ in range(20):
        key = path.read_bytes().strip()
        if key:
            return key
        time.sleep(0.1)
    return b""


def _key_from_file(settings: Settings) -> bytes:
    path = settings.data_dir / "secret.key"
    ensure_private_dir(settings.data_dir)
    if not path.exists():
        _write_key_file(path, Fernet.generate_key())
    key = _read_key_file(path)
    try:
        Fernet(key)
    except ValueError:
        raise ConfigError(
            f"its key file {path.absolute()} is empty or damaged. If you have a copy of the file, "
            "put it back. Otherwise delete the file and start Segue again: it makes a new key, and "
            "you sign in to Spotify and Google once more. Nothing else is lost."
        ) from None
    return key


class Vault:
    """Seals and opens small JSON documents (tokens, client secrets)."""

    def __init__(self, settings: Settings) -> None:
        if settings.app_secret_key:
            key = _key_from_setting(settings.app_secret_key)
        else:
            key = _key_from_file(settings)
        self._fernet = Fernet(key)

    def seal(self, data: dict[str, Any]) -> bytes:
        return self._fernet.encrypt(json.dumps(data).encode())

    def open(self, blob: bytes) -> dict[str, Any]:
        try:
            data = json.loads(self._fernet.decrypt(blob))
        except (InvalidToken, ValueError, TypeError):
            raise VaultError(
                "Stored credentials cannot be opened with the current key. "
                "Was APP_SECRET_KEY or data/secret.key changed? Connect the service again."
            ) from None
        if not isinstance(data, dict):
            raise VaultError("Stored credentials are not in the expected form.")
        return data
