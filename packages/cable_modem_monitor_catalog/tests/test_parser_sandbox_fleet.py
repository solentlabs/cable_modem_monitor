"""Every catalog parser.py passes Core's parser sandbox.

If the sandbox's allowlist tightens and breaks an existing parser, this
names the modem. Discovery covers the whole catalog; adding a parser.py
adds a case.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from solentlabs.cable_modem_monitor_catalog import CATALOG_PATH
from solentlabs.cable_modem_monitor_core.validation.parser_sandbox import validate_parser_sandbox

_PARSERS = sorted(CATALOG_PATH.rglob("parser.py"))


def test_catalog_has_parsers() -> None:
    """Discovery finds at least one parser.py, so an empty walk cannot pass silently."""
    assert _PARSERS


@pytest.mark.parametrize("parser_py", _PARSERS, ids=[str(p.parent.relative_to(CATALOG_PATH)) for p in _PARSERS])
def test_parser_passes_sandbox(parser_py: Path) -> None:
    """The parser.py has no sandbox violations."""
    assert [str(v) for v in validate_parser_sandbox(parser_py.read_text(encoding="utf-8"))] == []
