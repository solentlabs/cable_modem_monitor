"""Shared test helpers for the catalog_tools tests.

catalog_tools owns its copy rather than importing Core's
``tests/_helpers.py``: Core's test package is not shipped, and the
packages must test on their own if the repositories split. Named so it
collides with neither Core's ``tests._helpers`` nor the HA tests'
``tests.fixture_helpers``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def collect_fixtures(directory: Path) -> list[Path]:
    """Collect all JSON fixture files from a directory, sorted by name."""
    return sorted(directory.glob("*.json"))


def load_fixture(path: Path) -> dict[str, Any]:
    """Load a JSON fixture file and return the parsed dict."""
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def write_har(tmp_path: Path, har_data: dict[str, Any]) -> Path:
    """Write a HAR dict to a temp file and return the path."""
    har_file = tmp_path / "test.har"
    har_file.write_text(json.dumps(har_data))
    return har_file
