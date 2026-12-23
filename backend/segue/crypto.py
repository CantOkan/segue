import base64
import hashlib
import json
import os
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


def _key_from_file(settings: Settings) -> bytes:
    path = settings.data_dir / "secret.key"
    ensure_private_dir(settings.data_dir)
    try:
        # Created with mode 0600 in one step, so it never exists with wider permissions.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        key = path.read_bytes().strip()
    else:
        key = Fernet.generate_key()
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
    try:
        Fernet(key)
    except ValueError:
        raise ConfigError(f"The key file {path} is not a valid key.") from None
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
