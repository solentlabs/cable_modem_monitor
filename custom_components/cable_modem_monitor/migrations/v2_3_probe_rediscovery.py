"""Migrate config entries from v2.2 to v2.3: re-probe HEAD support once.

The v1 → v2 step writes ``supports_head`` as ``True`` without probing, so
a modem that does not answer HEAD keeps an HTTP Latency sensor that never
reports. This step runs Reset Entities' probe re-detection once, saves
only its ``supports_head`` result, and removes the HTTP Latency registry
row when HEAD is not supported. A modem that does not answer an HTTP GET
keeps its stored value (ORCHESTRATION_SPEC § Probe Discovery), and Reset
Entities stays the remedy.

Every entry below 2.3 is re-probed, since migrated entries carry no
marker. A false negative costs a working sensor until Reset Entities;
for HEAD that is accepted because a wrong ``True`` leaves a sensor that
never reports (#247), and the GET check turns a modem that is not
answering into a skip. ``supports_icmp`` is left alone: the ICMP check is
a single echo whose false negative already removed a working Ping
sensor (#57), while a wrong ``True`` only leaves the sensor empty and
Status reading "ICMP blocked".

This is a minor-version step, not a ``v{N}_to_v{M}`` file, so the
registry does not discover it; ``async_migrate_entry`` calls it.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from ..config_flow_helpers import async_redetect_probes
from ..const import CONF_SUPPORTS_HEAD, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Must match ConfigFlow.MINOR_VERSION in config_flow.py
MINOR_VERSION = 3

# unique_id suffix of the sensor that ``supports_head`` gates in sensor.py.
_HTTP_LATENCY_SUFFIX = "cable_modem_http_latency"


async def async_migrate(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Save re-detected HEAD support, drop a dead HTTP Latency sensor, and record minor version 3."""
    probes = await async_redetect_probes(hass, entry.data)
    if probes is None:
        _LOGGER.warning(
            "HEAD support of entry %s was not re-checked on upgrade; press Reset Entities to re-check it",
            entry.entry_id,
        )
        hass.config_entries.async_update_entry(entry, minor_version=MINOR_VERSION)
        return True

    supports_head = probes[CONF_SUPPORTS_HEAD]
    if not supports_head:
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{_HTTP_LATENCY_SUFFIX}")
        if entity_id is not None:
            _LOGGER.info("Removing %s: the modem does not answer HTTP HEAD", entity_id)
            registry.async_remove(entity_id)

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_SUPPORTS_HEAD: supports_head}, minor_version=MINOR_VERSION
    )
    return True
