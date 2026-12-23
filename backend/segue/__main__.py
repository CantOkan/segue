import sys

import uvicorn

from segue.config import Settings
from segue.errors import ConfigError
from segue.main import create_app


def main() -> None:
    settings = Settings()
    try:
        app = create_app(settings)
    except ConfigError as error:
        sys.exit(f"Segue cannot start: {error}")
    uvicorn.run(app, host="127.0.0.1", port=settings.port)


if __name__ == "__main__":
    main()
