"""Tests for serial-labelled value scanning in ``check_fixture_pii``.

har-capture's serial pattern misses values behind field labels it does
not know and values inside base64-encoded bodies. The gate reads the
label instead: any field named for a serial must hold a placeholder.

Every guard case is paired with a live counterpart on the same surface,
so a guard cannot pass because the detector is broken.
"""

from __future__ import annotations

import base64
import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPT = Path(__file__).parent.parent / "scripts" / "check_fixture_pii.py"


def _load_module() -> Any:
    """Import the pre-commit hook script by path (see test_check_fixture_pii_urls)."""
    spec = importlib.util.spec_from_file_location("check_fixture_pii", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_fixture_pii"] = module
    spec.loader.exec_module(module)
    return module


pii = _load_module()

_SERIAL = "4821QX7730215"


def _entry(body: str, *, encoding: str | None = None, header: tuple[str, str] | None = None) -> dict[str, Any]:
    """Minimal HAR entry carrying one response body and optional request header."""
    content: dict[str, Any] = {"mimeType": "application/json", "text": body}
    if encoding:
        content["encoding"] = encoding
    headers = [{"name": header[0], "value": header[1]}] if header else []
    return {
        "request": {"url": "http://192.168.100.1/", "headers": headers},
        "response": {"headers": [], "content": content},
    }


def _b64(text: str) -> str:
    """Base64-encode a body as a HAR stores an encoded response."""
    return base64.b64encode(text.encode()).decode()


# ┌────────────────────────┬─────────────────────────────────────────────┬─────────┐
# │ surface                │ body                                        │ flagged │
# ├────────────────────────┼─────────────────────────────────────────────┼─────────┤
# │ JSON key               │ {"serial": real}                            │ yes     │
# │ JSON key, placeholder  │ {"serial": "[REDACTED]"}                    │ no      │
# │ base64 JSON body       │ base64({"serial": real})                    │ yes     │
# │ base64, placeholder    │ base64({"serial": "[REDACTED]"})            │ no      │
# │ XML element            │ <SerialNumber>real</SerialNumber>           │ yes     │
# │ XML, allowlisted       │ <SerialNumber>SERIAL_...</SerialNumber>     │ no      │
# │ HTML label cell        │ <td>Serial Number</td><td>real</td>         │ yes     │
# │ HTML, masked           │ <td>Serial Number</td><td>***</td>          │ no      │
# │ cookie header          │ serialNum=real                              │ yes     │
# │ cookie, placeholder    │ serialNum=[REDACTED]                        │ no      │
# │ label text, no digits  │ {"serial": "Unknown"}                       │ no      │
# │ HTML, tag in label     │ <td><strong>Serial Number</strong></td>...  │ yes     │
# │ HTML, tag, masked      │ same, value [REDACTED]                      │ no      │
# │ JSON key, upper case   │ {"SERIALNUM": real}                         │ yes     │
# │ XML with attributes    │ <SerialNumber type="cm">real</...>          │ yes     │
# │ JS unquoted key        │ {serialNumber: "real"}                      │ yes     │
# │ JS key, placeholder    │ {serialNumber: "[REDACTED]"}                │ no      │
# └────────────────────────┴─────────────────────────────────────────────┴─────────┘
#
# fmt: off
SERIAL_CASES = [
    # (entry, flagged)
    (_entry(f'{{"serial":"{_SERIAL}"}}'),                             True),
    (_entry('{"serial":"[REDACTED]"}'),                               False),
    (_entry(_b64(f'{{"serial":"{_SERIAL}"}}'), encoding="base64"),    True),
    (_entry(_b64('{"serial":"[REDACTED]"}'), encoding="base64"),      False),
    (_entry(f"<SerialNumber>{_SERIAL}</SerialNumber>"),               True),
    (_entry("<SerialNumber>SERIAL_0001</SerialNumber>"),              False),
    (_entry(f"<td>Serial Number</td><td>{_SERIAL}</td>"),             True),
    (_entry("<td>Serial Number</td><td>***</td>"),                    False),
    (_entry("", header=("Cookie", f"serialNum={_SERIAL}; lang=en")),  True),
    (_entry("", header=("Cookie", "serialNum=[REDACTED]; lang=en")),  False),
    (_entry('{"serial":"Unknown"}'),                                  False),
    (_entry(f"<td><strong>Serial Number</strong></td><td>{_SERIAL}</td>"), True),
    (_entry("<td><strong>Serial Number</strong></td><td>[REDACTED]</td>"), False),
    (_entry(f'{{"SERIALNUM":"{_SERIAL}"}}'),                          True),
    (_entry(f'<SerialNumber type="cm">{_SERIAL}</SerialNumber>'),     True),
    (_entry(f'var info = {{serialNumber: "{_SERIAL}"}};'),            True),
    (_entry('var info = {serialNumber: "[REDACTED]"};'),              False),
]
SERIAL_IDS = [
    "json", "json_placeholder", "base64", "base64_placeholder", "xml", "xml_allowlisted",
    "html_cell", "html_masked", "cookie", "cookie_placeholder", "label_text",
    "html_nested_label", "html_nested_masked", "json_uppercase", "xml_attributes",
    "js_unquoted_key", "js_unquoted_placeholder",
]
# fmt: on


@pytest.mark.parametrize("entry,flagged", SERIAL_CASES, ids=SERIAL_IDS)
def test_serial_labelled_values(entry: dict[str, Any], flagged: bool) -> None:
    """A serial-labelled field fails the gate unless it holds a placeholder."""
    issues = pii.check_har_serials({"log": {"entries": [entry]}})
    assert bool(issues) is flagged, issues


def test_finding_omits_the_value() -> None:
    """The gate's output names the field, never the serial itself."""
    issues = pii.check_har_serials({"log": {"entries": [_entry(f'{{"serial":"{_SERIAL}"}}')]}})
    assert issues
    assert all(_SERIAL not in issue for issue in issues)
