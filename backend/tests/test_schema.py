import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from segue.schema import schema

EVENTS = "/api/migration/events"
EXPORT = "/api/library/export"


def routes() -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (method.upper(), path): route
        for path, methods in schema()["paths"].items()
        for method, route in methods.items()
    }


def test_every_route_is_in_the_schema() -> None:
    assert set(routes()) == {
        ("GET", "/api/health"),
        ("POST", "/api/connect/{service}"),
        ("GET", "/api/connections"),
        ("GET", "/api/library"),
        ("POST", "/api/library/read"),
        ("GET", EXPORT),
        ("GET", "/api/limits"),
        ("POST", "/api/plan"),
        ("GET", "/api/migration"),
        ("GET", "/api/migration/shelf"),
        ("GET", EVENTS),
        ("GET", "/api/migration/test"),
        ("POST", "/api/migration/test"),
        ("POST", "/api/migration/test/answer"),
        ("POST", "/api/migration/start"),
        ("POST", "/api/migration/pause"),
        ("POST", "/api/migration/resume"),
        ("GET", "/api/review"),
        ("GET", "/api/skipped"),
        ("POST", "/api/review/{track_id}"),
        ("GET", "/api/failures"),
        ("POST", "/api/failures/retry"),
        ("GET", "/api/by-hand"),
        ("POST", "/api/by-hand/{item_id}"),
        ("POST", "/api/finish"),
    }


def test_every_answer_has_a_named_shape() -> None:
    for (_, path), route in routes().items():
        for status, answer in route["responses"].items():
            if status.startswith("2"):
                if path == EXPORT:  # a file
                    continue
                (content,) = answer["content"].values()
                shape = content.get("schema") or content["itemSchema"]
                if path == EVENTS:
                    shape = shape["properties"]["data"]["contentSchema"]
                    names = {one["$ref"].rsplit("/", 1)[1] for one in shape["oneOf"]}
                    assert names == {"StateEvent", "SongEvent", "AllowanceEvent", "LatestEvent"}
                    continue
                shape = shape.get("items", shape)
                assert "$ref" in shape, path
            else:
                shape = answer["content"]["application/json"]["schema"]
                assert shape == {"$ref": "#/components/schemas/Problem"}, (path, status)


def test_no_shape_is_open() -> None:
    shapes = schema()["components"]["schemas"]
    for name, shape in shapes.items():
        assert shape["additionalProperties"] is False, name
        for field, kind in shape["properties"].items():
            assert set(kind) - {"title", "description"}, f"{name}.{field} has no type"


def test_printing_needs_no_settings_and_makes_no_files(tmp_path: Path) -> None:
    printed = subprocess.run(
        [sys.executable, "-m", "segue.schema"],
        cwd=tmp_path,
        env={"PYTHONPATH": str(Path(__file__).parents[1])},
        capture_output=True,
        check=True,
    )
    assert json.loads(printed.stdout) == schema()
    assert printed.stderr == b""
    assert list(tmp_path.iterdir()) == []
