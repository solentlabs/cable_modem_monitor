"""Auth badges in the generated catalog README stay distinct per strategy.

TEST DATA TABLES
================
The table is Core's auth registry itself: every registered strategy is a
row, so a strategy added to Core without a badge fails here instead of
rendering as a grey "Other" badge whose label can collide with another's
(json_sjcl's derived label once read "sjcl", the same as form_sjcl's).
SUMMARY_CASES drives the Auth table in the README legend.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from solentlabs.cable_modem_monitor_core.models.modem_config.auth import get_strategy_display_labels

# catalog_reference lives in scripts/, not as an installed module; load it by
# file path, as test_catalog_index_display_names does for its sibling.
_REFERENCE = Path(__file__).resolve().parents[1] / "scripts" / "catalog_reference.py"
_spec = importlib.util.spec_from_file_location("catalog_reference", _REFERENCE)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

# =============================================================================
# Test Data Tables
# =============================================================================

# fmt: off
STRATEGIES = sorted(get_strategy_display_labels())
# fmt: on


@pytest.mark.parametrize("strategy", STRATEGIES, ids=STRATEGIES)
def test_strategy_has_its_own_color(strategy: str) -> None:
    """Every Core strategy has an explicit badge color, not the grey fallback."""
    assert strategy in _module._AUTH_COLORS


@pytest.mark.parametrize("strategy", STRATEGIES, ids=STRATEGIES)
def test_strategy_has_a_legend_group(strategy: str) -> None:
    """Every Core strategy sits in a named legend group, not the catch-all."""
    groups = [name for name, strategies in _module._auth_groups() if strategy in strategies]
    assert groups, f"{strategy} missing from the legend"
    assert groups != ["Other"], f"{strategy} fell into the Other group"


def test_badge_labels_are_unique() -> None:
    """No two strategies render the same badge text."""
    labels = [_module._auth_badge_label(s) for s in STRATEGIES]
    assert len(labels) == len(set(labels)), labels


# ┌──────────────────────────────────────┬──────────────────────────────────────────────┬─────────────────────────┐
# │ counts                               │ expected rows (family, badge label, count)   │ description             │
# ├──────────────────────────────────────┼──────────────────────────────────────────────┼─────────────────────────┤
# │ one strategy                         │ one row, family named                        │ single                  │
# │ two in one family                    │ family on the first row only                 │ family named once       │
# │ zero count                           │ row omitted                                  │ zero count dropped      │
# │ two families                         │ legend group order, not count order          │ group order             │
# └──────────────────────────────────────┴──────────────────────────────────────────────┴─────────────────────────┘
#
# fmt: off
SUMMARY_CASES = [
    ({"basic": 6},                   [("Simple", "basic", 6)],                              "single"),
    ({"form": 17, "form_pbkdf2": 3}, [("Form-based", "form", 17), ("", "pbkdf2", 3)],       "family named once"),
    ({"hnap": 7, "json_rpc": 0},     [("Protocol", "hnap", 7)],                             "zero count dropped"),
    ({"hnap": 9, "none": 1},         [("No auth", "none", 1), ("Protocol", "hnap", 9)],     "group order"),
]
# fmt: on


@pytest.mark.parametrize(("counts", "expected", "desc"), SUMMARY_CASES, ids=[c[2] for c in SUMMARY_CASES])
def test_auth_summary_rows(counts: dict[str, int], expected: list[tuple[str, str, int]], desc: str) -> None:
    """The summary table lists each used strategy once, grouped by legend family."""
    rows = _module.generate_auth_legend(counts)[2:]
    cells = [[c.strip() for c in row.strip("|").split("|")] for row in rows]
    actual = [(family, strategy.split("]")[0].removeprefix("!["), int(n)) for family, strategy, n in cells]
    assert actual == expected
