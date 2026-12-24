import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment prefix SEGUE_, except APP_SECRET_KEY."""

    model_config = SettingsConfigDict(env_prefix="SEGUE_", populate_by_name=True)

    data_dir: Path = Path("data")
    # The built interface. In the source tree, `frontend` is next to `backend`.
    interface_dir: Path = Path(__file__).parents[2] / "frontend" / "dist"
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
