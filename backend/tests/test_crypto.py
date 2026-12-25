import stat
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from segue import crypto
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


@pytest.mark.parametrize("content", ["", "\n", "no key"])
def test_a_key_file_that_is_empty_or_damaged_says_what_to_do(
    settings: Settings, content: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(crypto.time, "sleep", lambda _: None)
    key_file = settings.data_dir / "secret.key"
    old = Vault(settings).seal({"a": 1})
    key_file.write_text(content)
    with pytest.raises(ConfigError) as caught:
        Vault(settings)
    assert str(caught.value) == (
        f"its key file {key_file.absolute()} is empty or damaged. If you have a copy of the file, "
        "put it back. Otherwise delete the file and start Segue again: it makes a new key, and "
        "you sign in to Spotify and Google once more. Nothing else is lost."
    )
    key_file.unlink()  # what the message says
    with pytest.raises(VaultError):
        Vault(settings).open(old)


def test_concurrent_starts_agree_on_one_complete_key(settings: Settings) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=8) as pool:
        vaults = list(pool.map(lambda _: Vault(settings), range(8)))
    blob = vaults[0].seal({"a": 1})
    assert all(v.open(blob) == {"a": 1} for v in vaults)
    assert [p.name for p in settings.data_dir.iterdir()] == ["secret.key"]


def test_key_file_is_never_seen_empty(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    seen: list[int] = []
    real_link = os.link

    def spy(src: str | Path, dst: str | Path, **kw: object) -> None:
        real_link(src, dst, **kw)  # type: ignore[arg-type]
        seen.append(Path(dst).stat().st_size)

    monkeypatch.setattr(os, "link", spy)
    Vault(settings)
    assert seen and seen[0] > 0


def test_no_temp_file_is_left_when_the_key_already_exists(settings: Settings) -> None:
    Vault(settings)
    Vault(settings)
    assert [p.name for p in settings.data_dir.iterdir()] == ["secret.key"]


def test_stale_temp_file_does_not_stop_a_start(settings: Settings) -> None:
    settings.data_dir.mkdir(mode=0o700)
    (settings.data_dir / ".secret.key.stale.tmp").write_bytes(b"")
    Vault(settings)
    assert (settings.data_dir / "secret.key").stat().st_size > 0


def test_without_hard_links_the_key_is_still_created_once(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    def no_link(*args: object, **kw: object) -> None:
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(os, "link", no_link)
    blob = Vault(settings).seal({"a": 1})
    assert Vault(settings).open(blob) == {"a": 1}
    assert stat.S_IMODE((settings.data_dir / "secret.key").stat().st_mode) == 0o600
    assert [p.name for p in settings.data_dir.iterdir()] == ["secret.key"]


def test_without_hard_links_an_existing_key_is_never_replaced(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    blob = Vault(settings).seal({"a": 1})
    before = (settings.data_dir / "secret.key").read_bytes()

    def no_link(*args: object, **kw: object) -> None:
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(os, "link", no_link)
    assert Vault(settings).open(blob) == {"a": 1}
    assert (settings.data_dir / "secret.key").read_bytes() == before


def test_a_failed_write_leaves_no_empty_key_file(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    def no_link(*args: object, **kw: object) -> None:
        raise OSError(95, "Operation not supported")

    def broken_fsync(fd: int) -> None:
        raise OSError(5, "disk error")

    monkeypatch.setattr(os, "link", no_link)
    monkeypatch.setattr(os, "fsync", broken_fsync)
    with pytest.raises(OSError):
        Vault(settings)
    assert list(settings.data_dir.iterdir()) == []
