from typing import Literal

ErrorKind = Literal[
    "busy",
    "allowance",
    "signed_out",
    "no_channel",
    "video_removed",
    "rating_disabled",
    "playlist_full",
    "playlist_gone",
    "already_there",
    "not_found_at_check",
    "unknown",
]


class ServiceError(Exception):
    """A failure of Spotify or YouTube that the worker knows how to handle."""

    def __init__(self, kind: ErrorKind, message: str, *, daily_limit: bool = False) -> None:
        super().__init__(message)
        self.kind: ErrorKind = kind
        self.message = message
        # With "busy": the day's searches are running out. Some may still get through.
        self.daily_limit = daily_limit


class NotPossible(Exception):
    """The move is not in a state that allows this. The message is shown to the user."""


class Unusable(Exception):
    """Something in a request cannot be used. The message is shown to the user."""


class NotThere(Exception):
    """The address of a request names something that does not exist. For the user, too."""


class ConfigError(Exception):
    """The app is set up wrongly. The message never contains a secret."""


class VaultError(Exception):
    """A sealed blob could not be opened. The message never contains its contents."""
