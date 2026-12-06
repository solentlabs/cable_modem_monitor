"""Tests for the audit's capture-kind column: ``_capture_kind`` reads the HAR creator.

Vocabulary is MODEM_INTAKE_WORKFLOW.md § Assembled fixtures. An assembled
fixture takes the label of its weakest part: a composite reads ``hybrid``
only when its creator says so, ``synthetic`` when it says so (a synthetic
base or a hand-built entry), and ``reconstructed`` otherwise.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_GENERATOR = Path(__file__).resolve().parents[1] / "scripts" / "generate_catalog_index.py"
_spec = importlib.util.spec_from_file_location("generate_catalog_index", _GENERATOR)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
_capture_kind = _module._capture_kind
capture_note = _module.capture_note

# ┌───────────────────────────────────────────────────┬───────────────┬──────────────────────────────┐
# │ creator name                                      │ kind          │ description                  │
# ├───────────────────────────────────────────────────┼───────────────┼──────────────────────────────┤
# │ har-capture                                       │ real          │ capture tool                 │
# │ Firefox                                           │ real          │ browser export               │
# │ fixtures_to_har (synthetic)                       │ synthetic     │ synthetic producer           │
# │ composite (hybrid of two same-device captures)    │ hybrid        │ real captures, same unit     │
# │ composite (synthetic + har-capture)               │ synthetic     │ synthetic base wins          │
# │ composite (real session + synthetic login entry)  │ synthetic     │ hand-built entry wins        │
# │ composite (real session + sibling restart)        │ reconstructed │ sibling-model transplant     │
# │ composite (signal page + another unit's pages)    │ reconstructed │ parts from different units   │
# │ reconstructed (xb7 template + diagnostics)        │ reconstructed │ sibling template             │
# │ (empty)                                           │ generated     │ no recorded producer         │
# └───────────────────────────────────────────────────┴───────────────┴──────────────────────────────┘
#
# fmt: off
CREATOR_CASES = [
    # (creator,                                          kind,            id)
    ("har-capture",                                      "real",          "capture_tool"),
    ("Firefox",                                          "real",          "browser_export"),
    ("fixtures_to_har (synthetic)",                      "synthetic",     "synthetic_producer"),
    ("composite (hybrid of two same-device captures)",   "hybrid",        "same_unit_composite"),
    ("composite (synthetic + har-capture)",              "synthetic",     "synthetic_base_composite"),
    ("composite (real session + synthetic login entry)", "synthetic",     "hand_built_entry_composite"),
    ("composite (real session + sibling restart)",       "reconstructed", "sibling_transplant"),
    ("composite (signal page + another unit's pages)",    "reconstructed", "cross_unit_composite"),
    ("reconstructed (xb7 template + diagnostics)",       "reconstructed", "reconstruction"),
    ("",                                                 "generated",     "no_producer"),
]
# fmt: on


@pytest.mark.parametrize("creator,kind", [c[:2] for c in CREATOR_CASES], ids=[c[2] for c in CREATOR_CASES])
def test_capture_kind_from_creator(tmp_path: Path, creator: str, kind: str) -> None:
    """The creator name maps to the audit's capture-kind label."""
    har = tmp_path / "modem.har"
    har.write_text(json.dumps({"log": {"version": "1.2", "creator": {"name": creator}, "entries": []}}))
    assert _capture_kind(har) == kind


def _write_har(path: Path, creator: str) -> None:
    path.write_text(json.dumps({"log": {"version": "1.2", "creator": {"name": creator}, "entries": []}}))


# Fixture-to-config pairing follows Core's stem walk: exact stem, then
# strip trailing -segments, then modem.yaml.
REAL = "Playwright"
SYN = "fixtures_to_har (synthetic)"

# fmt: off
PAIRING_CASES = [
    # (fixtures {stem: creator},                  config,           note,        id)
    ({"modem": REAL, "modem-alt": SYN},           "modem.yaml",     "—",         "sibling_synthetic_ignored"),
    ({"modem": REAL, "modem-alt": SYN},           "modem-alt.yaml", "synthetic", "exact_stem"),
    ({"modem-alt": REAL, "modem-alt-b64": SYN},   "modem-alt.yaml", "synthetic", "stem_walk"),
    ({"modem-other": SYN},                        "modem.yaml",     "synthetic", "fallback_to_modem_yaml"),
    ({"modem-alt": REAL},                         "modem.yaml",     "",          "no_paired_fixture"),
]
# fmt: on


@pytest.mark.parametrize("fixtures,config,note", [c[:3] for c in PAIRING_CASES], ids=[c[3] for c in PAIRING_CASES])
def test_capture_note_grades_only_this_configs_fixtures(
    tmp_path: Path, fixtures: dict[str, str], config: str, note: str
) -> None:
    """A config is graded by the fixtures that replay with it, not by a sibling variant's."""
    modem_dir = tmp_path / "acme" / "x1"
    (modem_dir / "test_data").mkdir(parents=True)
    for yaml_file in ("modem.yaml", "modem-alt.yaml"):
        (modem_dir / yaml_file).write_text("model: X1\n", encoding="utf-8")
    for stem, creator in fixtures.items():
        _write_har(modem_dir / "test_data" / f"{stem}.har", creator)

    assert capture_note({"path": "acme/x1", "yaml_file": config}, tmp_path) == note
