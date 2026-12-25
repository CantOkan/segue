import contextlib
import os
from pathlib import Path
from tempfile import TemporaryFile

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from segue.errors import ConfigError

# What Segue keeps in its data folder, and how it opens it.
_FILES = {"secret.key": "rb", "segue.db": "r+b", "segue.db-wal": "r+b", "segue.db-shm": "r+b"}


class Settings(BaseSettings):
    """Environment prefix SEGUE_, except APP_SECRET_KEY. An empty variable counts as none."""

    model_config = SettingsConfigDict(
        env_prefix="SEGUE_",
        env_ignore_empty=True,  # an empty host would mean every address of this computer
        populate_by_name=True,
    )

    data_dir: Path = Path("data")
    # The built interface. In the source tree, `frontend` is next to `backend`.
    interface_dir: Path = Path(__file__).parents[2] / "frontend" / "dist"
    # Anything else than this computer is only right inside a container, where the published port
    # decides who gets in: see docker-compose.yml.
    host: str = "127.0.0.1"
    port: int = 8321
    app_secret_key: str | None = Field(default=None, validation_alias="APP_SECRET_KEY")
    spotify_accounts_url: str = "https://accounts.spotify.com"
    spotify_api_url: str = "https://api.spotify.com/v1"
    google_authorize_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_oauth_url: str = "https://oauth2.googleapis.com"
    youtube_api_url: str = "https://www.googleapis.com/youtube/v3"


def ensure_private_dir(path: Path) -> None:
    """Create the folder (and parents) if missing; a folder made here is owner-only."""
    if path.exists():
        return
    ensure_private_dir(path.parent)
    path.mkdir(mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)  # the umask can only narrow mkdir's mode, never widen it


def prepare_data_dir(path: Path) -> None:
    """Make the folder if there is none, and try whether Segue can use it and its files there."""
    try:
        ensure_private_dir(path)
        with TemporaryFile(dir=path) as file:
            file.write(b"0")
            file.flush()  # a full disk says so only now
        for name, mode in _FILES.items():
            with contextlib.suppress(FileNotFoundError):
                (path / name).open(mode).close()
    except OSError as error:
        raise ConfigError(
            f"it cannot use its data folder {path.absolute()} ({error.strerror}). The folder "
            "and the files in it must belong to the user that Segue runs as, and the disk needs "
            "some free space."
        ) from None
