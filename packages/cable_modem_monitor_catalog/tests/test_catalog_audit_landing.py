"""Tests for the audit's Landing column: whether a config's fixtures hold the page Auto-detect reads.

Fixtures are synthetic; no catalog modem is named.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

_GENERATOR = Path(__file__).resolve().parents[1] / "scripts" / "generate_catalog_index.py"
_spec = importlib.util.spec_from_file_location("generate_catalog_index", _GENERATOR)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
landing_note = _module.landing_note


def _get(url: str, *, status: int = 200, text: str = "", location: str | None = None) -> dict[str, Any]:
    headers = [{"name": "Location", "value": location}] if location else []
    return {
        "request": {"method": "GET", "url": url},
        "response": {"status": status, "headers": headers, "content": {"text": text}},
    }


ROOT_PAGE = [_get("http://m/", text="<html>Login</html>")]
ROOT_EMPTY = [_get("http://m/")]
REDIRECT_TO_PAGE = [_get("http://m/", status=302, location="/login.html"), _get("http://m/login.html", text="form")]
REDIRECT_UNRECORDED = [_get("http://m/", status=302, location="/login.html")]
DATA_ONLY = [_get("http://m/status.html", text="channels")]
ROOT_WITH_QUERY = [_get("http://m/?page=1", text="page")]
ROOT_POST = [{**_get("http://m/", text="page"), "request": {"method": "POST", "url": "http://m/"}}]

# ┌──────────────────────────────────────────────┬──────────────┐
# │ fixtures                                     │ landing      │
# ├──────────────────────────────────────────────┼──────────────┤
# │ GET / answers a page                         │ captured     │
# │ GET / redirects to a recorded page           │ captured     │
# │ GET / recorded without a body                │ not captured │
# │ GET / redirects to a request never recorded  │ not captured │
# │ only data pages                              │ not captured │
# │ root with a query string only                │ not captured │
# │ root POST only                               │ not captured │
# │ no fixture                                   │ not captured │
# │ one of two fixtures holds the page           │ captured     │
# │ one empty root, one data-only                │ not captured │
# └──────────────────────────────────────────────┴──────────────┘
#
# fmt: off
CASES = [
    ({"modem.har": ROOT_PAGE},                                 "captured",     "root-page"),
    ({"modem.har": REDIRECT_TO_PAGE},                          "captured",     "redirect-followed"),
    ({"modem.har": ROOT_EMPTY},                                "not captured", "root-empty"),
    ({"modem.har": REDIRECT_UNRECORDED},                       "not captured", "redirect-target-missing"),
    ({"modem.har": DATA_ONLY},                                 "not captured", "data-only"),
    ({"modem.har": ROOT_WITH_QUERY},                           "not captured", "root-query"),
    ({"modem.har": ROOT_POST},                                 "not captured", "root-post"),
    ({},                                                       "not captured", "no-fixture"),
    ({"modem.har": DATA_ONLY, "modem-b.har": ROOT_PAGE},       "captured",     "one-of-two"),
    ({"modem.har": ROOT_EMPTY, "modem-b.har": DATA_ONLY},      "not captured", "empty-root-and-data-only"),
]
# fmt: on


@pytest.mark.parametrize(("fixtures", "expected", "case_id"), CASES, ids=[c[-1] for c in CASES])
def test_landing_note(tmp_path: Path, fixtures: dict[str, list[dict[str, Any]]], expected: str, case_id: str) -> None:
    """A config's landing is judged by the fixtures that replay with it."""
    modem_dir = tmp_path / "acme" / "x1"
    (modem_dir / "test_data").mkdir(parents=True)
    (modem_dir / "modem.yaml").write_text("model: X1\n", encoding="utf-8")
    for name, entries in fixtures.items():
        (modem_dir / "test_data" / name).write_text(json.dumps({"log": {"entries": entries}}), encoding="utf-8")

    assert landing_note({"path": "acme/x1", "yaml_file": "modem.yaml"}, tmp_path) == expected


def test_fixture_of_another_variant_is_not_this_configs_landing(tmp_path: Path) -> None:
    """A fixture that replays with a sibling variant's config does not count for this one."""
    modem_dir = tmp_path / "acme" / "x1"
    (modem_dir / "test_data").mkdir(parents=True)
    (modem_dir / "modem.yaml").write_text("model: X1\n", encoding="utf-8")
    (modem_dir / "modem-alt.yaml").write_text("model: X1\n", encoding="utf-8")
    (modem_dir / "test_data" / "modem.har").write_text(json.dumps({"log": {"entries": DATA_ONLY}}), encoding="utf-8")
    (modem_dir / "test_data" / "modem-alt.har").write_text(
        json.dumps({"log": {"entries": ROOT_PAGE}}), encoding="utf-8"
    )

    assert landing_note({"path": "acme/x1", "yaml_file": "modem.yaml"}, tmp_path) == "not captured"
    assert landing_note({"path": "acme/x1", "yaml_file": "modem-alt.yaml"}, tmp_path) == "captured"
