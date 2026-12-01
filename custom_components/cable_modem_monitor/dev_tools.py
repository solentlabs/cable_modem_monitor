"""Dev tool implementations for Cable Modem Monitor.

Contains the dashboard card YAML generator and channel identity converter —
the two developer-facing tools whose implementations are decoupled from
service registration wiring.  Service registration lives in services.py,
which imports the handler factories from here.

See HA_ADAPTER_SPEC.md § Services.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

import homeassistant.helpers.device_registry as dr
import yaml
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import get_instance
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import slugify as ha_slugify

from .const import (
    CONF_CHANNEL_IDENTITY,
    CONF_ENTITY_PREFIX,
    CONF_SUPPORTS_HEAD,
    CONF_SUPPORTS_ICMP,
    CONSUMED_SYSTEM_INFO_FIELDS,
    DISPLAY_ONLY_SYSTEM_INFO_FIELDS,
    DOMAIN,
    ChannelIdentity,
)
from .coordinator import CableModemConfigEntry
from .lib.utils import get_device_name

_LOGGER = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Device target resolution (dev-tool variant — single-entry lookups)
# ------------------------------------------------------------------


def _find_loaded_entry(
    hass: HomeAssistant,
) -> CableModemConfigEntry | None:
    """Find the first loaded config entry for our domain."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if hasattr(entry, "runtime_data") and entry.runtime_data is not None:
            return entry
    return None


def _resolve_config_entry_for_device(
    hass: HomeAssistant,
    device_id: str,
) -> CableModemConfigEntry | None:
    """Resolve a device_id to a loaded config entry for our domain."""
    registry = dr.async_get(hass)
    device = registry.async_get(device_id)
    if device is None:
        return None

    for entry_id in device.config_entries:
        entry = hass.config_entries.async_get_entry(entry_id)
        if (
            entry is not None
            and entry.domain == DOMAIN
            and hasattr(entry, "runtime_data")
            and entry.runtime_data is not None
        ):
            return entry  # type: ignore[return-value]  # rationale: async_get_entry returns ConfigEntry | None; the domain + runtime_data guards above confirm this is our typed entry

    return None


# ------------------------------------------------------------------
# Entity ID resolution — the registry is the authority (#205)
# ------------------------------------------------------------------

# Probe for the live prefix: every install has a Status sensor, and its
# unique ID suffix and entity ID suffix are both "status".
_PREFIX_PROBE_SUFFIX = "status"


class _EntityResolver:
    """Maps a dashboard reference to the entity ID HA actually assigned.

    ``has_entity_name = True`` composes entity IDs from the device name, so
    renaming the device renames them. Only the unique ID is ours and stable,
    so that is the key (#205).
    """

    def __init__(self, hass: HomeAssistant, entry: CableModemConfigEntry) -> None:
        self._registry = er.async_get(hass)
        self._entry_id = entry.entry_id

    def sensor(self, unique_suffix: str) -> str | None:
        """Entity ID for a sensor, or None when absent or disabled."""
        return self._lookup("sensor", f"{self._entry_id}_cable_modem_{unique_suffix}")

    def button(self, unique_suffix: str) -> str | None:
        """Entity ID for a button, or None when absent or disabled."""
        # Buttons carry no ``cable_modem_`` infix.
        return self._lookup("button", f"{self._entry_id}_{unique_suffix}")

    def _lookup(self, domain: str, unique_id: str) -> str | None:
        entity_id = self._registry.async_get_entity_id(domain, DOMAIN, unique_id)
        if entity_id is None:
            return None
        record = self._registry.async_get(entity_id)
        # Disabled keeps an ID but carries no state, so the row renders
        # empty. hidden_by is not checked: hidden entities still have state
        # and render when a card names them directly.
        if record is not None and record.disabled_by is not None:
            return None
        return entity_id


def _append_row(rows: list[dict[str, Any]], entity_id: str | None, **fields: Any) -> None:
    """Append an entity row with *fields*, or nothing if the entity is unresolved."""
    if entity_id is None:
        return
    rows.append({"entity": entity_id, **fields})


def _append_card(cards: list[dict[str, Any]], card: dict[str, Any] | None) -> None:
    """Append *card* unless it is None (nothing resolved for it)."""
    if card is not None:
        cards.append(card)


def _get_entity_prefix(entry: CableModemConfigEntry, resolver: _EntityResolver | None = None) -> str:
    """The live entity ID prefix, probed from the registry, else settings.

    Statistic IDs are historical strings with no unique ID to look up, so
    the statistic tools need the prefix itself.
    """
    if resolver is not None:
        probe = resolver.sensor(_PREFIX_PROBE_SUFFIX)
        if probe is not None:
            return probe.split(".", 1)[1].removesuffix(f"_{_PREFIX_PROBE_SUFFIX}")
    data = entry.data
    device_name = get_device_name(
        data.get(CONF_ENTITY_PREFIX, "default"),
        model=entry.runtime_data.modem_identity.model,
        host=data.get(CONF_HOST, ""),
    )
    return str(ha_slugify(device_name))


# ------------------------------------------------------------------
# Channel helpers — read v3.14 ModemSnapshot data directly
# ------------------------------------------------------------------


