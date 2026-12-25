"""What a service sent, as far as it has the expected shape. The rest is left out."""

from typing import Any


def as_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def as_object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_objects(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
