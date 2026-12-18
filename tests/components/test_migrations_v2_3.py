"""Tests for the v2.3 migration that re-probes HEAD support once."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.cable_modem_monitor import async_migrate_entry
from custom_components.cable_modem_monitor.const import CONF_SUPPORTS_HEAD, CONF_SUPPORTS_ICMP, DOMAIN
from custom_components.cable_modem_monitor.migrations import (
    v2_2_frequency_statistics as v2_2,
    v2_3_probe_rediscovery as v2_3,
)
from tests.ha_harness import MockConfigEntry

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

_PATCH_REDETECT = "custom_components.cable_modem_monitor.migrations.v2_3_probe_rediscovery.async_redetect_probes"
_PING = "cable_modem_ping_latency"
_HTTP = "cable_modem_http_latency"
_STORED = {CONF_SUPPORTS_ICMP: True, CONF_SUPPORTS_HEAD: True}

# fmt: off
# ┌───────────────────┬────────────────────┬─────────────┬───────────────────────────────────────┐
# │ probe result      │ saved icmp / head  │ rows left   │ description                           │
# ├───────────────────┼────────────────────┼─────────────┼───────────────────────────────────────┤
# │ no answer         │ True / True        │ ping, http  │ stored value stands                   │
# │ icmp ok, no head  │ True / False       │ ping        │ HEAD-less modem loses its http row    │
# │ no icmp, head ok  │ True / True        │ ping, http  │ ICMP result ignored: ping row kept    │
# │ both ok           │ True / True        │ ping, http  │ nothing to correct                    │
# │ neither           │ True / False       │ ping        │ only HEAD acted on                    │
# └───────────────────┴────────────────────┴─────────────┴───────────────────────────────────────┘
PROBE_CASES = [
    ("no_answer",      None,                                                    (True, True),  {_PING, _HTTP}),
    ("head_rejected",  {CONF_SUPPORTS_ICMP: True, CONF_SUPPORTS_HEAD: False},   (True, False), {_PING}),
    ("icmp_failed",    {CONF_SUPPORTS_ICMP: False, CONF_SUPPORTS_HEAD: True},   (True, True),  {_PING, _HTTP}),
    ("both_supported", {CONF_SUPPORTS_ICMP: True, CONF_SUPPORTS_HEAD: True},    (True, True),  {_PING, _HTTP}),
    ("neither",        {CONF_SUPPORTS_ICMP: False, CONF_SUPPORTS_HEAD: False},  (True, False), {_PING}),
]
# fmt: on


def _entry(minor_version: int) -> MockConfigEntry:
    """Build a v2 config entry carrying the v1 → v2 step's unprobed flags."""
    return MockConfigEntry(domain=DOMAIN, version=2, minor_version=minor_version, data=dict(_STORED))


def _register(hass: HomeAssistant, entry: MockConfigEntry, suffix: str) -> None:
    """Register a latency sensor for the entry."""
    er.async_get(hass).async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_{suffix}", config_entry=entry)