def _get_channel_info_id_mode(
    channels: list[dict[str, Any]],
    default_type: str,
) -> list[tuple[str, int]]:
    """Extract (channel_type, channel_id) pairs for ID mode dashboards.

    Args:
        channels: Channel dicts from modem_data.
        default_type: Fallback type when channel_type is absent.
    """
    result: list[tuple[str, int]] = []
    for idx, ch in enumerate(channels):
        ch_type = ch.get("channel_type", default_type)
        ch_id = ch.get("channel_id", idx + 1)
        if isinstance(ch_id, str):
            try:
                ch_id = int(ch_id)
            except ValueError:
                ch_id = idx + 1
        result.append((ch_type, ch_id))
    return sorted(result)


def _get_channel_info_number_mode(
    channels: list[dict[str, Any]],
) -> list[tuple[str, int]]:
    """Extract channel numbers for position mode dashboards.

    Returns ("", channel_number) tuples so downstream functions
    keep the same signature.  The empty type string signals position
    mode to label/pattern formatters.
    """
    result: list[tuple[str, int]] = []
    for idx, ch in enumerate(channels):
        ch_num = ch.get("channel_number", idx + 1)
        lock_status = ch.get("lock_status")
        # Missing lock_status is a supported Core condition (some modems,
        # e.g. hitron/coda56, don't report it) and must be treated as
        # locked per CHANNEL_IDENTIFICATION_SPEC §6.
        if lock_status is None or lock_status == "locked":
            result.append(("", ch_num))
    return sorted(result, key=lambda x: x[1])


def _get_channel_info(
    modem_data: dict[str, Any],
    identity_mode: ChannelIdentity,
) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Extract channel info for both directions based on identity mode."""
    if identity_mode == ChannelIdentity.NUMBER:
        ds = _get_channel_info_number_mode(modem_data.get("downstream", []))
        us = _get_channel_info_number_mode(modem_data.get("upstream", []))
    else:
        ds = _get_channel_info_id_mode(modem_data.get("downstream", []), "qam")
        us = _get_channel_info_id_mode(modem_data.get("upstream", []), "atdma")
    return ds, us


def _group_by_type(
    channel_info: list[tuple[str, int]],
) -> dict[str, list[tuple[str, int]]]:
    """Group channel info tuples by channel type."""
    grouped: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for ch_type, ch_id in channel_info:
        grouped[ch_type].append((ch_type, ch_id))
    return dict(grouped)


def _unique_types(channel_info: list[tuple[str, int]]) -> set[str]:
    """Get unique channel types from channel info."""
    return {ch_type for ch_type, _ in channel_info}


# ------------------------------------------------------------------
# Card builders (Lovelace card configs as dicts)
# ------------------------------------------------------------------

# Default fields left off the generated status card. Empty since the
# identity strings (hardware_version, model_name) stopped minting
# sensors entirely (DISPLAY_ONLY_SYSTEM_INFO_FIELDS); the option
# remains for users to drop rows, including the explicit
# docsis_status row below.
STATUS_CARD_DEFAULT_EXCLUDE: tuple[str, ...] = ()


# Graph titles; the channel ones carry a {type} placeholder.
_TITLE_KEYS = (
    "ds_power",
    "ds_snr",
    "ds_freq",
    "us_power",
    "us_freq",
    "corrected",
    "uncorrected",
    "corrected_rate",
    "uncorrected_rate",
)

# The card's strings are ``common.card_*`` in strings.json, keyed here
# without that prefix (docs/TRANSLATION_GUIDE.md § Translating the Card's
# Layout).
CardText = Mapping[str, str]
_CARD_TEXT_PREFIX = f"component.{DOMAIN}.common.card_"


async def async_card_text(hass: HomeAssistant, language: str) -> dict[str, str]:
    """The card's strings in *language*, English where a key is untranslated."""
    translations = await async_get_translations(hass, language, "common", [DOMAIN])
    return {
        key.removeprefix(_CARD_TEXT_PREFIX): value
        for key, value in translations.items()
        if key.startswith(_CARD_TEXT_PREFIX)
    }


def _get_dashboard_titles(text: CardText, short_titles: bool) -> dict[str, str]:
    """Get dashboard card titles based on user preference."""
    suffix = "_short" if short_titles else ""
    return {key: text[f"title_{key}{suffix}"] for key in _TITLE_KEYS}


def _format_title_with_type(title: str, channel_type: str | None) -> str:
    """Fill a title's {type} with the channel type, or drop it.

    For single-type directions, puts the type in the title so labels
    can omit it (e.g., "Downstream QAM Power Levels (dBmV)").
    """
    filled = title.format(type=channel_type.upper() if channel_type else "")
    # An empty type leaves a doubled space wherever a language put it.
    return " ".join(filled.split())


def _format_channel_label(
    text: CardText,
    ch_type: str,
    ch_id: int,
    label_format: str,
) -> str:
    """Format a channel label for the dashboard.

    Args:
        text: The card's strings.
        ch_type: Channel type (e.g., "qam", "ofdm").
            Empty string for position mode.
        ch_id: Channel ID or channel number.
        label_format: One of "full", "id_only", "type_id".
    """
    channel = text["channel"].format(channel=ch_id)
    # Position mode has no type to show; id_only leaves it out.
    if not ch_type or label_format == "id_only":
        return channel
    if label_format == "type_id":
        return f"{ch_type.upper()} {ch_id}"
    return f"{ch_type.upper()} {channel}"


