from datetime import UTC, datetime
from pathlib import Path

import pytest

from segue.config import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", app_secret_key=None)


@pytest.fixture
def fixed_clock():  # type: ignore[no-untyped-def]
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    return lambda: moment
