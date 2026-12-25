import errno
import os
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from segue.config import Settings, prepare_data_dir
from segue.errors import ConfigError


def test_segue_listens_on_this_computer_only_unless_told_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().host == "127.0.0.1"
    monkeypatch.setenv("SEGUE_HOST", "0.0.0.0")
    assert Settings().host == "0.0.0.0"


def test_an_empty_host_does_not_open_segue_to_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    # A server that is given an empty host listens on every address.
    monkeypatch.setenv("SEGUE_HOST", "")
    assert Settings().host == "127.0.0.1"


def test_an_empty_setting_counts_as_none(monkeypatch: pytest.MonkeyPatch) -> None:
    names = ("SEGUE_DATA_DIR", "SEGUE_PORT", "SEGUE_INTERFACE_DIR", "APP_SECRET_KEY")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    without = Settings()
    for name in names:
        monkeypatch.setenv(name, "")
    assert Settings() == without


def test_the_data_folder_is_made_for_its_owner_only_and_nothing_is_left_in_it(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "new" / "data"
    prepare_data_dir(folder)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert list(folder.iterdir()) == []


def test_files_that_are_there_already_stay_as_they_are(tmp_path: Path) -> None:
    (tmp_path / "segue.db").write_bytes(b"songs")
    prepare_data_dir(tmp_path)
    assert (tmp_path / "segue.db").read_bytes() == b"songs"


def _a_file_in_its_place(folder: Path) -> None:
    folder.write_text("")


def _a_file_above_it(folder: Path) -> None:
    folder.parent.write_text("")


def _not_writable(folder: Path) -> None:
    folder.mkdir(mode=0o500)


def _a_database_of_somebody_else(folder: Path) -> None:
    folder.mkdir()
    (folder / "segue.db").touch(mode=0o400)


def _a_key_that_cannot_be_read(folder: Path) -> None:
    folder.mkdir()
    (folder / "secret.key").touch(mode=0o200)


needs_modes = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="modes do not stop this user"
)


@pytest.mark.parametrize(
    "spoil",
    [
        _a_file_in_its_place,
        _a_file_above_it,
        pytest.param(_not_writable, marks=needs_modes),
        pytest.param(_a_database_of_somebody_else, marks=needs_modes),
        pytest.param(_a_key_that_cannot_be_read, marks=needs_modes),
    ],
)
def test_a_data_folder_that_cannot_be_written_is_named(
    tmp_path: Path, spoil: Callable[[Path], None]
) -> None:
    folder = tmp_path / "above" / "data"
    if spoil is not _a_file_above_it:
        folder.parent.mkdir()
    spoil(folder)
    with pytest.raises(ConfigError, match="cannot use its data folder") as caught:
        prepare_data_dir(folder)
    assert str(folder) in str(caught.value)


@needs_modes
def test_segue_needs_to_write_its_own_files_only(tmp_path: Path) -> None:
    (tmp_path / "secret.key").touch(mode=0o400)
    (tmp_path / "copy of segue.db").touch(mode=0o400)
    prepare_data_dir(tmp_path)


def test_a_full_disk_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("segue.config.TemporaryFile", full)
    with pytest.raises(ConfigError, match="No space left on device"):
        prepare_data_dir(tmp_path)
