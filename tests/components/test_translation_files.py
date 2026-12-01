"""Every translation file is named for a language Home Assistant loads.

Home Assistant reads ``translations/<language>.json`` using its own
language code, logs a missing file only at DEBUG, and falls back to
English. A file named for any other code never loads: ``zh-CN.json``
shipped from v3.9.0 while Home Assistant asks for ``zh-Hans``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.generated.languages import LANGUAGES

_TRANSLATIONS_DIR = Path(__file__).resolve().parents[2] / "custom_components" / "cable_modem_monitor" / "translations"


@pytest.mark.parametrize("path", sorted(_TRANSLATIONS_DIR.glob("*.json")), ids=lambda path: path.stem)
def test_translation_file_is_named_for_a_home_assistant_language(path: Path) -> None:
    """The stem must be a code Home Assistant requests, or the file never loads."""
    assert path.stem in LANGUAGES