def _status_row(resolver: _EntityResolver, text: CardText, status_id: str | None) -> list[dict[str, Any]]:
    """The Status row, with a refresh tap target when that button resolves."""
    if status_id is None:
        return []
    row: dict[str, Any] = {"entity": status_id, "name": text["row_status"]}
    refresh_id = resolver.button("update_data_button")
    # Without the tap target the row still works, minus the refresh shortcut.
    if refresh_id is not None:
        row["tap_action"] = {
            "action": "call-service",
            "service": "button.press",
            "target": {"entity_id": refresh_id},
        }
    return [row]


def _passthrough_rows(
    resolver: _EntityResolver,
    system_info: dict[str, Any],
    exclude_fields: frozenset[str],
) -> list[dict[str, Any]]:
    """Rows for system_info fields with no dedicated sensor class (tier 2/3)."""
    rows: list[dict[str, Any]] = []
    for field in sorted(system_info):
        if (
            field in CONSUMED_SYSTEM_INFO_FIELDS  # includes docsis_status (attribute row above)
            or field in DISPLAY_ONLY_SYSTEM_INFO_FIELDS
            or field in exclude_fields
        ):
            continue
        _append_row(rows, resolver.sensor(field), name=field.replace("_", " ").title())
    return rows


def _build_status_card(
    resolver: _EntityResolver,
    text: CardText,
    system_info: dict[str, Any],
    *,
    has_icmp: bool,
    has_head: bool,
    exclude_fields: frozenset[str] | None = None,
) -> dict[str, Any] | None:
    """Build the status entities card, or None when no row resolves.

    ``system_info`` decides which entities belong, mirroring sensor.py's
    gating; the resolver decides what they are called.
    """
    if exclude_fields is None:
        exclude_fields = frozenset(STATUS_CARD_DEFAULT_EXCLUDE)
    status_id = resolver.sensor("status")
    rows: list[dict[str, Any]] = list(_status_row(resolver, text, status_id))
    if has_icmp:
        _append_row(rows, resolver.sensor("ping_latency"), name="Ping")
    _append_row(rows, resolver.sensor("tcp_latency"), name="TCP", icon="mdi:transit-connection-variant")
    if has_head:
        _append_row(rows, resolver.sensor("http_latency"), name="HTTP", icon="mdi:speedometer")
    # DOCSIS status renders as an `attribute` row off the Status sensor
    # (the standalone sensor was retired, #178) at its historical
    # position (the pre-beta.12 "Modem Status" spot). The row shows the
    # raw value (e.g. `operational`); prettifying needs a template card.
    if "docsis_status" in system_info and "docsis_status" not in exclude_fields and status_id is not None:
        rows.append(
            {"type": "attribute", "entity": status_id, "attribute": "docsis_status", "name": text["row_docsis_status"]}
        )
    if "software_version" in system_info:
        _append_row(rows, resolver.sensor("software_version"), name=text["row_software_version"])
    # Uptime is a display-time calculation, not a sensor (#178): both
    # rows render Last Boot Time — relative ("5 days ago") for uptime,
    # absolute for the boot instant. Gate mirrors sensor.py's Last
    # Boot Time creation gate.
    if "system_uptime" in system_info or "total_corrected" in system_info or "total_uncorrected" in system_info:
        boot_id = resolver.sensor("last_boot_time")
        _append_row(rows, boot_id, name=text["row_uptime"], format="relative")
        _append_row(rows, boot_id, name=text["row_last_boot"], format="datetime")
    _append_row(rows, resolver.sensor("downstream_channel_count"), name=text["row_downstream_channel_count"])
    _append_row(rows, resolver.sensor("upstream_channel_count"), name=text["row_upstream_channel_count"])
    # Error totals only — the rate sensors exist as HA entities but
    # are intentionally omitted from the status entities row. Rates
    # are point-in-time MEASUREMENT values that jitter poll-to-poll;
    # the summary row is for stable identity/state, the rate trend
    # belongs in a history graph (see include_error_rates).
    if "total_corrected" in system_info:
        _append_row(rows, resolver.sensor("total_corrected"), name=text["row_total_corrected"])
        _append_row(rows, resolver.sensor("total_uncorrected"), name=text["row_total_uncorrected"])
    rows.extend(_passthrough_rows(resolver, system_info, exclude_fields))
    # Drop the card rather than emit an empty shell, as the graphs do.
    if not rows:
        return None
    return {
        "type": "entities",
        "title": text["title_status"],
        "entities": rows,
        "show_header_toggle": False,
        "state_color": False,
    }


def _build_restart_button_card(resolver: _EntityResolver, text: CardText) -> dict[str, Any] | None:
    """Build the standalone restart button card, or None without a restart button.

    A dedicated `button` card is used instead of an entities-row so the
    confirmation dialog reliably guards every tap. In an entities card,
    clicking the button widget bypasses the row's tap_action.
    """
    restart_id = resolver.button("restart_button")
    if restart_id is None:
        return None
    return {
        "type": "button",
        "entity": restart_id,
        "name": text["restart_name"],
        "icon": "mdi:restart",
        "show_state": False,
        "tap_action": {
            "action": "call-service",
            "service": "button.press",
            "target": {"entity_id": restart_id},
            "confirmation": {"text": text["restart_confirmation"]},
        },
    }


