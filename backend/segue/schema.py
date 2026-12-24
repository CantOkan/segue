"""Prints the OpenAPI document of the API: `python -m segue.schema`.

The app itself does not serve it. Printing it opens no database and needs no settings.
"""

import json
from typing import Any

from fastapi import FastAPI

from segue.main import add_routes


def schema() -> dict[str, Any]:
    app = FastAPI(title="Segue")
    add_routes(app)
    return app.openapi()


if __name__ == "__main__":
    print(json.dumps(schema(), indent=2, ensure_ascii=False))
