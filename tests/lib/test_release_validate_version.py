"""Tests for ``validate_version`` in scripts/release.py.

PEP 440 normalizes a leading zero away (``2027.01.0`` publishes as
``2027.1.0``), so a zero-padded version would leave the tag and
manifest disagreeing with PyPI. docs/reference/RELEASING.md § Version
Numbering forbids it; the gate rejects it in every numeric part.
"""

from __future__ import annotations

import pytest

from tests.fixture_helpers import load_script

_mod = load_script("scripts/release.py")

# ┌──────────────────────────┬───────┬────────────────────────────┐
# │ version                  │ valid │ description                │
# ├──────────────────────────┼───────┼────────────────────────────┤
# │ "2027.1.0"               │ True  │ calendar stable            │
# │ "2027.1.0-beta.1"        │ True  │ calendar beta              │
# │ "2027.12.3"              │ True  │ two-digit month, patch     │
# │ "3.14.15"                │ True  │ last pi stable             │
# │ "2027.01.0"              │ False │ zero-padded month          │
# │ "02027.1.0"              │ False │ zero-padded year           │
# │ "2027.1.00"              │ False │ zero-padded patch          │
# │ "2027.1.0-beta.01"       │ False │ zero-padded beta number    │
# │ "2027.1"                 │ False │ missing patch slot         │
# │ "v2027.1.0"              │ False │ tag prefix                 │
# │ "2027.1.0-rc.1"          │ False │ unsupported pre-release    │
# │ "2027.1.0\n"             │ False │ trailing newline           │
# └──────────────────────────┴───────┴────────────────────────────┘
#
# fmt: off
VERSION_CASES = [
    ("2027.1.0",          True,  "calendar stable"),
    ("2027.1.0-beta.1",   True,  "calendar beta"),
    ("2027.12.3",         True,  "two-digit month, patch"),
    ("3.14.15",           True,  "last pi stable"),
    ("2027.01.0",         False, "zero-padded month"),
    ("02027.1.0",         False, "zero-padded year"),
    ("2027.1.00",         False, "zero-padded patch"),
    ("2027.1.0-beta.01",  False, "zero-padded beta number"),
    ("2027.1",            False, "missing patch slot"),
    ("v2027.1.0",         False, "tag prefix"),
    ("2027.1.0-rc.1",     False, "unsupported pre-release"),
    ("2027.1.0\n",        False, "trailing newline"),
]
# fmt: on


@pytest.mark.parametrize(
    "version,valid,desc",
    VERSION_CASES,
    ids=[c[2] for c in VERSION_CASES],
)
def test_validate_version(version: str, valid: bool, desc: str) -> None:
    """Each version string is accepted or rejected per the table."""
    assert _mod.validate_version(version) is valid
