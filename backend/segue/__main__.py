import contextlib
import socket
import sys

import uvicorn
from fastapi import FastAPI

from segue.config import Settings, prepare_data_dir
from segue.errors import ConfigError
from segue.log import start_log
from segue.main import create_app

STOP_WITHIN = 3  # seconds for the last answers, once the app has to stop


class Server(uvicorn.Server):
    """Ends the event streams of open pages first: uvicorn waits for every answer to end before
    it tells the app to stop, and these never end by themselves."""

    def __init__(self, app: FastAPI, port: int, host: str = "127.0.0.1") -> None:
        super().__init__(
            uvicorn.Config(
                app, host=host, port=port, timeout_graceful_shutdown=STOP_WITHIN, log_config=None
            )
        )
        self._events = app.state.events

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        self._events.close()
        await super().shutdown(sockets)


def main() -> None:
    start_log()
    settings = Settings()
    try:
        prepare_data_dir(settings.data_dir)
        app = create_app(settings)
    except ConfigError as error:
        sys.exit(f"Segue cannot start: {error}")
    with contextlib.suppress(KeyboardInterrupt):  # Ctrl+C, after everything has stopped
        Server(app, settings.port, settings.host).run()


if __name__ == "__main__":
    main()
