"""The ping_unavailable repair issue follows Core's ICMP availability.

See HA_ADAPTER_SPEC.md § Startup (step 0a).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.cable_modem_monitor.const import DOMAIN
from custom_components.cable_modem_monitor.ping_issue import (
    ISSUE_ID,
    async_check_ping,
    async_remove_ping_issue_if_last,
)
from tests.ha_harness import MockConfigEntry

_AVAILABLE = "custom_components.cable_modem_monitor.ping_issue.icmp_available"


# fmt: off
CASES = [
    # (ICMP available, issue raised, id)
    (False,            True,         "unavailable-raises"),
    (True,             False,        "available-no-issue"),
]
# fmt: on


@pytest.mark.parametrize("available, raised", [c[:2] for c in CASES], ids=[c[2] for c in CASES])
async def test_issue_follows_availability(hass: Any, available: bool, raised: bool) -> None:
    """The issue exists exactly when Core reports ICMP is impossible."""
    with patch(_AVAILABLE, return_value=available):
        await async_check_ping(hass)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID)
    assert (issue is not None) is raised
    if issue is not None:
        assert issue.is_fixable is False
        assert issue.severity is ir.IssueSeverity.WARNING
        assert issue.translation_key == ISSUE_ID


async def test_issue_clears_once_ping_works(hass: Any) -> None:
    """A later setup that finds ping working deletes the issue."""
    with patch(_AVAILABLE, return_value=False):
        await async_check_ping(hass)
    with patch(_AVAILABLE, return_value=True):
        await async_check_ping(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID) is None


# fmt: off
REMOVE_CASES = [
    # (other entries remaining, issue kept, id)
    (0,                         False,      "last-entry-clears"),
    (1,                         True,       "another-entry-keeps"),
]
# fmt: on


@pytest.mark.parametrize("others, kept", [c[:2] for c in REMOVE_CASES], ids=[c[2] for c in REMOVE_CASES])
async def test_removing_the_last_entry_clears_the_issue(hass: Any, others: int, kept: bool) -> None:
    """The issue outlives an entry's removal only while another entry remains."""
    removed = MockConfigEntry(domain=DOMAIN)
    removed.add_to_hass(hass)
    for _ in range(others):
        MockConfigEntry(domain=DOMAIN).add_to_hass(hass)
    with patch(_AVAILABLE, return_value=False):
        await async_check_ping(hass)
    async_remove_ping_issue_if_last(hass, removed.entry_id)
    assert (ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID) is not None) is kept