def _rows(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    """Latency sensor suffixes still registered for the entry."""
    registry = er.async_get(hass)
    return {
        suffix
        for suffix in (_PING, _HTTP)
        if registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{suffix}") is not None
    }


@pytest.mark.parametrize("name,probes,saved,rows", PROBE_CASES, ids=[c[0] for c in PROBE_CASES])
async def test_reprobe_saves_head_result_and_drops_dead_sensor(
    hass: HomeAssistant,
    name: str,
    probes: dict[str, bool] | None,
    saved: tuple[bool, bool],
    rows: set[str],
) -> None:
    """Only the HEAD result is saved, and the HTTP Latency row goes when HEAD is unsupported."""
    entry = _entry(2)
    entry.add_to_hass(hass)
    _register(hass, entry, _PING)
    _register(hass, entry, _HTTP)

    with patch(_PATCH_REDETECT, new=AsyncMock(return_value=probes)):
        assert await v2_3.async_migrate(hass, entry) is True

    assert (entry.data[CONF_SUPPORTS_ICMP], entry.data[CONF_SUPPORTS_HEAD]) == saved
    assert _rows(hass, entry) == rows
    assert entry.minor_version == v2_3.MINOR_VERSION


async def test_ignores_other_config_entries(hass: HomeAssistant) -> None:
    """Another entry's HTTP Latency row survives this entry's correction."""
    mine, other = _entry(2), _entry(3)
    mine.add_to_hass(hass)
    other.add_to_hass(hass)
    _register(hass, mine, _HTTP)
    _register(hass, other, _HTTP)

    with patch(_PATCH_REDETECT, new=AsyncMock(return_value={CONF_SUPPORTS_ICMP: True, CONF_SUPPORTS_HEAD: False})):
        await v2_3.async_migrate(hass, mine)

    assert _rows(hass, mine) == set()
    assert _rows(hass, other) == {_HTTP}


# fmt: off
# ┌───────┬─────────┬──────────┬──────────┬────────┬────────────────────────────────────┐
# │ minor │ 2.2 ok  │ runs 2.2 │ runs 2.3 │ result │ description                        │
# ├───────┼─────────┼──────────┼──────────┼────────┼────────────────────────────────────┤
# │ 1     │ yes     │ yes      │ yes      │ True   │ entry still on 2.1                 │
# │ 1     │ no      │ yes      │ no       │ False  │ a failed step stops the chain      │
# │ 2     │ yes     │ no       │ yes      │ True   │ entry already on 3.14.15           │
# │ 3     │ yes     │ no       │ no       │ True   │ already current                    │
# │ 4     │ yes     │ no       │ no       │ True   │ newer minor left alone             │
# └───────┴─────────┴──────────┴──────────┴────────┴────────────────────────────────────┘
ENTRY_POINT_CASES = [
    ("minor_1",        1, True,  True,  True,  True),
    ("minor_1_failed", 1, False, True,  False, False),
    ("minor_2",        2, True,  False, True,  True),
    ("minor_3",        3, True,  False, False, True),
    ("minor_4",        4, True,  False, False, True),
]
# fmt: on


@pytest.mark.parametrize(
    "name,minor,ok_2_2,runs_2_2,runs_2_3,result", ENTRY_POINT_CASES, ids=[c[0] for c in ENTRY_POINT_CASES]
)
async def test_async_migrate_entry_chains_minor_steps(
    hass: HomeAssistant, name: str, minor: int, ok_2_2: bool, runs_2_2: bool, runs_2_3: bool, result: bool
) -> None:
    """The component hook runs each minor step only for entries below it, in order, stopping on failure."""
    entry = _entry(minor)
    entry.add_to_hass(hass)
    calls = MagicMock()

    def _step(
        module_name: str, target: int, ok: bool = True
    ) -> Callable[[HomeAssistant, MockConfigEntry], Awaitable[bool]]:
        async def _migrate(h: HomeAssistant, e: MockConfigEntry) -> bool:
            calls(module_name)
            if ok:
                h.config_entries.async_update_entry(e, minor_version=target)
            return ok

        return _migrate

    with (
        patch.object(v2_2, "async_migrate", _step("2.2", v2_2.MINOR_VERSION, ok_2_2)),
        patch.object(v2_3, "async_migrate", _step("2.3", v2_3.MINOR_VERSION)),
    ):
        assert await async_migrate_entry(hass, entry) is result

    expected = [step for step, ran in (("2.2", runs_2_2), ("2.3", runs_2_3)) if ran]
    assert [c.args[0] for c in calls.call_args_list] == expected


def test_config_flow_declares_minor_version() -> None:
    """New entries are created at the latest minor version, so they skip every minor step."""
    from custom_components.cable_modem_monitor.config_flow import CableModemMonitorConfigFlow

    assert CableModemMonitorConfigFlow.MINOR_VERSION == v2_3.MINOR_VERSION