def _build_channel_graph(
    resolver: _EntityResolver,
    text: CardText,
    title: str,
    hours: int,
    channel_info: list[tuple[str, int]],
    unique_pattern: str,
    channel_label: str,
) -> dict[str, Any] | None:
    """Build a channel history graph card, or None when no channel resolves.

    *unique_pattern* is a unique ID suffix template, not an entity ID.
    """
    rows: list[dict[str, Any]] = []
    for ch_type, ch_id in channel_info:
        entity_id = resolver.sensor(unique_pattern.format(ch_type=ch_type, ch_id=ch_id))
        _append_row(rows, entity_id, name=_format_channel_label(text, ch_type, ch_id, channel_label))
    return _history_graph(title, hours, rows)


def _single_entity_graph(entity_id: str | None, title: str, hours: int, label: str) -> dict[str, Any] | None:
    """A one-entity history graph, or None when the entity does not resolve."""
    rows: list[dict[str, Any]] = []
    _append_row(rows, entity_id, name=label)
    return _history_graph(title, hours, rows)


def _history_graph(title: str, hours: int, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A history-graph card over *rows*, or None when there are none."""
    if not rows:
        return None
    return {"type": "history-graph", "title": title, "hours_to_show": hours, "entities": rows}


def _build_error_graphs(
    resolver: _EntityResolver,
    text: CardText,
    titles: dict[str, str],
    *,
    include_rates: bool = False,
) -> list[dict[str, Any]]:
    """Build the error history graph cards.

    Count graphs are always emitted (caller gates this function on
    ``total_corrected`` presence). Rate graphs are opt-in via
    ``include_rates`` — rates are MEASUREMENT values that jitter
    poll-to-poll, so they're off by default; users who want a rate
    trend over time enable ``include_error_rates`` on the service call.
    """
    graphs = [
        _single_entity_graph(
            resolver.sensor("total_corrected"), titles["corrected"], 168, text["label_corrected_count"]
        ),
        _single_entity_graph(
            resolver.sensor("total_uncorrected"), titles["uncorrected"], 168, text["label_uncorrected_count"]
        ),
    ]
    if include_rates:
        graphs.extend(
            [
                _single_entity_graph(
                    resolver.sensor("rate_corrected"), titles["corrected_rate"], 168, text["label_corrected_rate"]
                ),
                _single_entity_graph(
                    resolver.sensor("rate_uncorrected"),
                    titles["uncorrected_rate"],
                    168,
                    text["label_uncorrected_rate"],
                ),
            ]
        )
    return [graph for graph in graphs if graph is not None]


def _has_channel_error_counters(modem_data: dict[str, Any]) -> bool:
    """Whether any downstream channel carries a corrected or uncorrected counter."""
    return any("corrected" in ch or "uncorrected" in ch for ch in modem_data.get("downstream", []))


def _build_no_error_total_card(text: CardText) -> dict[str, Any]:
    """Markdown card standing in for the error graphs when the modem has no total."""
    # The note holds for every catalog entry without an aggregate; it says
    # nothing about why a given modem lacks one, since that cause is not
    # established (#194).
    return {"type": "markdown", "title": text["title_error_totals"], "content": text["no_error_total"]}


def _build_latency_graph(
    resolver: _EntityResolver,
    text: CardText,
    *,
    has_icmp: bool,
    has_head: bool,
) -> dict[str, Any] | None:
    """Build the latency history graph, or None when no latency entity resolves.

    Always graphs TCP latency (the L4 reachability signal). Adds Ping
    and HTTP HEAD lines only when those entities exist for this modem.
    """
    rows: list[dict[str, Any]] = []
    if has_icmp:
        _append_row(rows, resolver.sensor("ping_latency"), name="Ping")
    _append_row(rows, resolver.sensor("tcp_latency"), name="TCP")
    if has_head:
        _append_row(rows, resolver.sensor("http_latency"), name="HTTP")
    return _history_graph(text["title_latency"], 6, rows)


def _add_channel_graphs(
    cards: list[dict[str, Any]],
    resolver: _EntityResolver,
    text: CardText,
    channel_info: list[tuple[str, int]],
    base_title: str,
    unique_pattern: str,
    graph_hours: int,
    channel_label: str,
    channel_grouping: str,
) -> None:
    """Add channel graph cards based on grouping preference.

    Modifies *cards* in place.
    """
    if not channel_info:
        return

    types = _unique_types(channel_info)
    is_single_type = len(types) == 1

    if channel_grouping == "by_type":
        grouped = _group_by_type(channel_info)
        for ch_type in sorted(grouped):
            channels = grouped[ch_type]
            title = _format_title_with_type(base_title, ch_type)
            effective_label = "id_only" if channel_label == "auto" else channel_label
            _append_card(
                cards,
                _build_channel_graph(
                    resolver,
                    text,
                    title,
                    graph_hours,
                    channels,
                    unique_pattern,
                    effective_label,
                ),
            )
    else:
        if is_single_type:
            single_type = next(iter(types))
            title = _format_title_with_type(base_title, single_type)
            effective_label = "id_only" if channel_label == "auto" else channel_label
        else:
            title = _format_title_with_type(base_title, None)
            effective_label = "full" if channel_label == "auto" else channel_label
        _append_card(
            cards,
            _build_channel_graph(
                resolver,
                text,
                title,
                graph_hours,
                channel_info,
                unique_pattern,
                effective_label,
            ),
        )


def _build_channel_graph_defs(
    identity_mode: ChannelIdentity,
    downstream_info: list[tuple[str, int]],
    upstream_info: list[tuple[str, int]],
) -> list[tuple[str, list[tuple[str, int]], str, str]]:
    """Build the channel graph definitions for the dashboard.

    Returns (opt_key, channel_info, title_key, unique_pattern) tuples,
    the pattern being a ChannelSensor unique ID suffix.
    """
    if identity_mode == ChannelIdentity.NUMBER:
        ds = "ds_ch_{ch_id}"
        us = "us_ch_{ch_id}"
    else:
        ds = "ds_{ch_type}_ch_{ch_id}"
        us = "us_{ch_type}_ch_{ch_id}"
    # fmt: off
    return [
        ("ds_power", downstream_info, "ds_power", f"{ds}_power"),
        ("ds_snr",   downstream_info, "ds_snr",   f"{ds}_snr"),
        ("ds_freq",  downstream_info, "ds_freq",  f"{ds}_frequency"),
        ("us_power", upstream_info,   "us_power", f"{us}_power"),
        ("us_freq",  upstream_info,   "us_freq",  f"{us}_frequency"),
    ]
    # fmt: on


# ------------------------------------------------------------------
# Dashboard handler factory
# ------------------------------------------------------------------


def _resolve_dashboard_target(
    hass: HomeAssistant, device_id: str | None
) -> tuple[CableModemConfigEntry, dict[str, Any] | None]:
    """Resolve the config entry and, when the last poll succeeded, its modem data."""
    entry = _resolve_config_entry_for_device(hass, device_id) if device_id else _find_loaded_entry(hass)
    if entry is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_modem_configured")

    snapshot = entry.runtime_data.data_coordinator.data
    return entry, (snapshot.modem_data if snapshot is not None else None)


# Unique ID suffixes of every sensor that is not a pass-through system_info
# field. A guard test builds the real sensors and fails if this list drifts.
_FIXED_SENSOR_SUFFIXES = frozenset(
    {
        "status",
        "info",
        "downstream_channel_count",
        "upstream_channel_count",
        "total_corrected",
        "total_uncorrected",
        "rate_corrected",
        "rate_uncorrected",
        "total_downstream_bytes",
        "software_version",
        "last_boot_time",
        "ping_latency",
        "tcp_latency",
        "http_latency",
    }
)
_CHANNEL_SENSOR_SUFFIX = re.compile(r"^(ds|us)_")


def _passthrough_fields_from_registry(hass: HomeAssistant, entry: CableModemConfigEntry) -> list[str]:
    """Pass-through system_info fields, from registered sensors that are neither fixed nor per-channel."""
    prefix = f"{entry.entry_id}_cable_modem_"
    fields: list[str] = []
    for record in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if record.domain != "sensor" or not record.unique_id.startswith(prefix):
            continue
        suffix = record.unique_id[len(prefix) :]
        if suffix not in _FIXED_SENSOR_SUFFIXES and not _CHANNEL_SENSOR_SUFFIX.match(suffix):
            fields.append(suffix)
    return sorted(fields)


def _system_info_from_registry(
    hass: HomeAssistant, entry: CableModemConfigEntry, resolver: _EntityResolver
) -> dict[str, None]:
    """The system_info fields the status card shows, rebuilt from registered sensors.

    sensor.py creates each of these only when the modem reported the field,
    so a registered sensor means the field exists. DOCSIS Status is an
    attribute of the Status sensor, which always carries it.
    """
    fields: dict[str, None] = {"docsis_status": None}
    if resolver.sensor("software_version") is not None:
        fields["software_version"] = None
    if resolver.sensor("last_boot_time") is not None:
        fields["system_uptime"] = None
    for name in ("total_corrected", "total_uncorrected"):
        if resolver.sensor(name) is not None:
            fields[name] = None
    for name in _passthrough_fields_from_registry(hass, entry):
        fields[name] = None
    return fields


def _channel_info_from_registry(
    hass: HomeAssistant,
    entry: CableModemConfigEntry,
    identity_mode: ChannelIdentity,
) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Channel info for both directions from the registered Power sensors.

    Used when the modem has no live data: channel entities outlive a failed
    poll, so the layout does not depend on the modem being online.
    """
    prefix = re.escape(f"{entry.entry_id}_cable_modem_")
    if identity_mode == ChannelIdentity.NUMBER:
        pattern = re.compile(rf"^{prefix}(ds|us)_ch_(\d+)_power$")
    else:
        pattern = re.compile(rf"^{prefix}(ds|us)_([a-z0-9]+)_ch_(\d+)_power$")
    downstream: list[tuple[str, int]] = []
    upstream: list[tuple[str, int]] = []
    for record in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        match = pattern.match(record.unique_id)
        if match is None:
            continue
        direction, *rest = match.groups()
        pair = ("" if identity_mode == ChannelIdentity.NUMBER else rest[0], int(rest[-1]))
        (downstream if direction == "ds" else upstream).append(pair)
    return sorted(downstream), sorted(upstream)


def build_card_config(hass: HomeAssistant, options: Mapping[str, Any], text: CardText) -> dict[str, Any]:
    """Build the Cable Modem Lovelace card (a vertical-stack dict) for one modem."""
    entry, modem_data = _resolve_dashboard_target(hass, options.get("device_id"))

    resolver = _EntityResolver(hass, entry)
    has_icmp = bool(entry.data.get(CONF_SUPPORTS_ICMP, False))
    has_head = bool(entry.data.get(CONF_SUPPORTS_HEAD, False))
    has_restart = entry.runtime_data.orchestrator.supports_restart
    system_info: dict[str, Any] = (
        modem_data.get("system_info", {})
        if modem_data is not None
        else _system_info_from_registry(hass, entry, resolver)
    )

    opts = {
        "ds_power": options.get("include_downstream_power", True),
        "ds_snr": options.get("include_downstream_snr", True),
        "ds_freq": options.get("include_downstream_frequency", True),
        "us_power": options.get("include_upstream_power", True),
        "us_freq": options.get("include_upstream_frequency", True),
        "errors": options.get("include_errors", True),
        "error_rates": options.get("include_error_rates", False),
        "latency": options.get("include_latency", True),
        "status": options.get("include_status_card", True),
    }
    graph_hours = options.get("graph_hours", 24)
    short_titles = options.get("short_titles", True)
    titles = _get_dashboard_titles(text, short_titles)
    channel_label = options.get("channel_label", "auto")
    channel_grouping = options.get("channel_grouping", "by_direction")

    identity_mode = ChannelIdentity(entry.data.get(CONF_CHANNEL_IDENTITY, ChannelIdentity.ID))
    if modem_data is not None:
        downstream_info, upstream_info = _get_channel_info(modem_data, identity_mode)
    else:
        downstream_info, upstream_info = _channel_info_from_registry(hass, entry, identity_mode)

    cards: list[dict[str, Any]] = []
    # The no-total note is not an entity; it must not mask an empty result.
    note_added = False

    if opts["status"]:
        _append_card(
            cards,
            _build_status_card(
                resolver,
                text,
                system_info,
                has_icmp=has_icmp,
                has_head=has_head,
                exclude_fields=frozenset(options.get("status_card_exclude", STATUS_CARD_DEFAULT_EXCLUDE)),
            ),
        )

    if has_restart:
        _append_card(cards, _build_restart_button_card(resolver, text))

    channel_graphs = _build_channel_graph_defs(
        identity_mode,
        downstream_info,
        upstream_info,
    )

    for opt_key, ch_info, title_key, unique_pattern in channel_graphs:
        if opts[opt_key]:
            _add_channel_graphs(
                cards,
                resolver,
                text,
                ch_info,
                titles[title_key],
                unique_pattern,
                graph_hours,
                channel_label,
                channel_grouping,
            )

    if opts["errors"] and "total_corrected" in system_info:
        cards.extend(
            _build_error_graphs(
                resolver,
                text,
                titles,
                include_rates=opts["error_rates"],
            )
        )
    elif opts["errors"] and modem_data is not None and _has_channel_error_counters(modem_data):
        # Errors were requested but no graph can be drawn; say why in
        # the dashboard, where the user looks, and in the log.
        cards.append(_build_no_error_total_card(text))
        note_added = True
        _LOGGER.info("Dashboard error graphs omitted: the catalog entry declares no error total")

    if opts["latency"]:
        _append_card(
            cards,
            _build_latency_graph(
                resolver,
                text,
                has_icmp=has_icmp,
                has_head=has_head,
            ),
        )

    if len(cards) == int(note_added):
        # An empty cards: list is invalid Lovelace and explains nothing.
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_entities")

    _LOGGER.debug(
        "Built Cable Modem card: %d DS channels, %d US channels, prefix=%s",
        len(downstream_info),
        len(upstream_info),
        _get_entity_prefix(entry, resolver),
    )
    return {"type": "vertical-stack", "cards": cards}


def card_watch_entities(hass: HomeAssistant, options: Mapping[str, Any]) -> list[str]:
    """Entity IDs whose state changes mean the card's layout is stale (status and channel counts)."""
    entry, _ = _resolve_dashboard_target(hass, options.get("device_id"))
    resolver = _EntityResolver(hass, entry)
    # Status exists from the first poll, so a modem that was offline at start still triggers a refresh.
    ids = (
        resolver.sensor("status"),
        resolver.sensor("downstream_channel_count"),
        resolver.sensor("upstream_channel_count"),
    )
    return [entity_id for entity_id in ids if entity_id is not None]


class _IndentedDumper(yaml.SafeDumper):
    """SafeDumper that indents list items under their key, as HA's editor shows them."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        return super().increase_indent(flow, False)


def _card_to_yaml(card: dict[str, Any], text: CardText) -> str:
    """Serialise a card dict as the commented YAML the user pastes."""
    header = f"# {text['yaml_title']}\n# {text['yaml_paste']}\n"
    return header + yaml.dump(
        card, Dumper=_IndentedDumper, sort_keys=False, default_flow_style=False, allow_unicode=True
    )


def create_generate_dashboard_card_handler(
    hass: HomeAssistant,
) -> Any:
    """Create the generate_dashboard_card service handler."""

    async def handle_generate_dashboard_card(call: ServiceCall) -> dict[str, Any]:
        """Handle the generate_dashboard_card service call."""
        # A response has no viewer, so it follows the server's language.
        text = await async_card_text(hass, hass.config.language)
        card = build_card_config(hass, call.data, text)
        return {"yaml": _card_to_yaml(card, text)}

    return handle_generate_dashboard_card


# ------------------------------------------------------------------
# Channel identity conversion
# ------------------------------------------------------------------


def _build_channel_lookup(
    modem_data: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    """Build direction → channel list lookup from modem data."""
    return {
        "ds": modem_data.get("downstream", []),
        "us": modem_data.get("upstream", []),
    }


# Statistic ID patterns per mode (entity_id format):
#   ID mode:       sensor.{prefix}_{ds|us}_{type}_ch_{id}_{metric}
#   Position mode: sensor.{prefix}_{ds|us}_ch_{num}_{metric}
_ID_MODE_STAT_ID = re.compile(r"^sensor\.(\w+)_(ds|us)_(\w+)_ch_(\d+)_(\w+)$")
_NUMBER_MODE_STAT_ID = re.compile(r"^sensor\.(\w+)_(ds|us)_ch_(\d+)_(\w+)$")


def _plan_stat_renames_to_number(
    stat_ids: list[str],
    channels: dict[str, list[dict[str, Any]]],
    prefix: str,
) -> list[tuple[str, str]]:
    """Plan statistic renames from id-mode to number-mode entity_ids."""
    lookup: dict[tuple[str, str, int], int] = {}
    for direction, ch_list in channels.items():
        for ch in ch_list:
            ch_type = ch.get("channel_type")
            ch_id = ch.get("channel_id")
            ch_num = ch.get("channel_number")
            if ch_type is not None and ch_id is not None and ch_num is not None:
                lookup[(direction, ch_type, ch_id)] = ch_num

    renames: list[tuple[str, str]] = []
    for stat_id in stat_ids:
        match = _ID_MODE_STAT_ID.match(stat_id)
        if not match:
            continue
        stat_prefix, direction, ch_type, ch_id_str, metric = match.groups()
        if stat_prefix != prefix:
            continue
        ch_num = lookup.get((direction, ch_type, int(ch_id_str)))
        if ch_num is None:
            continue
        new_id = f"sensor.{prefix}_{direction}_ch_{ch_num}_{metric}"
        renames.append((stat_id, new_id))
    return renames


def _plan_stat_renames_to_id(
    stat_ids: list[str],
    channels: dict[str, list[dict[str, Any]]],
    prefix: str,
) -> list[tuple[str, str]]:
    """Plan statistic renames from number-mode to id-mode entity_ids."""
    lookup: dict[tuple[str, int], tuple[str, int]] = {}
    for direction, ch_list in channels.items():
        for ch in ch_list:
            ch_type = ch.get("channel_type")
            ch_id = ch.get("channel_id")
            ch_num = ch.get("channel_number")
            if ch_type is not None and ch_id is not None and ch_num is not None:
                lookup[(direction, ch_num)] = (ch_type, ch_id)

    renames: list[tuple[str, str]] = []
    for stat_id in stat_ids:
        match = _NUMBER_MODE_STAT_ID.match(stat_id)
        if not match:
            continue
        stat_prefix, direction, ch_num_str, metric = match.groups()
        if stat_prefix != prefix:
            continue
        key = lookup.get((direction, int(ch_num_str)))
        if key is None:
            continue
        ch_type, ch_id = key
        new_id = f"sensor.{prefix}_{direction}_{ch_type}_ch_{ch_id}_{metric}"
        renames.append((stat_id, new_id))
    return renames


def _migrate_statistics(
    hass: HomeAssistant,
    stat_renames: list[tuple[str, str]],
) -> int:
    """Migrate recorder statistics from old entity_ids to new.

    Uses the recorder's task queue directly — no entity registry
    events, no race with running entities.  Both clear and rename
    tasks go through queue_task FIFO, so the clear for each target
    completes before the rename attempts to use that statistic_id.
    """
    from homeassistant.helpers.recorder import get_instance

    recorder = get_instance(hass)

    # Queue clear + rename pairs.  FIFO ordering guarantees the
    # clear runs before the rename for each target statistic_id.
    for old_stat_id, new_stat_id in stat_renames:
        recorder.async_clear_statistics([new_stat_id])
        recorder.async_update_statistics_metadata(
            old_stat_id,
            new_statistic_id=new_stat_id,
        )

    return len(stat_renames)


def create_convert_channel_identity_handler(
    hass: HomeAssistant,
) -> Any:
    """Create the convert_channel_identity service handler."""

    async def handle_convert(call: ServiceCall) -> dict[str, Any]:
        """Migrate recorder history to match the current channel mode.

        Searches recorder statistics for entries that use the opposite
        naming pattern (e.g. from a previous install).  Renames them
        to the current mode so historical data is preserved.
        """
        device_id = call.data.get("device_id")
        if device_id:
            entry = _resolve_config_entry_for_device(hass, device_id)
        else:
            entry = _find_loaded_entry(hass)
        if entry is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_modem_configured")

        target_mode = ChannelIdentity(entry.data.get(CONF_CHANNEL_IDENTITY, ChannelIdentity.ID))

        snapshot = entry.runtime_data.data_coordinator.data
        if snapshot is None or snapshot.modem_data is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_modem_data")

        channels = _build_channel_lookup(snapshot.modem_data)
        prefix = _get_entity_prefix(entry, _EntityResolver(hass, entry))

        # Query recorder for all statistic IDs.
        from homeassistant.components.recorder.statistics import async_list_statistic_ids

        all_stats = await async_list_statistic_ids(hass)
        all_stat_ids = [s["statistic_id"] for s in all_stats]

        # Plan renames from opposite-mode stats to current mode.
        if target_mode == ChannelIdentity.NUMBER:
            stat_renames = _plan_stat_renames_to_number(all_stat_ids, channels, prefix)
        else:
            stat_renames = _plan_stat_renames_to_id(all_stat_ids, channels, prefix)

        if not stat_renames:
            return {
                "info": f"No statistics to migrate — already in {target_mode.value} mode",
                "renamed": 0,
            }

        migrated = _migrate_statistics(hass, stat_renames)
        model = entry.runtime_data.modem_identity.model
        _LOGGER.info(
            "Migrated statistics to %s mode [%s]: %d statistics renamed",
            target_mode.value,
            model,
            migrated,
        )

        # Reload so sensors pick up the migrated statistics.
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        return {"renamed": migrated, "mode": target_mode.value}

    return handle_convert


# Seconds one recorder batch may take before the purge stops and reports
# how far it got.
_CLEAR_BATCH_TIMEOUT_S = 30


async def _clear_statistic_batch(hass: HomeAssistant, ids: list[str]) -> None:
    """Clear one batch of statistic IDs via the recorder and wait for completion."""
    batch_done = asyncio.Event()

    def _on_done() -> None:
        hass.loop.call_soon_threadsafe(batch_done.set)

    get_instance(hass).async_clear_statistics(ids, on_done=_on_done)
    async with asyncio.timeout(_CLEAR_BATCH_TIMEOUT_S):
        await batch_done.wait()


async def _purge_statistic_ids(hass: HomeAssistant, statistic_ids: list[str]) -> tuple[int, bool]:
    """Purge statistic IDs in batches of 100; return (IDs actually gone, whether every batch finished)."""
    from homeassistant.components.recorder.statistics import async_list_statistic_ids

    batch_size = 100
    finished = True
    for i in range(0, len(statistic_ids), batch_size):
        try:
            await _clear_statistic_batch(hass, statistic_ids[i : i + batch_size])
        except TimeoutError:
            finished = False
            break
    # The recorder reports nothing back, so count what is actually gone.
    remaining = {s["statistic_id"] for s in await async_list_statistic_ids(hass)}
    return len(set(statistic_ids) - remaining), finished


def create_orphaned_statistics_handler(
    hass: HomeAssistant,
) -> Any:
    """Create the orphaned_statistics service handler."""

    async def handle_orphaned_statistics(call: ServiceCall) -> dict[str, Any]:
        """Find recorder statistics with no registered entity for this modem.

        Returns a YAML snippet for review, or purges directly when execute=True.
        """
        device_id = call.data.get("device_id")
        if device_id:
            entry = _resolve_config_entry_for_device(hass, device_id)
        else:
            entry = _find_loaded_entry(hass)
        if entry is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_modem_configured")

        prefix = _get_entity_prefix(entry, _EntityResolver(hass, entry))

        from homeassistant.components.recorder.statistics import async_list_statistic_ids
        from homeassistant.helpers import entity_registry as er

        all_stats = await async_list_statistic_ids(hass)
        our_stat_ids = {s["statistic_id"] for s in all_stats if s["statistic_id"].startswith(f"sensor.{prefix}_")}

        if not our_stat_ids:
            return {
                "yaml": f"# No statistics found for modem prefix '{prefix}'.",
                "count": 0,
            }

        registry = er.async_get(hass)
        # The prefix matches by name only: a second modem's entities and
        # any other integration's entity named under `sensor.cable_modem_`
        # match too (ENTITY_MODEL_SPEC § Entity Prefix). An ID is orphaned
        # only when no entity of any integration owns it: no registry entry
        # and no current state (a YAML entity without a unique_id has a
        # state but no registry entry).
        orphaned = sorted(
            stat_id
            for stat_id in our_stat_ids
            if registry.async_get(stat_id) is None and hass.states.get(stat_id) is None
        )

        if not orphaned:
            return {
                "yaml": (
                    f"# No orphaned statistics found for modem prefix '{prefix}'.\n"
                    f"# All {len(our_stat_ids)} statistics have an entity."
                ),
                "count": 0,
            }

        execute = call.data.get("execute", False)
        total = len(orphaned)

        if execute:
            cleared, finished = await _purge_statistic_ids(hass, orphaned)
            _LOGGER.warning(
                "Cleared statistics for %d of %d orphaned IDs for prefix '%s'%s",
                cleared,
                total,
                prefix,
                "" if finished else " (stopped: recorder timed out)",
            )
            summary = f"# Cleared statistics for {cleared} of {total} orphaned IDs for modem prefix '{prefix}'."
            if not finished:
                summary += (
                    f"\n# The recorder did not finish a batch within {_CLEAR_BATCH_TIMEOUT_S}s, so the purge"
                    "\n# stopped. Run it again to clear the rest."
                )
            return {"yaml": summary, "count": cleared}

        _LOGGER.debug(
            "Orphaned statistics preview: %d found for prefix '%s'",
            total,
            prefix,
        )
        lines = [
            f"# Found {total} statistic ID(s) for modem prefix '{prefix}' with no entity.",
            "# No integration has an entity with these IDs. They were likely left",
            "# behind by a mode switch, channel rebonding (ID mode), or a prefix change.",
            "#",
            "# Purging clears their long-term statistics only. Recorded state history",
            "# is not touched; the recorder removes it on its own schedule.",
            "#",
            "# To purge all of them: call this service again with execute: true.",
            "# WARNING: execute: true is permanent and cannot be undone.",
            "#",
            "# Orphaned statistic IDs (not a runnable action):",
            "#",
        ]
        for stat_id in orphaned:
            lines.append(f"# {stat_id}")

        return {"yaml": "\n".join(lines), "count": total}

    return handle_orphaned_statistics
