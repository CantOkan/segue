import stat
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from segue.config import Settings
from segue.crypto import Vault
from segue.errors import ConfigError, VaultError


def test_vault_round_trip_and_key_file(settings: Settings) -> None:
    vault = Vault(settings)
    blob = vault.seal({"refresh_token": "sup3r-secret-token"})
    key_file = settings.data_dir / "secret.key"
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(settings.data_dir.stat().st_mode) == 0o700
    assert b"sup3r-secret-token" not in blob
    assert Vault(settings).open(blob) == {"refresh_token": "sup3r-secret-token"}


def test_vault_uses_app_secret_key(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "d", app_secret_key="a long enough passphrase")
    vault = Vault(settings)
    assert vault.open(vault.seal({"a": 1})) == {"a": 1}
    assert not (tmp_path / "d" / "secret.key").exists()


def test_a_fernet_key_is_used_as_it_is(tmp_path: Path) -> None:
    key = Fernet.generate_key()
    settings = Settings(data_dir=tmp_path, app_secret_key=key.decode())
    assert Fernet(key).decrypt(Vault(settings).seal({"a": 1})) == b'{"a": 1}'


def test_a_derived_key_is_stable(tmp_path: Path) -> None:
    one = Settings(data_dir=tmp_path, app_secret_key="a long enough passphrase")
    assert Vault(one).open(Vault(one).seal({"a": 1})) == {"a": 1}


def test_short_app_secret_key_stops_the_app_without_showing_it(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, app_secret_key="tooshort")
    with pytest.raises(ConfigError) as caught:
        Vault(settings)
    assert "tooshort" not in str(caught.value)
    assert "APP_SECRET_KEY" in str(caught.value)


def test_blob_that_cannot_be_opened_raises_clear_error(settings: Settings) -> None:
    other = Settings(data_dir=settings.data_dir.parent / "other", app_secret_key=None)
    blob = Vault(other).seal({"token": "xyz-secret"})
    with pytest.raises(VaultError) as caught:
        Vault(settings).open(blob)
    assert "xyz-secret" not in str(caught.value)
    with pytest.raises(VaultError):
        Vault(settings).open(b"garbage")


def test_existing_key_file_is_reused(settings: Settings) -> None:
    blob = Vault(settings).seal({"a": 1})
    assert Vault(settings).open(blob) == {"a": 1}
