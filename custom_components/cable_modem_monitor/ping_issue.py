"""Repair issue raised when this Home Assistant install cannot send ping.

Core's ``icmp.available()`` is False when no ICMP socket is permitted and
no ``ping`` command is on ``PATH``. Ping checks are then off for every
modem, so one issue covers the install. Core decides availability once per
process, so the issue clears at the first entry setup after a restart that
finds ping working, or when the last entry is removed.

See HA_ADAPTER_SPEC.md § Startup.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from solentlabs.cable_modem_monitor_core.icmp import available as icmp_available

from .const import DOMAIN

ISSUE_ID = "ping_unavailable"


async def async_check_ping(hass: HomeAssistant) -> None:
    """Raise the ping-unavailable issue when ICMP is impossible; clear it otherwise."""
    if await hass.async_add_executor_job(icmp_available):
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ID)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ID,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_ID,
    )


@callback
def async_remove_ping_issue_if_last(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the issue when the entry being removed is the integration's last."""
    if all(entry.entry_id == entry_id for entry in hass.config_entries.async_entries(DOMAIN)):
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ID)
