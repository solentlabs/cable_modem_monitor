"""Tests for the services module — YAML builders, channel helpers, and service handlers.

Most functions are pure (no I/O), tested via table-driven patterns.
Service handler tests mock runtime_data and HA infrastructure.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
import yaml as yaml_lib
from homeassistant.exceptions import ServiceValidationError

from custom_components.cable_modem_monitor.const import CONF_ENTITY_PREFIX, DOMAIN, EntityPrefix
from custom_components.cable_modem_monitor.coordinator import (
    CableModemRuntimeData,
)
from custom_components.cable_modem_monitor.dev_tools import (
    _add_channel_graphs,
    _build_channel_graph,
    _build_channel_lookup,
    _build_error_graphs,
    _build_latency_graph,
    _build_restart_button_card,
    _build_status_card,
    _EntityResolver,
    _find_loaded_entry,
    _format_channel_label,
    _format_title_with_type,
    _get_channel_info_id_mode,
    _get_dashboard_titles,
    _get_entity_prefix,
    _group_by_type,
    _migrate_statistics,
    _plan_stat_renames_to_id,
    _plan_stat_renames_to_number,
    _resolve_config_entry_for_device,
    _unique_types,
    async_card_text,
    card_watch_entities,
    create_convert_channel_identity_handler,
    create_generate_dashboard_card_handler,
    create_orphaned_statistics_handler,
)
from custom_components.cable_modem_monitor.services import (
    SERVICE_GENERATE_DASHBOARD_CARD_SCHEMA,
    _find_loaded_entries,
    _resolve_target_entries,
    async_register_services,
    async_request_modem_refresh,
    create_request_health_check_handler,
    create_request_refresh_handler,
)


def _yaml_of(obj: Any) -> str:
    """Render a card dict (or list of cards) as YAML for substring checks."""
    return yaml_lib.safe_dump(obj, sort_keys=False)


_STRINGS = Path(__file__).parents[2] / "custom_components" / "cable_modem_monitor" / "strings.json"
# The card's English text, as async_card_text returns it for "en".
_TEXT: dict[str, str] = {
    key.removeprefix("card_"): value
    for key, value in json.loads(_STRINGS.read_text(encoding="utf-8"))["common"].items()
    if key.startswith("card_")
}


@pytest.fixture(autouse=True)
def _english_card_text():
    """The action handler loads the card text in English."""
    with patch(
        "custom_components.cable_modem_monitor.dev_tools.async_card_text",
        AsyncMock(return_value=_TEXT),
    ):
        yield


# -----------------------------------------------------------------------
# _get_channel_info
# -----------------------------------------------------------------------

# ┌──────────────────────────────┬──────────────┬─────────────────────────────┬────────────────────────────┐
# │ input channels               │ default_type │ expected output             │ description                │
# ├──────────────────────────────┼──────────────┼─────────────────────────────┼────────────────────────────┤
# │ typed + id                   │ "qam"        │ sorted by (type, id)        │ explicit channel_type+id   │
# │ no channel_type              │ "qam"        │ uses default_type           │ falls back to default      │
# │ string channel_id            │ "qam"        │ parsed to int               │ str→int conversion         │
# │ invalid string channel_id    │ "qam"        │ uses index+1 fallback       │ non-numeric fallback       │
# │ empty list                   │ "qam"        │ empty list                  │ no channels                │
# └──────────────────────────────┴──────────────┴─────────────────────────────┴────────────────────────────┘
#
# fmt: off
CHANNEL_INFO_CASES: list[tuple[list[dict[str, Any]], str, list[tuple[str, int]], str]] = [
    (
        [{"channel_type": "ofdm", "channel_id": 2}, {"channel_type": "qam", "channel_id": 1}],
        "qam",
        [("ofdm", 2), ("qam", 1)],
        "sorted_by_type_and_id",
    ),
    (
        [{"channel_id": 5}],
        "qam",
        [("qam", 5)],
        "default_type_used",
    ),
    (
        [{"channel_type": "qam", "channel_id": "3"}],
        "qam",
        [("qam", 3)],
        "string_id_parsed",
    ),
    (
        [{"channel_type": "qam", "channel_id": "abc"}],
        "qam",
        [("qam", 1)],
        "invalid_string_id_fallback",
    ),
    (
        [],
        "qam",
        [],
        "empty_list",
    ),
]
# fmt: on


@pytest.mark.parametrize(
    "channels,default_type,expected,desc",
    CHANNEL_INFO_CASES,
    ids=[c[3] for c in CHANNEL_INFO_CASES],
)
def test_get_channel_info(channels, default_type, expected, desc):
    """_get_channel_info_id_mode extracts and sorts channel tuples."""
    assert _get_channel_info_id_mode(channels, default_type) == expected


# -----------------------------------------------------------------------
# _group_by_type / _unique_types
# -----------------------------------------------------------------------


def test_group_by_type():
    """Channels grouped by type."""
    info = [("qam", 1), ("ofdm", 33), ("qam", 2)]
    grouped = _group_by_type(info)
    assert set(grouped.keys()) == {"qam", "ofdm"}
    assert grouped["qam"] == [("qam", 1), ("qam", 2)]
    assert grouped["ofdm"] == [("ofdm", 33)]


def test_unique_types():
    """Unique channel types extracted."""
    info = [("qam", 1), ("ofdm", 33), ("qam", 2)]
    assert _unique_types(info) == {"qam", "ofdm"}


# -----------------------------------------------------------------------
# _format_channel_label
# -----------------------------------------------------------------------

# fmt: off
LABEL_CASES = [
    ("qam", 1, "full",    "QAM Ch 1",  "full_format"),
    ("qam", 1, "id_only", "Ch 1",      "id_only_format"),
    ("qam", 1, "type_id", "QAM 1",     "type_id_format"),
]
# fmt: on


@pytest.mark.parametrize("ch_type,ch_id,fmt,expected,desc", LABEL_CASES, ids=[c[4] for c in LABEL_CASES])
def test_format_channel_label(ch_type: str, ch_id: int, fmt: str, expected: str, desc: str):
    """Channel labels formatted per style option."""
    assert _format_channel_label(_TEXT, ch_type, ch_id, fmt) == expected


# -----------------------------------------------------------------------
# _format_title_with_type
# -----------------------------------------------------------------------

# ┌─────────────────────────────────────────┬─────────┬──────────────────────────────────────┬────────────────────────┐
# │ title                                   │ type    │ expected                             │ description            │
# ├─────────────────────────────────────────┼─────────┼──────────────────────────────────────┼────────────────────────┤
# │ long downstream                         │ qam     │ type after the direction             │ long_ds                │
# │ short upstream                          │ atdma   │ type after the abbreviation          │ short_us               │
# │ long downstream                         │ none    │ placeholder and its space dropped    │ no_type                │
# │ type placed last, as a translation may  │ none    │ no space left before the unit        │ no_type_placed_last    │
# │ no placeholder                          │ qam     │ unchanged                            │ no_placeholder         │
# └─────────────────────────────────────────┴─────────┴──────────────────────────────────────┴────────────────────────┘
# fmt: off
TITLE_CASES = [
    ("Downstream {type} Power Levels (dBmV)", "qam",   "Downstream QAM Power Levels (dBmV)", "long_ds"),
    ("US {type} Power (dBmV)",                "atdma", "US ATDMA Power (dBmV)",              "short_us"),
    ("Downstream {type} Power Levels (dBmV)", None,    "Downstream Power Levels (dBmV)",     "no_type"),
    ("DS Power {type} (dBmV)",                None,    "DS Power (dBmV)",                    "no_type_placed_last"),
    ("Corrected Errors",                      "qam",   "Corrected Errors",                   "no_placeholder"),
]
# fmt: on


@pytest.mark.parametrize("title,ch_type,expected,desc", TITLE_CASES, ids=[c[3] for c in TITLE_CASES])
def test_format_title_with_type(title: str, ch_type: str | None, expected: str, desc: str):
    """Title formatting with channel type insertion."""
    assert _format_title_with_type(title, ch_type) == expected


# -----------------------------------------------------------------------
# _get_dashboard_titles
# -----------------------------------------------------------------------


def test_dashboard_titles_short():
    """Short titles use abbreviated prefixes."""
    titles = _get_dashboard_titles(_TEXT, short_titles=True)
    assert _format_title_with_type(titles["ds_power"], None) == "DS Power (dBmV)"
    assert _format_title_with_type(titles["us_power"], None) == "US Power (dBmV)"


def test_dashboard_titles_long():
    """Long titles use full direction names."""
    titles = _get_dashboard_titles(_TEXT, short_titles=False)
    assert _format_title_with_type(titles["ds_power"], None) == "Downstream Power Levels (dBmV)"
    assert _format_title_with_type(titles["us_power"], None) == "Upstream Power Levels (dBmV)"


@pytest.mark.parametrize("short_titles", [True, False], ids=["short", "long"])
def test_frequency_titles_carry_no_unit(short_titles: bool) -> None:
    """The axis shows Hz or MHz depending on the entity's display unit, so the title names none."""
    titles = _get_dashboard_titles(_TEXT, short_titles=short_titles)
    for key in ("ds_freq", "us_freq"):
        assert "Hz" not in titles[key]


# -----------------------------------------------------------------------
# Card builders
# -----------------------------------------------------------------------


def test_build_status_card_full():
    """Status card includes counts (stable summary values) and excludes rates.

    Rate sensors exist as HA entities but are intentionally omitted from
    the status entities row — point-in-time MEASUREMENT values jitter
    poll-to-poll and don't belong in a stable summary. The rate trend
    is available via the opt-in `include_error_rates` history graph.
    """
    system_info = {
        "software_version": "1.0",
        "system_uptime": "12345",
        "total_corrected": 100,
        "total_uncorrected": 0,
        "rate_corrected": 5.0,
        "rate_uncorrected": 0.0,
    }
    card = _build_status_card(
        _resolver_for(),
        _TEXT,
        system_info,
        has_icmp=True,
        has_head=True,
    )
    yaml = _yaml_of(card)
    assert "sensor.cable_modem_status" in yaml
    assert "sensor.cable_modem_ping_latency" in yaml
    assert "sensor.cable_modem_tcp_latency" in yaml
    assert "sensor.cable_modem_http_latency" in yaml
    assert "sensor.cable_modem_software_version" in yaml
    assert "sensor.cable_modem_system_uptime" not in yaml
    assert "sensor.cable_modem_last_boot_time" in yaml
    assert "format: relative" in yaml
    assert "sensor.cable_modem_total_corrected_errors" in yaml
    # Rates are intentionally NOT in the status entities row even when
    # the fields are present in system_info.
    assert "rate_corrected_errors" not in yaml
    assert "rate_uncorrected_errors" not in yaml
    # Restart lives in its own button card, not the status entities row.
    assert "restart_modem" not in yaml


def test_build_status_card_minimal():
    """Status card omits entities when modem data is sparse and HEAD unsupported."""
    system_info: dict[str, Any] = {}
    card = _build_status_card(
        _resolver_for(),
        _TEXT,
        system_info,
        has_icmp=False,
        has_head=False,
    )
    yaml = _yaml_of(card)
    assert "sensor.cable_modem_status" in yaml
    assert "sensor.cable_modem_tcp_latency" in yaml
    assert "ds_channel_count" in yaml
    assert "ping_latency" not in yaml
    assert "http_latency" not in yaml
    assert "software_version" not in yaml
    assert "system_uptime" not in yaml
    assert "last_boot_time" not in yaml
    assert "total_corrected_errors" not in yaml


def test_build_status_card_passthrough_fields():
    """Unknown system_info fields appear via the dynamic pass-through loop."""
    system_info = {
        "ds_power_status": "Good",
        "ds_snr_status": "Good",
        "us_power_status": "Good",
        "ds_partial_service": "No",
        # Consumed fields must not be duplicated by the loop.
        "software_version": "1.0",
        "total_corrected": 100,
        "total_uncorrected": 0,
        "rate_corrected": 5.0,
    }
    card = _build_status_card(_resolver_for(), _TEXT, system_info, has_icmp=False, has_head=False)
    yaml = _yaml_of(card)
    assert "sensor.cable_modem_ds_power_status" in yaml
    assert "sensor.cable_modem_ds_snr_status" in yaml
    assert "sensor.cable_modem_us_power_status" in yaml
    assert "sensor.cable_modem_ds_partial_service" in yaml
    # Consumed/explicit fields must not be duplicated.
    assert yaml.count("software_version") == 1
    assert "rate_corrected" not in yaml


# Fields that were previously routed through explicit helper functions but now
# reach the card via the generic passthrough loop.
#
# ┌──────────────────────────────┬───────────────────────────────────────────┐
# │ field                        │ expected entity-id substring              │
# └──────────────────────────────┴───────────────────────────────────────────┘
_PASSTHROUGH_FORMERLY_EXPLICIT_CASES = [
    # docsis_status is absent here: it moved back to an explicit row
    # (see test_status_card_default_exclusions).
    ("cpu_speed", {"cpu_speed": "1GHz"}, "sensor.modem_cpu_speed"),
    ("memory_total", {"memory_total": 1024}, "sensor.modem_memory_total"),
    ("memory_free", {"memory_free": 512}, "sensor.modem_memory_free"),
    ("provisioned_speed_down", {"provisioned_speed_down": "1Gbps"}, "sensor.modem_provisioned_speed_down"),
    ("provisioned_speed_up", {"provisioned_speed_up": "100Mbps"}, "sensor.modem_provisioned_speed_up"),
    ("provisioned_burst_down", {"provisioned_burst_down": "x"}, "sensor.modem_provisioned_burst_down"),
    ("provisioned_burst_up", {"provisioned_burst_up": "x"}, "sensor.modem_provisioned_burst_up"),
]


@pytest.mark.parametrize(
    "system_info,expected_entity",
    [(c[1], c[2]) for c in _PASSTHROUGH_FORMERLY_EXPLICIT_CASES],
    ids=[c[0] for c in _PASSTHROUGH_FORMERLY_EXPLICIT_CASES],
)
def test_passthrough_formerly_explicit_fields(system_info: dict[str, Any], expected_entity: str) -> None:
    """Fields that were once explicitly placed now flow through the passthrough loop.

    Exclusion is disabled here — this test asserts loop reach, not the
    default exclusion policy (covered below).
    """
    card = _build_status_card(
        _resolver_for("modem"), _TEXT, system_info, has_icmp=False, has_head=False, exclude_fields=frozenset()
    )
    assert expected_entity in _yaml_of(card)


def test_status_card_display_only_fields_never_appear():
    """Display-only fields (no sensors exist) stay off the card even unexcluded."""
    system_info = {
        "docsis_status": "Operational",
        "hardware_version": "V1.0",
        "model_name": "TPS-2000",
        "software_version": "1.0",
        "ds_power_status": "Good",
    }
    card = _build_status_card(_resolver_for("modem"), _TEXT, system_info, has_icmp=False, has_head=False)
    yaml = _yaml_of(card)
    assert "hardware_version" not in yaml
    assert "model_name" not in yaml
    assert "sensor.modem_ds_power_status" in yaml
    # DOCSIS status is an attribute row off the Status sensor (the
    # standalone sensor was retired, #178) — no standalone entity.
    assert "sensor.modem_docsis_status" not in yaml
    assert card is not None
    rows = card["entities"]
    assert [row for row in rows if row.get("attribute") == "docsis_status"] == [
        {"type": "attribute", "entity": "sensor.modem_status", "attribute": "docsis_status", "name": "DOCSIS Status"}
    ]
    # Positioned before Software Version, at its historical spot.
    docsis_idx = next(i for i, row in enumerate(rows) if row.get("attribute") == "docsis_status")
    sw_idx = next(i for i, row in enumerate(rows) if row["entity"] == "sensor.modem_software_version")
    assert docsis_idx < sw_idx


def test_status_card_exclude_override():
    """A caller-supplied exclusion list drops the named pass-through rows."""
    system_info = {
        "docsis_status": "Operational",
        "ds_power_status": "Good",
        "dhcp_status": "Ready",
    }
    yaml = _yaml_of(
        _build_status_card(
            _resolver_for("modem"),
            _TEXT,
            system_info,
            has_icmp=False,
            has_head=False,
            exclude_fields=frozenset({"ds_power_status"}),
        )
    )
    assert "attribute: docsis_status" in yaml
    assert "sensor.modem_dhcp_status" in yaml
    assert "ds_power_status" not in yaml


def test_status_card_exclude_drops_docsis_row():
    """Excluding docsis_status removes the explicit DOCSIS Status row."""
    system_info = {"docsis_status": "Operational"}
    yaml = _yaml_of(
        _build_status_card(
            _resolver_for("modem"),
            _TEXT,
            system_info,
            has_icmp=False,
            has_head=False,
            exclude_fields=frozenset({"docsis_status"}),
        )
    )
    assert "docsis_status" not in yaml


def test_build_restart_button_card():
    """Restart button is a dedicated `button` card so confirmation always fires."""
    card = _build_restart_button_card(_resolver_for(), _TEXT)
    yaml = _yaml_of(card)
    assert "type: button" in yaml
    assert "entity: button.cable_modem_restart_modem" in yaml
    # Entities-card row tap_actions get bypassed by the button widget,
    # so we use call-service + confirmation on a standalone button card.
    assert "action: call-service" in yaml
    assert "service: button.press" in yaml
    assert "entity_id: button.cable_modem_restart_modem" in yaml
    assert "confirmation:" in yaml
    assert "This will restart your modem" in yaml
    assert card is not None
    assert card["tap_action"]["confirmation"] == {
        "text": "This will restart your modem and temporarily disconnect your internet."
    }


def test_build_restart_button_card_absent_without_button():
    """No restart button registered: no card, not an empty shell."""
    resolver = MagicMock()
    resolver.button.return_value = None
    assert _build_restart_button_card(resolver, _TEXT) is None


def test_build_channel_graph():
    """Channel graph card has correct entity IDs and labels."""
    info = [("qam", 1), ("qam", 2)]
    card = _build_channel_graph(
        _resolver_for("cm"),
        _TEXT,
        "DS Power",
        24,
        info,
        "ds_{ch_type}_ch_{ch_id}_power",
        "full",
    )
    yaml = _yaml_of(card)
    assert "title: DS Power" in yaml
    assert "hours_to_show: 24" in yaml
    assert "sensor.cm_ds_qam_ch_1_power" in yaml
    assert "sensor.cm_ds_qam_ch_2_power" in yaml


def test_build_error_graphs_counts_only_by_default():
    """Default: counts only — rate graphs are opt-in via include_rates."""
    titles = _get_dashboard_titles(_TEXT, False)
    card = _build_error_graphs(_resolver_for("cm"), _TEXT, titles)
    yaml = _yaml_of(card)
    assert "sensor.cm_total_corrected_errors" in yaml
    assert "sensor.cm_total_uncorrected_errors" in yaml
    assert "rate_corrected_errors" not in yaml
    assert "rate_uncorrected_errors" not in yaml


def test_build_error_graphs_with_rates_opt_in():
    """include_rates=True appends rate history graphs after counts."""
    titles = _get_dashboard_titles(_TEXT, False)
    card = _build_error_graphs(_resolver_for("cm"), _TEXT, titles, include_rates=True)
    yaml = _yaml_of(card)
    assert "sensor.cm_total_corrected_errors" in yaml
    assert "sensor.cm_total_uncorrected_errors" in yaml
    assert "sensor.cm_rate_corrected_errors" in yaml
    assert "sensor.cm_rate_uncorrected_errors" in yaml


def test_build_latency_graph_with_icmp_and_head():
    """Latency graph includes Ping, TCP, and HTTP HEAD when all available."""
    card = _build_latency_graph(_resolver_for("cm"), _TEXT, has_icmp=True, has_head=True)
    yaml = _yaml_of(card)
    assert "sensor.cm_ping_latency" in yaml
    assert "sensor.cm_tcp_latency" in yaml
    assert "sensor.cm_http_latency" in yaml


def test_build_latency_graph_no_icmp_no_head():
    """Latency graph omits Ping and HTTP when unavailable; TCP always present."""
    card = _build_latency_graph(_resolver_for("cm"), _TEXT, has_icmp=False, has_head=False)
    yaml = _yaml_of(card)
    assert "ping_latency" not in yaml
    assert "sensor.cm_tcp_latency" in yaml
    assert "http_latency" not in yaml


def test_build_latency_graph_icmp_only():
    """Latency graph: ICMP supported but HEAD not — no HTTP line."""
    card = _build_latency_graph(_resolver_for("cm"), _TEXT, has_icmp=True, has_head=False)
    yaml = _yaml_of(card)
    assert "sensor.cm_ping_latency" in yaml
    assert "sensor.cm_tcp_latency" in yaml
    assert "http_latency" not in yaml


# -----------------------------------------------------------------------
# _add_channel_graphs (integration of builders + grouping)
# -----------------------------------------------------------------------


def test_add_channel_graphs_by_direction_single_type():
    """By-direction grouping with single type inserts type in title."""
    parts: list[dict[str, Any]] = []
    info = [("qam", 1), ("qam", 2)]
    _add_channel_graphs(
        parts,
        _resolver_for("cm"),
        _TEXT,
        info,
        "Downstream {type} Power Levels (dBmV)",
        "ds_{ch_type}_ch_{ch_id}_power",
        24,
        "auto",
        "by_direction",
    )
    yaml = _yaml_of(parts)
    assert "title: Downstream QAM Power Levels (dBmV)" in yaml  # type inserted in title
    assert "sensor.cm_ds_qam_ch_1_power" in yaml


def test_add_channel_graphs_by_type():
    """By-type grouping creates separate cards per type."""
    parts: list[dict[str, Any]] = []
    info = [("qam", 1), ("ofdm", 33)]
    _add_channel_graphs(
        parts,
        _resolver_for("cm"),
        _TEXT,
        info,
        "DS Power",
        "ds_{ch_type}_ch_{ch_id}_power",
        24,
        "auto",
        "by_type",
    )
    yaml = _yaml_of(parts)
    # Two separate title cards
    assert yaml.count("title:") == 2


def test_add_channel_graphs_empty():
    """Empty channel list produces no output."""
    parts: list[dict[str, Any]] = []
    _add_channel_graphs(
        parts,
        _resolver_for("cm"),
        _TEXT,
        [],
        "DS Power",
        "ds_{ch_type}_ch_{ch_id}_power",
        24,
        "auto",
        "by_direction",
    )
    assert parts == []


# -----------------------------------------------------------------------
# Helpers for service handler tests
# -----------------------------------------------------------------------


def _make_mock_entry(
    runtime_data: CableModemRuntimeData,
    entry_id: str = "test_entry",
) -> MagicMock:
    """Create a mock config entry with runtime_data and domain."""
    entry = MagicMock()
    entry.entry_id = entry_id
    entry.domain = DOMAIN
    entry.runtime_data = runtime_data
    return entry


def _make_mock_call(
    data: dict[str, Any] | None = None,
    device_id: str | list[str] | None = None,
) -> MagicMock:
    """Create a mock ServiceCall with optional data fields."""
    call = MagicMock()
    call.data = dict(data) if data else {}
    if device_id is not None:
        call.data["device_id"] = device_id
    return call


# -----------------------------------------------------------------------
# async_request_modem_refresh (shared helper)
# -----------------------------------------------------------------------


# ┌──────────────────────┬──────────────────────────────────────────────────────┬────────────────┐
# │ health_coordinator   │ expected calls                                       │ description    │
# ├──────────────────────┼──────────────────────────────────────────────────────┼────────────────┤
# │ mock coordinator     │ reset_connectivity, health.refresh, data.refresh     │ with health    │
# │ None                 │ reset_connectivity, data.refresh                     │ without health │
# └──────────────────────┴──────────────────────────────────────────────────────┴────────────────┘
#
# fmt: off
REFRESH_HELPER_CASES = [
    (True,  "with_health"),
    (False, "without_health"),
]
# fmt: on


@pytest.mark.parametrize(
    "has_health,desc",
    REFRESH_HELPER_CASES,
    ids=[c[1] for c in REFRESH_HELPER_CASES],
)
async def test_async_request_modem_refresh(
    has_health: bool,
    desc: str,
    mock_orchestrator: MagicMock,
    mock_data_coordinator: MagicMock,
    mock_health_coordinator: MagicMock,
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Shared helper resets backoff, optionally refreshes health, then data."""
    mock_data_coordinator.async_request_refresh = AsyncMock()

    if has_health:
        mock_health_coordinator.async_request_refresh = AsyncMock()
    else:
        mock_runtime_data.health_coordinator = None

    await async_request_modem_refresh(mock_runtime_data)

    mock_orchestrator.reset_connectivity.assert_called_once()
    mock_data_coordinator.async_request_refresh.assert_awaited_once()

    if has_health:
        mock_health_coordinator.async_request_refresh.assert_awaited_once()


async def test_refresh_helper_calls_health_before_data(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Health coordinator refreshed before data coordinator."""
    call_order: list[str] = []

    data_coord: MagicMock = mock_runtime_data.data_coordinator  # type: ignore[assignment]
    health_coord: MagicMock = mock_runtime_data.health_coordinator  # type: ignore[assignment]

    async def record_health() -> None:
        call_order.append("health")

    async def record_data() -> None:
        call_order.append("data")

    health_coord.async_request_refresh = record_health
    data_coord.async_request_refresh = record_data

    await async_request_modem_refresh(mock_runtime_data)

    assert call_order == ["health", "data"]


# -----------------------------------------------------------------------
# _find_loaded_entries
# -----------------------------------------------------------------------


def test_find_loaded_entries() -> None:
    """Returns only entries with non-None runtime_data."""
    loaded = MagicMock()
    loaded.runtime_data = MagicMock()

    unloaded = MagicMock(spec=[])  # no runtime_data attribute

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [loaded, unloaded]

    result = _find_loaded_entries(hass)

    hass.config_entries.async_entries.assert_called_once_with(DOMAIN)
    assert result == [loaded]


# -----------------------------------------------------------------------
# _resolve_config_entry_for_device
# -----------------------------------------------------------------------

# ┌─────────────────┬──────────────────────┬────────────────────┬──────────────────┐
# │ device exists?  │ config entry state   │ expected result    │ description      │
# ├─────────────────┼──────────────────────┼────────────────────┼──────────────────┤
# │ yes             │ loaded, our domain   │ the entry          │ valid_device     │
# │ no              │ —                    │ None               │ unknown_device   │
# │ yes             │ loaded, other domain │ None               │ wrong_domain     │
# │ yes             │ no runtime_data      │ None               │ not_loaded       │
# └─────────────────┴──────────────────────┴────────────────────┴──────────────────┘
#
# fmt: off
RESOLVE_DEVICE_CASES = [
    ("dev_1", True,  DOMAIN,  True,  True,  "valid_device"),
    ("dev_2", False, None,    None,  False, "unknown_device"),
    ("dev_3", True,  "other", True,  False, "wrong_domain"),
    ("dev_4", True,  DOMAIN,  False, False, "not_loaded"),
]
# fmt: on


@pytest.mark.parametrize(
    "device_id,device_exists,domain,has_runtime,expect_found,desc",
    RESOLVE_DEVICE_CASES,
    ids=[c[5] for c in RESOLVE_DEVICE_CASES],
)
@patch("custom_components.cable_modem_monitor.dev_tools.dr")
def test_resolve_config_entry_for_device(
    mock_dr: MagicMock,
    device_id: str,
    device_exists: bool,
    domain: str | None,
    has_runtime: bool | None,
    expect_found: bool,
    desc: str,
) -> None:
    """Device ID resolves to config entry only when valid."""
    hass = MagicMock()
    mock_registry = MagicMock()
    mock_dr.async_get.return_value = mock_registry

    if device_exists:
        device = MagicMock()
        device.config_entries = {"entry_1"}
        mock_registry.async_get.return_value = device

        entry = MagicMock()
        entry.domain = domain
        if has_runtime:
            entry.runtime_data = MagicMock()
        else:
            entry.runtime_data = None
        hass.config_entries.async_get_entry.return_value = entry
    else:
        mock_registry.async_get.return_value = None

    result = _resolve_config_entry_for_device(hass, device_id)

    if expect_found:
        assert result is not None
    else:
        assert result is None


# -----------------------------------------------------------------------
# _resolve_target_entries
# -----------------------------------------------------------------------


@patch("custom_components.cable_modem_monitor.dev_tools.dr")
def test_resolve_target_with_device_id(mock_dr: MagicMock) -> None:
    """Resolves device_id to matching config entry."""
    hass = MagicMock()
    entry = MagicMock()
    entry.domain = DOMAIN
    entry.runtime_data = MagicMock()

    mock_registry = MagicMock()
    mock_dr.async_get.return_value = mock_registry
    device = MagicMock()
    device.config_entries = {"entry_1"}
    mock_registry.async_get.return_value = device
    hass.config_entries.async_get_entry.return_value = entry

    call = _make_mock_call(device_id="dev_abc")
    result = _resolve_target_entries(hass, call)

    assert result == [entry]


def test_resolve_target_no_device_id_returns_all_loaded() -> None:
    """Falls back to all loaded entries when no device_id in call."""
    loaded = MagicMock()
    loaded.runtime_data = MagicMock()

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [loaded]

    call = _make_mock_call(device_id=None)
    result = _resolve_target_entries(hass, call)

    assert result == [loaded]


@patch("custom_components.cable_modem_monitor.dev_tools.dr")
def test_resolve_target_unknown_device_returns_empty(mock_dr: MagicMock) -> None:
    """Unknown device_id returns empty list, not fallback."""
    hass = MagicMock()
    mock_registry = MagicMock()
    mock_dr.async_get.return_value = mock_registry
    mock_registry.async_get.return_value = None

    call = _make_mock_call(device_id="nonexistent")
    result = _resolve_target_entries(hass, call)

    assert result == []


@patch("custom_components.cable_modem_monitor.dev_tools.dr")
def test_resolve_target_string_device_id(mock_dr: MagicMock) -> None:
    """Single string device_id is handled (not just list)."""
    hass = MagicMock()
    entry = MagicMock()
    entry.domain = DOMAIN
    entry.runtime_data = MagicMock()

    mock_registry = MagicMock()
    mock_dr.async_get.return_value = mock_registry
    device = MagicMock()
    device.config_entries = {"entry_1"}
    mock_registry.async_get.return_value = device
    hass.config_entries.async_get_entry.return_value = entry

    call = _make_mock_call(device_id="single_id")
    result = _resolve_target_entries(hass, call)

    assert len(result) == 1


# -----------------------------------------------------------------------
# request_refresh service handler
# -----------------------------------------------------------------------


async def test_request_refresh_triggers_refresh(
    mock_orchestrator: MagicMock,
    mock_data_coordinator: MagicMock,
    mock_health_coordinator: MagicMock,
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Handler calls async_request_modem_refresh for resolved entry."""
    mock_data_coordinator.async_request_refresh = AsyncMock()
    mock_health_coordinator.async_request_refresh = AsyncMock()

    entry = _make_mock_entry(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_request_refresh_handler(hass)
    call = _make_mock_call()

    await handler(call)

    mock_orchestrator.reset_connectivity.assert_called_once()
    mock_data_coordinator.async_request_refresh.assert_awaited_once()


async def test_request_refresh_no_entries_raises() -> None:
    """No target entry is a user-fixable condition, so the action raises."""
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []

    handler = create_request_refresh_handler(hass)
    call = _make_mock_call()

    with pytest.raises(ServiceValidationError) as exc_info:
        await handler(call)
    assert exc_info.value.translation_key == "modem_not_found"


# -----------------------------------------------------------------------
# request_health_check service handler
# -----------------------------------------------------------------------


async def test_request_health_check_triggers_probe(
    mock_health_coordinator: MagicMock,
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Handler refreshes health coordinator when enabled."""
    mock_health_coordinator.async_request_refresh = AsyncMock()

    entry = _make_mock_entry(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_request_health_check_handler(hass)
    call = _make_mock_call()

    await handler(call)

    mock_health_coordinator.async_request_refresh.assert_awaited_once()


async def test_request_health_check_no_health(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Handler skips when health monitoring is disabled."""
    mock_runtime_data.health_coordinator = None

    entry = _make_mock_entry(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_request_health_check_handler(hass)
    call = _make_mock_call()

    # Should not raise — logs warning and returns
    await handler(call)


async def test_request_health_check_no_entries_raises() -> None:
    """No target entry is a user-fixable condition, so the action raises."""
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []

    handler = create_request_health_check_handler(hass)
    call = _make_mock_call()

    with pytest.raises(ServiceValidationError) as exc_info:
        await handler(call)
    assert exc_info.value.translation_key == "modem_not_found"


# -----------------------------------------------------------------------
# _get_entity_prefix
# -----------------------------------------------------------------------


def test_get_entity_prefix() -> None:
    """With no resolver, the prefix falls back to the device name slug."""
    entry = MagicMock()
    entry.data = {"entity_prefix": "none", "host": "192.168.100.1"}
    entry.runtime_data.modem_identity.model = "TPS-2000"

    assert _get_entity_prefix(entry) == "cable_modem"


def test_get_entity_prefix_reads_registry_over_settings() -> None:
    """A registered Status sensor wins over the settings-derived name (#205)."""
    entry = MagicMock()
    entry.entry_id = "test_entry"
    entry.data = {"entity_prefix": "none", "host": "192.168.100.1"}
    entry.runtime_data.modem_identity.model = "TPS-2000"

    resolver = _resolver_for("dan_room_arris_cable_modem")

    assert _get_entity_prefix(entry, resolver) == "dan_room_arris_cable_modem"


def test_get_entity_prefix_falls_back_when_nothing_registered() -> None:
    """Before any entity registers, the probe misses and settings answer."""
    entry = MagicMock()
    entry.entry_id = "test_entry"
    entry.data = {"entity_prefix": "none", "host": "192.168.100.1"}
    entry.runtime_data.modem_identity.model = "TPS-2000"

    assert _get_entity_prefix(entry, _resolver_for(empty=True)) == "cable_modem"


# -----------------------------------------------------------------------
# _find_loaded_entry (singular)
# -----------------------------------------------------------------------


def test_find_loaded_entry_found() -> None:
    """Returns first loaded entry."""
    entry = MagicMock()
    entry.runtime_data = MagicMock()

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    assert _find_loaded_entry(hass) is entry


def test_find_loaded_entry_none() -> None:
    """Returns None when no loaded entries exist."""
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []

    assert _find_loaded_entry(hass) is None


# -----------------------------------------------------------------------
# _add_channel_graphs — multi-type by_direction
# -----------------------------------------------------------------------


def test_add_channel_graphs_multi_type_by_direction() -> None:
    """Multi-type by-direction uses base title and full labels."""
    parts: list[dict[str, Any]] = []
    info = [("qam", 1), ("ofdm", 33)]
    _add_channel_graphs(
        parts,
        _resolver_for("cm"),
        _TEXT,
        info,
        "Downstream Power Levels (dBmV)",
        "ds_{ch_type}_ch_{ch_id}_power",
        24,
        "auto",
        "by_direction",
    )
    yaml = _yaml_of(parts)
    # Multi-type uses base title (no type prefix)
    assert "Downstream Power Levels (dBmV)" in yaml
    # Auto label becomes "full" for multi-type
    assert "QAM Ch 1" in yaml
    assert "OFDM Ch 33" in yaml


# -----------------------------------------------------------------------
# generate_dashboard_card service handler
# -----------------------------------------------------------------------


async def test_generate_dashboard_handler(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Default dashboard: status card with counts, count graphs, no rate graphs.

    Rate sensors exist as HA entities (capability-gated in sensor.py) but
    do not auto-generate into the dashboard. Opt-in via include_error_rates.
    """
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "entity_prefix": "none",
        "host": "192.168.100.1",
        "supports_icmp": True,
        "supports_head": True,
    }

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_generate_dashboard_card_handler(hass)
    call = MagicMock()
    call.data = {
        "include_downstream_power": True,
        "include_downstream_snr": False,
        "include_downstream_frequency": False,
        "include_upstream_power": True,
        "include_upstream_frequency": False,
        "include_errors": True,
        "include_latency": True,
        "include_status_card": True,
        "graph_hours": 24,
        "short_titles": False,
        "channel_label": "auto",
        "channel_grouping": "by_direction",
    }

    result = await handler(call)

    yaml = result["yaml"]
    assert "Cable Modem Card" in yaml
    assert "sensor.cable_modem_status" in yaml
    assert "sensor.cable_modem_ds_qam_ch_1_power" in yaml
    assert "sensor.cable_modem_ds_ofdm_ch_2_power" in yaml
    assert "sensor.cable_modem_us_atdma_ch_1_power" in yaml
    assert "sensor.cable_modem_total_corrected_errors" in yaml
    # Rates are off by default — not in status card, not in graphs.
    assert "rate_corrected_errors" not in yaml
    assert "rate_uncorrected_errors" not in yaml
    assert "sensor.cable_modem_tcp_latency" in yaml
    assert "sensor.cable_modem_http_latency" in yaml
    assert "entity: button.cable_modem_restart_modem" in yaml
    # The pasted YAML and the `card` dict are one card: the YAML is the
    # dict serialised, with list items indented under their key.
    assert list(result) == ["yaml"]
    # List items sit indented under their key, as HA's editor shows them.
    assert "cards:\n  - type: " in yaml
    assert yaml_lib.safe_load(yaml)["type"] == "vertical-stack"


# Suffixes where the entity ID and unique ID spellings diverge (#205).
_SENSOR_UID_TO_EID = {
    "downstream_channel_count": "ds_channel_count",
    "upstream_channel_count": "us_channel_count",
    "total_corrected": "total_corrected_errors",
    "total_uncorrected": "total_uncorrected_errors",
    "rate_corrected": "rate_corrected_errors",
    "rate_uncorrected": "rate_uncorrected_errors",
}
_BUTTON_UID_TO_EID = {
    "restart_button": "restart_modem",
    "update_data_button": "update_modem_data",
    "reset_entities_button": "reset_entities",
}


class _FakeRegistryEntry:
    """Minimal stand-in for a registry entry — only `disabled_by` is read."""

    def __init__(self, disabled_by: str | None = None) -> None:
        self.disabled_by = disabled_by


class _FakeEntityRegistry:
    """Registry double where every entity the integration mints is registered.

    ``disabled`` and ``empty`` carve exceptions out of that default.
    """

    def __init__(
        self,
        entry_id: str = "test_entry",
        prefix: str = "cable_modem",
        disabled: set[str] | None = None,
        empty: bool = False,
    ) -> None:
        self._entry_id = entry_id
        self._prefix = prefix
        self._disabled = disabled or set()
        self._empty = empty
        self._known: set[str] = set()

    def async_get_entity_id(self, domain: str, platform: str, unique_id: str) -> str | None:
        if self._empty or platform != DOMAIN or not unique_id.startswith(f"{self._entry_id}_"):
            return None
        suffix = unique_id[len(self._entry_id) + 1 :]
        if domain == "button":
            eid_suffix = _BUTTON_UID_TO_EID.get(suffix)
        elif domain == "sensor" and suffix.startswith("cable_modem_"):
            uid_suffix = suffix[len("cable_modem_") :]
            eid_suffix = _SENSOR_UID_TO_EID.get(uid_suffix, uid_suffix)
        else:
            eid_suffix = None
        if eid_suffix is None:
            return None
        entity_id = f"{domain}.{self._prefix}_{eid_suffix}"
        self._known.add(entity_id)
        return entity_id

    def async_get(self, entity_id: str) -> _FakeRegistryEntry | None:
        if entity_id not in self._known:
            return None
        return _FakeRegistryEntry("user" if entity_id in self._disabled else None)


async def test_async_card_text_keeps_only_the_card_strings() -> None:
    """The card's strings come back keyed without their prefix; other common strings are left out."""
    translations = {
        f"component.{DOMAIN}.common.card_title_status": "Kabelmodem-Status",
        f"component.{DOMAIN}.common.lockout_title": "Anmeldungen gesperrt",
    }
    hass = MagicMock()
    loader = AsyncMock(return_value=translations)
    with patch("custom_components.cable_modem_monitor.dev_tools.async_get_translations", loader):
        text = await async_card_text(hass, "de")
    assert text == {"title_status": "Kabelmodem-Status"}
    loader.assert_awaited_once_with(hass, "de", "common", [DOMAIN])


async def test_generate_dashboard_handler_uses_the_server_language() -> None:
    """A response has no viewer, so the YAML, header included, is in the server's language."""
    hass = MagicMock()
    hass.config.language = "de"
    text = {**_TEXT, "yaml_title": "Cable Modem-Karte"}
    loader = AsyncMock(return_value=text)
    with (
        patch("custom_components.cable_modem_monitor.dev_tools.async_card_text", loader),
        patch(
            "custom_components.cable_modem_monitor.dev_tools.build_card_config",
            return_value={"type": "vertical-stack", "cards": []},
        ) as build,
    ):
        yaml = (await create_generate_dashboard_card_handler(hass)(_make_mock_call()))["yaml"]
    loader.assert_awaited_once_with(hass, "de")
    assert build.call_args.args[2] is text
    assert yaml.startswith("# Cable Modem-Karte\n")


def _registry_for(entry_id: str, prefix: str, disabled: set[str] | None = None) -> _FakeEntityRegistry:
    """Registry double whose entity IDs carry *prefix*."""
    return _FakeEntityRegistry(entry_id=entry_id, prefix=prefix, disabled=disabled)


@pytest.fixture(autouse=True)
def _default_entity_registry():
    """Every entity registered under `cable_modem`, as a default install gets.

    Tests needing a renamed, disabled, or empty registry patch over this.
    """
    with patch(
        "custom_components.cable_modem_monitor.dev_tools.er.async_get",
        return_value=_FakeEntityRegistry(),
    ):
        yield


def _resolver_for(
    prefix: str = "cable_modem",
    entry_id: str = "test_entry",
    **kwargs: Any,
) -> _EntityResolver:
    """An `_EntityResolver` backed by the registry double."""
    entry = MagicMock()
    entry.entry_id = entry_id
    with patch(
        "custom_components.cable_modem_monitor.dev_tools.er.async_get",
        return_value=_FakeEntityRegistry(entry_id=entry_id, prefix=prefix, **kwargs),
    ):
        return _EntityResolver(MagicMock(), entry)


async def test_generate_dashboard_uses_registry_entity_ids(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """A renamed device yields registry entity IDs, not assembled ones (#205).

    The reported install renamed the device, so every assembled
    `sensor.cable_modem_*` reference rendered "Entity not found".
    """
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "entity_prefix": "none",
        "host": "192.168.100.1",
        "supports_icmp": True,
        "supports_head": True,
    }

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    registry = _registry_for(entry.entry_id, "dan_room_arris_cable_modem")
    with patch(
        "custom_components.cable_modem_monitor.dev_tools.er.async_get",
        return_value=registry,
    ):
        handler = create_generate_dashboard_card_handler(hass)
        yaml = (await handler(_make_mock_call({"include_status_card": True})))["yaml"]

    assert "sensor.dan_room_arris_cable_modem_status" in yaml
    assert "sensor.dan_room_arris_cable_modem_ds_channel_count" in yaml
    assert "sensor.dan_room_arris_cable_modem_total_corrected_errors" in yaml
    assert "button.dan_room_arris_cable_modem_update_modem_data" in yaml
    # The assembled form must not survive anywhere in the output.
    assert "sensor.cable_modem_" not in yaml
    assert "button.cable_modem_" not in yaml


async def test_generate_dashboard_omits_disabled_entities(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """An entity the user disabled has a registry ID but no state, so it is omitted."""
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "entity_prefix": "none",
        "host": "192.168.100.1",
        "supports_icmp": True,
        "supports_head": True,
    }

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    registry = _registry_for(
        entry.entry_id,
        "cable_modem",
        disabled={"sensor.cable_modem_http_latency"},
    )
    with patch(
        "custom_components.cable_modem_monitor.dev_tools.er.async_get",
        return_value=registry,
    ):
        handler = create_generate_dashboard_card_handler(hass)
        yaml = (await handler(_make_mock_call({"include_status_card": True, "include_latency": True})))["yaml"]

    assert "sensor.cable_modem_tcp_latency" in yaml
    assert "sensor.cable_modem_http_latency" not in yaml


async def test_generate_dashboard_raises_when_nothing_resolves(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Nothing resolvable → raise; an empty `cards:` is invalid Lovelace."""
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "entity_prefix": "none",
        "host": "192.168.100.1",
        "supports_icmp": True,
        "supports_head": True,
    }

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    with (
        patch(
            "custom_components.cable_modem_monitor.dev_tools.er.async_get",
            return_value=_FakeEntityRegistry(entry.entry_id, empty=True),
        ),
        pytest.raises(ServiceValidationError) as exc_info,
    ):
        handler = create_generate_dashboard_card_handler(hass)
        await handler(_make_mock_call({"include_status_card": True}))
    assert exc_info.value.translation_key == "no_entities"


async def test_generate_dashboard_handler_with_error_rates_opt_in(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """include_error_rates=True adds rate history graphs (still no entities row)."""
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "entity_prefix": "none",
        "host": "192.168.100.1",
        "supports_icmp": True,
        "supports_head": True,
    }

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_generate_dashboard_card_handler(hass)
    call = MagicMock()
    call.data = {
        "include_errors": True,
        "include_error_rates": True,
        "include_status_card": True,
    }

    yaml = (await handler(call))["yaml"]
    # Rate graphs appear (opt-in honored).
    assert "sensor.cable_modem_rate_corrected_errors" in yaml
    assert "sensor.cable_modem_rate_uncorrected_errors" in yaml
    # But the status entities row still excludes rate entities — the
    # entities-row exclusion is unconditional regardless of opt-in.
    status_card_lines: list[str] = []
    for line in yaml.split("\n"):
        if line.startswith("  - type: history-graph"):
            break
        status_card_lines.append(line)
    status_card = "\n".join(status_card_lines)
    assert "rate_corrected_errors" not in status_card
    assert "rate_uncorrected_errors" not in status_card


# ┌──────────────────┬──────────────────────┬────────────────┬───────────────┬──────────────────────────────┐
# │ total_corrected  │ per-channel counters │ include_errors │ no-total card │ description                  │
# ├──────────────────┼──────────────────────┼────────────────┼───────────────┼──────────────────────────────┤
# │ present          │ yes                  │ True           │ no            │ totals render as graphs      │
# │ absent           │ yes                  │ True           │ yes           │ card explains the missing    │
# │ absent           │ yes                  │ False          │ no            │ errors not requested         │
# │ absent           │ no                   │ True           │ no            │ no counters, nothing to say  │
# └──────────────────┴──────────────────────┴────────────────┴───────────────┴──────────────────────────────┘
#
# fmt: off
NO_TOTALS_CARD_CASES: list[tuple[bool, bool, bool, bool, str]] = [
    (True,  True,  True,  False, "totals_present"),
    (False, True,  True,  True,  "no_total_with_channel_counters"),
    (False, True,  False, False, "errors_not_requested"),
    (False, False, True,  False, "no_counters_at_all"),
]
# fmt: on


@pytest.mark.parametrize(
    "has_total,has_channel_counters,include_errors,expect_card,desc",
    NO_TOTALS_CARD_CASES,
    ids=[c[4] for c in NO_TOTALS_CARD_CASES],
)
async def test_generate_dashboard_no_totals_card(
    mock_runtime_data: CableModemRuntimeData,
    caplog: pytest.LogCaptureFixture,
    has_total: bool,
    has_channel_counters: bool,
    include_errors: bool,
    expect_card: bool,
    desc: str,
) -> None:
    """Requested errors with no total yield a card and a log line saying why (#194)."""
    snapshot = mock_runtime_data.data_coordinator.data
    modem_data = snapshot.modem_data
    assert modem_data is not None
    error_keys = {"total_corrected", "total_uncorrected", "rate_corrected", "rate_uncorrected"}
    counter_keys = {"corrected", "uncorrected"}
    system_info = dict(modem_data["system_info"])
    if not has_total:
        system_info = {k: v for k, v in system_info.items() if k not in error_keys}
    downstream = modem_data["downstream"]
    if not has_channel_counters:
        downstream = [{k: v for k, v in ch.items() if k not in counter_keys} for ch in downstream]
    mock_runtime_data.data_coordinator.data = replace(
        snapshot, modem_data={**modem_data, "system_info": system_info, "downstream": downstream}
    )

    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {"entity_prefix": "none", "host": "192.168.100.1"}
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_generate_dashboard_card_handler(hass)
    with caplog.at_level("INFO", logger="custom_components.cable_modem_monitor.dev_tools"):
        yaml = (await handler(_make_mock_call({"include_errors": include_errors})))["yaml"]

    cards = yaml_lib.safe_load(yaml)["cards"]
    markdown = [card for card in cards if card["type"] == "markdown"]
    expected_card = {"type": "markdown", "title": "Error Totals", "content": _TEXT["no_error_total"]}
    assert markdown == ([expected_card] if expect_card else [])
    assert ("declares no error total" in caplog.text) is expect_card


async def test_generate_dashboard_no_totals_card_alone_still_raises(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """The note card is not an entity, so it cannot stand in for an empty dashboard."""
    snapshot = mock_runtime_data.data_coordinator.data
    modem_data = snapshot.modem_data
    assert modem_data is not None
    system_info = {k: v for k, v in modem_data["system_info"].items() if not k.startswith(("total_", "rate_"))}
    mock_runtime_data.data_coordinator.data = replace(snapshot, modem_data={**modem_data, "system_info": system_info})

    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {"entity_prefix": "none", "host": "192.168.100.1"}
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    with (
        patch(
            "custom_components.cable_modem_monitor.dev_tools.er.async_get",
            return_value=_FakeEntityRegistry(entry.entry_id, empty=True),
        ),
        pytest.raises(ServiceValidationError) as exc_info,
    ):
        handler = create_generate_dashboard_card_handler(hass)
        await handler(_make_mock_call({"include_errors": True}))
    assert exc_info.value.translation_key == "no_entities"


async def test_generate_dashboard_handler_no_restart_support(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Dashboard omits the restart button when the orchestrator reports no restart support."""
    mock_runtime_data.orchestrator.supports_restart = False  # type: ignore[misc]

    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {"entity_prefix": "none", "host": "192.168.100.1"}

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_generate_dashboard_card_handler(hass)
    call = MagicMock()
    call.data = {}

    yaml = (await handler(call))["yaml"]
    assert "button.cable_modem_restart_modem" not in yaml
    assert "This will restart your modem" not in yaml


async def test_generate_dashboard_number_mode_without_lock_status(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Channels that report no lock_status still reach the dashboard in NUMBER mode.

    Some modems never emit the field. Core leaves those channels alone and
    every downstream consumer treats them as locked
    (CHANNEL_IDENTIFICATION_SPEC.md section 6). Guards the whole service
    path, not just the helper: the reported symptom was a dashboard whose
    card list came back with no channel graphs at all.
    """
    from custom_components.cable_modem_monitor.const import (
        CONF_CHANNEL_IDENTITY,
        ChannelIdentity,
    )

    snapshot = mock_runtime_data.data_coordinator.data
    modem_data = snapshot.modem_data
    assert modem_data is not None
    without_lock_status = {
        **modem_data,
        "downstream": [{k: v for k, v in ch.items() if k != "lock_status"} for ch in modem_data["downstream"]],
        "upstream": [{k: v for k, v in ch.items() if k != "lock_status"} for ch in modem_data["upstream"]],
    }
    mock_runtime_data.data_coordinator.data = replace(snapshot, modem_data=without_lock_status)

    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "entity_prefix": "none",
        "host": "192.168.100.1",
        CONF_CHANNEL_IDENTITY: ChannelIdentity.NUMBER,
    }

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_generate_dashboard_card_handler(hass)
    call = MagicMock()
    call.data = {
        "include_downstream_power": True,
        "include_upstream_power": True,
        "include_status_card": True,
        "channel_grouping": "by_direction",
    }

    yaml = (await handler(call))["yaml"]

    # Position-mode entity ids carry no channel type.
    assert "sensor.cable_modem_ds_ch_1_power" in yaml
    assert "sensor.cable_modem_ds_ch_2_power" in yaml
    assert "sensor.cable_modem_us_ch_1_power" in yaml


async def test_generate_dashboard_no_entry_raises() -> None:
    """Raises rather than smuggling an error string back as YAML."""
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []

    handler = create_generate_dashboard_card_handler(hass)
    call = MagicMock()
    call.data = {}

    with pytest.raises(ServiceValidationError) as exc_info:
        await handler(call)
    assert exc_info.value.translation_key == "no_modem_configured"


def _registered(*unique_suffixes: str, entry_id: str = "test_entry") -> list[MagicMock]:
    """Registry records for the given ``cable_modem_`` unique ID suffixes."""
    records = []
    for suffix in unique_suffixes:
        record = MagicMock()
        record.domain = "sensor"
        record.unique_id = f"{entry_id}_cable_modem_{suffix}"
        records.append(record)
    return records


_REGISTRY_RECORDS = "custom_components.cable_modem_monitor.dev_tools.er.async_entries_for_config_entry"

# ┌──────────┬───────────────────────────────────────────┬──────────────────────────────────────────┐
# │ identity │ registered Power sensors                  │ graph entities                            │
# ├──────────┼───────────────────────────────────────────┼──────────────────────────────────────────┤
# │ ID       │ ds_qam_ch_1, ds_qam_ch_2, us_atdma_ch_1   │ ds_qam_ch_1/2_power, us_atdma_ch_1_power  │
# │ NUMBER   │ ds_ch_1, ds_ch_2, us_ch_1                 │ ds_ch_1/2_power, us_ch_1_power            │
# └──────────┴───────────────────────────────────────────┴──────────────────────────────────────────┘
_OFFLINE_CASES = [
    pytest.param(
        "id",
        ("ds_qam_ch_1_power", "ds_qam_ch_2_power", "us_atdma_ch_1_power"),
        ["sensor.cable_modem_ds_qam_ch_1_power", "sensor.cable_modem_ds_qam_ch_2_power"],
        ["sensor.cable_modem_us_atdma_ch_1_power"],
        id="id-mode",
    ),
    pytest.param(
        "number",
        ("ds_ch_1_power", "ds_ch_2_power", "us_ch_1_power"),
        ["sensor.cable_modem_ds_ch_1_power", "sensor.cable_modem_ds_ch_2_power"],
        ["sensor.cable_modem_us_ch_1_power"],
        id="number-mode",
    ),
]


@pytest.mark.parametrize(("identity", "registered", "downstream", "upstream"), _OFFLINE_CASES)
async def test_generate_dashboard_offline_builds_from_registry(
    mock_runtime_data: CableModemRuntimeData,
    identity: str,
    registered: tuple[str, ...],
    downstream: list[str],
    upstream: list[str],
) -> None:
    """No live data still yields the full layout: the channel list comes from the registry."""
    from custom_components.cable_modem_monitor.const import CONF_CHANNEL_IDENTITY, ChannelIdentity

    mock_runtime_data.data_coordinator.data = None  # type: ignore[assignment]  # rationale: an offline modem has no snapshot; the coordinator types data as non-Optional
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "entity_prefix": "none",
        "host": "192.168.100.1",
        CONF_CHANNEL_IDENTITY: ChannelIdentity.NUMBER if identity == "number" else ChannelIdentity.ID,
    }
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_generate_dashboard_card_handler(hass)
    with patch(_REGISTRY_RECORDS, return_value=_registered(*registered)):
        yaml_out = (await handler(_make_mock_call()))["yaml"]

    cards = yaml_lib.safe_load(yaml_out)["cards"]
    graphs = {c["title"]: [row["entity"] for row in c["entities"]] for c in cards if c["type"] == "history-graph"}
    assert cards[0]["type"] == "entities"  # the status card is still first
    status_rows = {row["name"] for row in cards[0]["entities"]}
    # The rows an online card has for these fields; none depend on live data.
    assert {
        "DOCSIS Status",
        "Software Version",
        "Uptime",
        "Last Boot",
        "Total Corrected Errors",
        "Total Uncorrected Errors",
    } <= status_rows
    assert any(entities == downstream for entities in graphs.values())
    assert any(entities == upstream for entities in graphs.values())
    assert any(title.lower().startswith("latency") for title in graphs)


async def test_generate_dashboard_offline_keeps_passthrough_rows(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """A pass-through field's row survives the modem going offline, as it has online."""
    mock_runtime_data.data_coordinator.data = None  # type: ignore[assignment]  # rationale: an offline modem has no snapshot; the coordinator types data as non-Optional
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {"entity_prefix": "none", "host": "192.168.100.1"}
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_generate_dashboard_card_handler(hass)
    with patch(_REGISTRY_RECORDS, return_value=_registered("ds_qam_ch_1_power", "provisioned_speed")):
        cards = yaml_lib.safe_load((await handler(_make_mock_call()))["yaml"])["cards"]

    rows = {row["name"]: row["entity"] for row in cards[0]["entities"]}
    assert rows["Provisioned Speed"] == "sensor.cable_modem_provisioned_speed"


def test_card_watch_entities_offline_includes_status(
    mock_runtime_data: CableModemRuntimeData,
) -> None:
    """Offline, the card still names the Status sensor so it refreshes when the modem returns."""
    mock_runtime_data.data_coordinator.data = None  # type: ignore[assignment]  # rationale: an offline modem has no snapshot; the coordinator types data as non-Optional
    entry = _make_mock_entry(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    assert "sensor.cable_modem_status" in card_watch_entities(hass, {})


# -----------------------------------------------------------------------
# Service registration / unregistration
# -----------------------------------------------------------------------


def test_register_services() -> None:
    """Registers all five services."""
    hass = MagicMock()
    async_register_services(hass)

    assert hass.services.async_register.call_count == 5
    registered = {call.args[1] for call in hass.services.async_register.call_args_list}
    assert registered == {
        "generate_dashboard_card",
        "request_refresh",
        "request_health_check",
        "convert_channel_identity",
        "orphaned_statistics",
    }


# -----------------------------------------------------------------------
# generate_dashboard_card schema: graph_hours range matches the UI selector
# -----------------------------------------------------------------------

# ┌─────────────┬────────┬──────────────────────────────┐
# │ graph_hours │ valid  │ description                  │
# ├─────────────┼────────┼──────────────────────────────┤
# │ 1           │ yes    │ lower bound                  │
# │ 168         │ yes    │ upper bound, one week        │
# │ 0           │ no     │ below the range              │
# │ 169         │ no     │ above the UI's maximum       │
# │ 500         │ no     │ scripted call past the cap   │
# └─────────────┴────────┴──────────────────────────────┘
#
# fmt: off
GRAPH_HOURS_CASES: list[tuple[int, bool, str]] = [
    (1,   True,  "lower_bound"),
    (168, True,  "upper_bound"),
    (0,   False, "below_range"),
    (169, False, "above_range"),
    (500, False, "scripted_past_cap"),
]
# fmt: on


@pytest.mark.parametrize("hours,valid,desc", GRAPH_HOURS_CASES, ids=[c[2] for c in GRAPH_HOURS_CASES])
def test_generate_dashboard_schema_graph_hours_range(hours: int, valid: bool, desc: str) -> None:
    """The schema enforces the same 1-168 range as the services.yaml selector."""
    if valid:
        validated = SERVICE_GENERATE_DASHBOARD_CARD_SCHEMA({"graph_hours": hours})
        assert isinstance(validated, dict)
        assert validated["graph_hours"] == hours
    else:
        with pytest.raises(vol.Invalid):
            SERVICE_GENERATE_DASHBOARD_CARD_SCHEMA({"graph_hours": hours})


# -----------------------------------------------------------------------
# Stat rename planning (_plan_stat_renames_to_number / _plan_stat_renames_to_id)
# -----------------------------------------------------------------------

CHANNELS_DIR = Path(__file__).parent.parent / "fixtures" / "channels"


def _load_fixture(name: str) -> Any:
    return json.loads((CHANNELS_DIR / name).read_text())


def _channels() -> dict[str, list[dict[str, Any]]]:
    """Build channel lookup from fixtures (ds_locked + us_locked)."""
    return _build_channel_lookup(
        {
            "downstream": _load_fixture("ds_locked.json"),
            "upstream": _load_fixture("us_locked.json"),
        }
    )


_TO_NUMBER_CASES = _load_fixture("stat_renames_to_number.json")
_TO_ID_CASES = _load_fixture("stat_renames_to_id.json")


class TestPlanStatRenamesToNumber:
    """_plan_stat_renames_to_number: id-mode stats → number-mode."""

    CHANNELS = _channels()

    @pytest.mark.parametrize(
        "case",
        _TO_NUMBER_CASES,
        ids=[c["id"] for c in _TO_NUMBER_CASES],
    )
    def test_plan(self, case: dict[str, Any]) -> None:
        result = _plan_stat_renames_to_number(
            case["stat_ids"],
            self.CHANNELS,
            case["prefix"],
        )
        expected = [tuple(pair) for pair in case["expected"]]
        assert result == expected


class TestPlanStatRenamesToId:
    """_plan_stat_renames_to_id: number-mode stats → id-mode."""

    CHANNELS = _channels()

    @pytest.mark.parametrize(
        "case",
        _TO_ID_CASES,
        ids=[c["id"] for c in _TO_ID_CASES],
    )
    def test_plan(self, case: dict[str, Any]) -> None:
        result = _plan_stat_renames_to_id(
            case["stat_ids"],
            self.CHANNELS,
            case["prefix"],
        )
        expected = [tuple(pair) for pair in case["expected"]]
        assert result == expected


# -----------------------------------------------------------------------
# _migrate_statistics — recorder I/O helper
# -----------------------------------------------------------------------


def test_migrate_statistics_clears_then_renames() -> None:
    """Each rename pair queues a clear on the new id, then an update from old to new."""
    hass = MagicMock()
    recorder = MagicMock()

    renames = [
        ("sensor.cable_modem_ds_qam_ch_1_power", "sensor.cable_modem_ds_ch_1_power"),
        ("sensor.cable_modem_ds_qam_ch_2_power", "sensor.cable_modem_ds_ch_2_power"),
    ]

    with patch("homeassistant.helpers.recorder.get_instance", return_value=recorder) as mock_get:
        result = _migrate_statistics(hass, renames)

    assert result == 2
    mock_get.assert_called_once_with(hass)

    # Two clear calls (one per new_id) and two update calls (one per pair).
    assert recorder.async_clear_statistics.call_count == 2
    assert recorder.async_update_statistics_metadata.call_count == 2

    recorder.async_clear_statistics.assert_any_call(["sensor.cable_modem_ds_ch_1_power"])
    recorder.async_clear_statistics.assert_any_call(["sensor.cable_modem_ds_ch_2_power"])
    recorder.async_update_statistics_metadata.assert_any_call(
        "sensor.cable_modem_ds_qam_ch_1_power",
        new_statistic_id="sensor.cable_modem_ds_ch_1_power",
    )


def test_migrate_statistics_empty_list_returns_zero() -> None:
    """Empty rename list still resolves the recorder but issues no calls."""
    hass = MagicMock()
    recorder = MagicMock()

    with patch("homeassistant.helpers.recorder.get_instance", return_value=recorder):
        result = _migrate_statistics(hass, [])

    assert result == 0
    recorder.async_clear_statistics.assert_not_called()
    recorder.async_update_statistics_metadata.assert_not_called()


# -----------------------------------------------------------------------
# create_convert_channel_identity_handler — full handler dispatch
# -----------------------------------------------------------------------


def _make_convert_runtime(mock_runtime_data, target_mode: str = "id"):
    """Configure runtime + entry data for a convert_channel_identity test."""
    from solentlabs.cable_modem_monitor_core.orchestration.models import ModemSnapshot
    from solentlabs.cable_modem_monitor_core.orchestration.signals import (
        ConnectionStatus,
        DocsisStatus,
    )

    snapshot = ModemSnapshot(
        connection_status=ConnectionStatus.ONLINE,
        docsis_status=DocsisStatus.OPERATIONAL,
        modem_data={
            "downstream": [
                {"channel_id": 1, "channel_number": 1, "channel_type": "qam"},
                {"channel_id": 2, "channel_number": 2, "channel_type": "qam"},
            ],
            "upstream": [
                {"channel_id": 1, "channel_number": 1, "channel_type": "atdma"},
            ],
            "system_info": {
                "downstream_channel_count": 2,
                "upstream_channel_count": 1,
            },
        },
    )
    mock_runtime_data.data_coordinator.data = snapshot

    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {
        "channel_identity": target_mode,
        "entity_prefix": "none",
        "host": "192.168.100.1",
    }
    return entry


async def test_convert_no_entry_raises(mock_runtime_data) -> None:
    """No loaded entry → handler raises, recorder untouched."""
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []

    handler = create_convert_channel_identity_handler(hass)
    call = _make_mock_call()

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
        ) as mock_list,
        pytest.raises(ServiceValidationError) as exc_info,
    ):
        await handler(call)
    assert exc_info.value.translation_key == "no_modem_configured"

    mock_list.assert_not_called()


async def test_convert_no_modem_data_raises(mock_runtime_data) -> None:
    """Snapshot is None (modem offline) → handler raises, recorder untouched."""
    mock_runtime_data.data_coordinator.data = None
    entry = _make_mock_entry(mock_runtime_data)
    entry.data = {"channel_identity": "id", "entity_prefix": "none"}
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    handler = create_convert_channel_identity_handler(hass)
    call = _make_mock_call()

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
        ) as mock_list,
        pytest.raises(ServiceValidationError) as exc_info,
    ):
        await handler(call)
    assert exc_info.value.translation_key == "no_modem_data"

    mock_list.assert_not_called()


async def test_convert_no_renames_returns_info(mock_runtime_data) -> None:
    """No matching opposite-mode stats → 'already in X mode' info, no migration."""
    entry = _make_convert_runtime(mock_runtime_data, target_mode="id")
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    # Recorder reports stats unrelated to this modem
    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=[
                {"statistic_id": "sensor.thermostat_temperature"},
                {"statistic_id": "sensor.kitchen_humidity"},
            ],
        ),
        patch("homeassistant.helpers.recorder.get_instance") as mock_get,
    ):
        handler = create_convert_channel_identity_handler(hass)
        result = await handler(_make_mock_call())

    assert result["renamed"] == 0
    assert "already in id mode" in result["info"]
    mock_get.assert_not_called()


async def test_convert_to_id_mode_migrates(mock_runtime_data) -> None:
    """Number-mode stats present + target=id → migrates, schedules reload."""
    entry = _make_convert_runtime(mock_runtime_data, target_mode="id")
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    recorder = MagicMock()
    # Number-mode stats that should be renamed to id-mode
    number_mode_stats = [
        {"statistic_id": "sensor.cable_modem_ds_ch_1_power"},
        {"statistic_id": "sensor.cable_modem_ds_ch_2_power"},
    ]

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=number_mode_stats,
        ),
        patch("homeassistant.helpers.recorder.get_instance", return_value=recorder),
    ):
        handler = create_convert_channel_identity_handler(hass)
        result = await handler(_make_mock_call())

    assert result["mode"] == "id"
    assert result["renamed"] >= 1
    # Reload was scheduled
    hass.async_create_task.assert_called_once()


async def test_convert_uses_renamed_prefix_from_registry(mock_runtime_data) -> None:
    """Renamed device: the conversion finds its statistics, not nothing (#205).

    These stats carry only the renamed prefix, which "cable_modem" misses.
    """
    entry = _make_convert_runtime(mock_runtime_data, target_mode="id")
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    recorder = MagicMock()
    renamed_stats = [
        {"statistic_id": "sensor.dan_room_arris_cable_modem_ds_ch_1_power"},
        {"statistic_id": "sensor.dan_room_arris_cable_modem_ds_ch_2_power"},
    ]

    with (
        patch(
            "custom_components.cable_modem_monitor.dev_tools.er.async_get",
            return_value=_FakeEntityRegistry(entry.entry_id, "dan_room_arris_cable_modem"),
        ),
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=renamed_stats,
        ),
        patch("homeassistant.helpers.recorder.get_instance", return_value=recorder),
    ):
        handler = create_convert_channel_identity_handler(hass)
        result = await handler(_make_mock_call())

    assert result["renamed"] >= 1


async def test_convert_to_number_mode_migrates(mock_runtime_data) -> None:
    """ID-mode stats present + target=number → migrates via _plan_stat_renames_to_number."""
    entry = _make_convert_runtime(mock_runtime_data, target_mode="number")
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    recorder = MagicMock()
    id_mode_stats = [
        {"statistic_id": "sensor.cable_modem_ds_qam_ch_1_power"},
        {"statistic_id": "sensor.cable_modem_ds_qam_ch_2_power"},
    ]

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=id_mode_stats,
        ),
        patch("homeassistant.helpers.recorder.get_instance", return_value=recorder),
    ):
        handler = create_convert_channel_identity_handler(hass)
        result = await handler(_make_mock_call())

    assert result["mode"] == "number"
    assert result["renamed"] >= 1
    hass.async_create_task.assert_called_once()


async def test_convert_with_device_id_resolves_entry(mock_runtime_data) -> None:
    """device_id supplied → handler uses _resolve_config_entry_for_device, not _find_loaded_entry."""
    entry = _make_convert_runtime(mock_runtime_data, target_mode="id")
    hass = MagicMock()

    with (
        patch(
            "custom_components.cable_modem_monitor.dev_tools._resolve_config_entry_for_device",
            return_value=entry,
        ) as mock_resolve,
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        handler = create_convert_channel_identity_handler(hass)
        result = await handler(_make_mock_call(device_id="dev_abc"))

    mock_resolve.assert_called_once_with(hass, "dev_abc")
    # No stats matched → "no migration needed" info path
    assert result["renamed"] == 0


# -----------------------------------------------------------------------
# Internal yaml-builder branches not covered elsewhere
# -----------------------------------------------------------------------


def test_get_channel_info_number_mode_filters_unlocked() -> None:
    """_get_channel_info_number_mode returns only locked channels, sorted."""
    from custom_components.cable_modem_monitor.dev_tools import (
        _get_channel_info_number_mode,
    )

    channels = [
        {"channel_number": 2, "lock_status": "locked"},
        {"channel_number": 1, "lock_status": "locked"},
        {"channel_number": 3, "lock_status": "not_locked"},
    ]
    result = _get_channel_info_number_mode(channels)
    # sorted by channel_number, only locked ones, with empty type string
    assert result == [("", 1), ("", 2)]


def test_get_channel_info_number_mode_treats_missing_lock_status_as_locked() -> None:
    """Missing lock_status is treated as locked per CHANNEL_IDENTIFICATION_SPEC §6."""
    from custom_components.cable_modem_monitor.dev_tools import (
        _get_channel_info_number_mode,
    )

    channels: list[dict[str, Any]] = [
        {"channel_number": 2},
        {"channel_number": 1, "power": -5.0},
        {"channel_number": 3, "lock_status": None},
        {"channel_number": 4, "lock_status": "not_locked"},
    ]
    result = _get_channel_info_number_mode(channels)
    # Missing and explicit-None lock_status included; not_locked excluded
    assert result == [("", 1), ("", 2), ("", 3)]


def test_get_channel_info_number_mode_dispatched_when_identity_is_number() -> None:
    """_get_channel_info routes to _get_channel_info_number_mode when in NUMBER mode."""
    from custom_components.cable_modem_monitor.const import ChannelIdentity
    from custom_components.cable_modem_monitor.dev_tools import _get_channel_info

    modem_data = {
        "downstream": [{"channel_number": 1, "lock_status": "locked"}],
        "upstream": [{"channel_number": 1, "lock_status": "locked"}],
    }
    ds, us = _get_channel_info(modem_data, ChannelIdentity.NUMBER)
    # Empty type string is the position-mode signal
    assert ds == [("", 1)]
    assert us == [("", 1)]


def test_format_channel_label_position_mode() -> None:
    """Empty ch_type → 'Ch <n>' with no type prefix."""
    from custom_components.cable_modem_monitor.dev_tools import _format_channel_label

    assert _format_channel_label(_TEXT, "", 5, "full") == "Ch 5"
    # The format param is ignored in position mode
    assert _format_channel_label(_TEXT, "", 5, "type_id") == "Ch 5"


def test_build_channel_graph_defs_number_mode_omits_channel_type() -> None:
    """NUMBER-mode entity patterns omit the {ch_type} segment."""
    from custom_components.cable_modem_monitor.const import ChannelIdentity
    from custom_components.cable_modem_monitor.dev_tools import (
        _build_channel_graph_defs,
    )

    defs = _build_channel_graph_defs(
        identity_mode=ChannelIdentity.NUMBER,
        downstream_info=[("", 1)],
        upstream_info=[("", 1)],
    )
    patterns = [pattern for (_key, _info, _title, pattern) in defs]
    # Every pattern is a unique ID suffix in the number-mode shape:
    # {dir}_ch_{ch_id}_{metric}, with no channel type segment.
    for p in patterns:
        assert "{ch_type}" not in p
        assert "_ch_{ch_id}" in p


# create_orphaned_statistics_handler
# -----------------------------------------------------------------------


def _make_mock_entry_minimal(mock_runtime_data):
    """Config entry with entry_id, no snapshot required."""
    entry = _make_mock_entry(mock_runtime_data)
    entry.entry_id = "test_entry_id"
    return entry


def _set_ownership(hass: MagicMock, mock_er: MagicMock, registered: list[str], stateful: tuple[str, ...] = ()) -> None:
    """Answer registry and state lookups: an ID is owned when registered or holding a state."""
    # No probe sensor by unique ID, so the prefix comes from entry settings.
    mock_er.return_value.async_get_entity_id.return_value = None
    mock_er.return_value.async_get.side_effect = lambda eid: MagicMock() if eid in registered else None
    hass.states.get.side_effect = lambda eid: MagicMock() if eid in stateful else None


class _FakeRecorder:
    """Recorder stub whose statistic list reflects what was cleared.

    ``stuck`` IDs are accepted but never removed; ``hang_after`` batches
    complete and the next never signals done.
    """

    def __init__(
        self, hass: MagicMock, stat_ids: list[str], stuck: tuple[str, ...] = (), hang_after: int | None = None
    ):
        self._hass = hass
        self._stats = list(stat_ids)
        self._stuck = set(stuck)
        self._hang_after = hang_after
        self.batches: list[list[str]] = []
        hass.loop.call_soon_threadsafe.side_effect = lambda fn: fn()
        self.instance = MagicMock()
        self.instance.async_clear_statistics.side_effect = self._clear

    def _clear(self, ids: list[str], *, on_done=None) -> None:
        if self._hang_after is not None and len(self.batches) >= self._hang_after:
            return
        self.batches.append(list(ids))
        gone = set(ids) - self._stuck
        self._stats = [sid for sid in self._stats if sid not in gone]
        if on_done:
            self._hass.loop.call_soon_threadsafe(on_done)

    async def list_ids(self, _hass) -> list[dict[str, str]]:
        return [{"statistic_id": sid} for sid in self._stats]


async def test_list_orphaned_no_entry_raises() -> None:
    """No loaded entry → handler raises, recorder untouched."""
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []
    handler = create_orphaned_statistics_handler(hass)
    call = _make_mock_call()

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
        ) as mock_list,
        pytest.raises(ServiceValidationError) as exc_info,
    ):
        await handler(call)
    assert exc_info.value.translation_key == "no_modem_configured"

    mock_list.assert_not_called()


async def test_list_orphaned_no_stats_returns_none_found(mock_runtime_data) -> None:
    """No statistics exist for this prefix → count 0."""
    entry = _make_mock_entry_minimal(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]
    handler = create_orphaned_statistics_handler(hass)
    call = _make_mock_call()

    with patch(
        "homeassistant.components.recorder.statistics.async_list_statistic_ids",
        new_callable=AsyncMock,
        return_value=[],
    ):
        result = await handler(call)

    assert result["count"] == 0
    assert "No statistics found" in result["yaml"]


# ┌──────────────────────────────────────┬──────────┬──────────────────────────────────────────────────────┐
# │ scenario                             │ expected │ description                                          │
# ├──────────────────────────────────────┼──────────┼──────────────────────────────────────────────────────┤
# │ all stats have registered entities   │ 0        │ nothing to report                                    │
# │ one stat has no entity               │ 1        │ single orphan in yaml                                │
# │ multiple orphaned                    │ 3        │ all appear, sorted alphabetically                    │
# │ id-mode orphans, position active     │ 2        │ mode-switch scenario                                 │
# │ different prefix entirely excluded   │ 0        │ other integration not counted                        │
# │ prefix boundary — no underscore      │ 0        │ sensor.{prefix}extra excluded (no _ separator)       │
# │ mix: active + orphaned + other pfx   │ 2        │ only orphaned from current prefix in yaml            │
# └──────────────────────────────────────┴──────────┴──────────────────────────────────────────────────────┘
#
# Each case defined as:
#   active_suffixes   — suffixes that ARE registered (f"sensor.{prefix}_{suffix}")
#   orphaned_suffixes — suffixes in stats but NOT registered
#   other_stats       — full stat_ids from unrelated prefixes (excluded by prefix filter)
#   expected_count    — int
#   desc              — test id
#
# fmt: off
LIST_ORPHANED_CASES: list[tuple[list[str], list[str], list[str], int, str]] = [
    (
        ["ds_ch_1_power", "ds_ch_2_power"],
        [],
        [],
        0,
        "all_active",
    ),
    (
        ["ds_ch_1_power"],
        ["ds_qam_ch_21_power"],
        [],
        1,
        "single_orphan",
    ),
    (
        ["ds_ch_1_power"],
        ["ds_qam_ch_21_power", "ds_qam_ch_21_snr", "ds_qam_ch_21_corrected"],
        [],
        3,
        "multiple_orphaned_sorted",
    ),
    (
        ["ds_ch_1_power", "ds_ch_2_power"],      # position-mode active
        ["ds_qam_ch_21_power", "ds_qam_ch_21_snr"],  # id-mode orphans from mode switch
        [],
        2,
        "id_mode_orphans_position_active",
    ),
    (
        ["ds_ch_1_power"],
        [],
        ["sensor.other_integration_sensor", "sensor.totally_different_ds_ch_1_power"],
        0,
        "different_prefix_excluded",
    ),
    (
        ["ds_ch_1_power"],
        [],
        [],
        0,
        "prefix_boundary_no_underscore",
        # sensor.{prefix}extra (no _ after prefix) must NOT be matched —
        # verified by the handler's startswith(f"sensor.{prefix}_") filter
    ),
    (
        ["ds_ch_1_power", "us_ch_1_power"],
        ["ds_qam_ch_21_power", "ds_ofdm_ch_33_snr"],
        ["sensor.other_thing_ds_ch_1_power", "sensor.unrelated_sensor"],
        2,
        "mix_active_orphaned_other_prefix",
    ),
]
# fmt: on


@pytest.mark.parametrize(
    "active_suffixes,orphaned_suffixes,other_stats,expected_count,desc",
    LIST_ORPHANED_CASES,
    ids=[c[4] for c in LIST_ORPHANED_CASES],
)
async def test_list_orphaned_filtering(
    mock_runtime_data,
    active_suffixes: list[str],
    orphaned_suffixes: list[str],
    other_stats: list[str],
    expected_count: int,
    desc: str,
) -> None:
    """Orphan detection correctly filters by prefix, registered entities, and sort order."""
    entry = _make_mock_entry_minimal(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]
    handler = create_orphaned_statistics_handler(hass)
    call = _make_mock_call()

    prefix = _get_entity_prefix(entry)
    stat_ids = (
        [{"statistic_id": f"sensor.{prefix}_{s}"} for s in active_suffixes + orphaned_suffixes]
        + [{"statistic_id": s} for s in other_stats]
        # prefix-boundary probe: a stat that starts with the prefix but lacks the _ separator
        + [{"statistic_id": f"sensor.{prefix}extra_suffix"}]
    )
    registered = [f"sensor.{prefix}_{s}" for s in active_suffixes]

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=stat_ids,
        ),
        patch("homeassistant.helpers.entity_registry.async_get") as mock_er,
    ):
        _set_ownership(hass, mock_er, registered)
        result = await handler(call)

    assert result["count"] == expected_count

    if expected_count == 0:
        assert "action: recorder.purge_entities" not in result["yaml"]
    else:
        # Preview output is a comment block — not a runnable YAML action.
        assert "action: recorder.purge_entities" not in result["yaml"]
        assert "execute: true" in result["yaml"]
        assert "WARNING" in result["yaml"]
        # orphaned entries appear in preview
        for suffix in orphaned_suffixes:
            assert f"sensor.{prefix}_{suffix}" in result["yaml"]
        # active entities excluded
        for suffix in active_suffixes:
            assert f"sensor.{prefix}_{suffix}" not in result["yaml"]
        # other-prefix stats excluded
        for stat in other_stats:
            assert stat not in result["yaml"]
        # prefix boundary: no-underscore stat excluded
        assert f"sensor.{prefix}extra_suffix" not in result["yaml"]


@pytest.mark.asyncio
async def test_list_orphaned_execute_clears_statistics(mock_runtime_data) -> None:
    """execute=True clears in batches of 100 and reports the IDs the recorder no longer lists."""
    entry = _make_mock_entry_minimal(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]
    handler = create_orphaned_statistics_handler(hass)

    prefix = _get_entity_prefix(entry)
    # 150 orphaned stats — spans two internal batches of 100
    orphaned_ids = sorted(f"sensor.{prefix}_ch_{i:03d}_power" for i in range(150))
    recorder = _FakeRecorder(hass, orphaned_ids)

    with (
        patch("homeassistant.components.recorder.statistics.async_list_statistic_ids", side_effect=recorder.list_ids),
        patch("homeassistant.helpers.entity_registry.async_get") as mock_er,
        patch("custom_components.cable_modem_monitor.dev_tools.get_instance", return_value=recorder.instance),
    ):
        _set_ownership(hass, mock_er, [])
        result = await handler(_make_mock_call({"execute": True}))

    assert result["count"] == 150
    assert "Cleared statistics for 150 of 150" in result["yaml"]
    assert [len(b) for b in recorder.batches] == [100, 50]
    assert recorder.batches[0] + recorder.batches[1] == orphaned_ids


# ┌─────────────────────────┬──────────────┬─────────┬────────────────────────────────────────────┐
# │ case                    │ recorder     │ count   │ yaml says                                  │
# ├─────────────────────────┼──────────────┼─────────┼────────────────────────────────────────────┤
# │ an ID the recorder kept │ 1 stuck ID   │ 149     │ Cleared statistics for 149 of 150          │
# │ second batch times out  │ hangs at 2nd │ 100     │ 100 of 150, did not finish, run again      │
# └─────────────────────────┴──────────────┴─────────┴────────────────────────────────────────────┘
#
# fmt: off
PURGE_OUTCOME_CASES = [
    ("one_id_kept",        ("ch_000",), None, 149, ["Cleared statistics for 149 of 150"]),
    ("second_batch_hangs", (),          1,    100, ["100 of 150", "did not finish", "Run it again"]),
]
# fmt: on


@pytest.mark.parametrize(
    "desc,stuck_suffixes,hang_after,expected_count,expected_text",
    PURGE_OUTCOME_CASES,
    ids=[c[0] for c in PURGE_OUTCOME_CASES],
)
async def test_list_orphaned_execute_reports_what_was_cleared(
    mock_runtime_data,
    desc: str,
    stuck_suffixes: tuple[str, ...],
    hang_after: int | None,
    expected_count: int,
    expected_text: list[str],
) -> None:
    """The reported count is what the recorder stopped listing, not what was requested."""
    entry = _make_mock_entry_minimal(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]
    handler = create_orphaned_statistics_handler(hass)

    prefix = _get_entity_prefix(entry)
    orphaned_ids = sorted(f"sensor.{prefix}_ch_{i:03d}_power" for i in range(150))
    stuck = tuple(f"sensor.{prefix}_{s}_power" for s in stuck_suffixes)
    recorder = _FakeRecorder(hass, orphaned_ids, stuck=stuck, hang_after=hang_after)

    with (
        patch("homeassistant.components.recorder.statistics.async_list_statistic_ids", side_effect=recorder.list_ids),
        patch("homeassistant.helpers.entity_registry.async_get") as mock_er,
        patch("custom_components.cable_modem_monitor.dev_tools.get_instance", return_value=recorder.instance),
        patch("custom_components.cable_modem_monitor.dev_tools._CLEAR_BATCH_TIMEOUT_S", 0.01),
    ):
        _set_ownership(hass, mock_er, [])
        result = await handler(_make_mock_call({"execute": True}))

    assert result["count"] == expected_count
    for text in expected_text:
        assert text in result["yaml"]


# A statistic whose ID merely starts with this modem's prefix may belong to
# another integration: someone names a Ping or template sensor "Cable Modem
# ...". Only an ID that no entity owns is an orphan.
#
# ┌──────────────────────────────┬────────────┬───────┬─────────┐
# │ case                         │ registered │ state │ orphan  │
# ├──────────────────────────────┼────────────┼───────┼─────────┤
# │ foreign registered entity    │ yes        │ yes   │ no      │
# │ foreign registered, no state │ yes        │ no    │ no      │
# │ YAML entity, no unique_id    │ no         │ yes   │ no      │
# │ nothing owns it              │ no         │ no    │ yes     │
# └──────────────────────────────┴────────────┴───────┴─────────┘
#
# fmt: off
OWNERSHIP_CASES = [
    ("foreign_registered",          True,  True,  False),
    ("foreign_registered_no_state", True,  False, False),
    ("yaml_entity_state_only",      False, True,  False),
    ("nothing_owns_it",             False, False, True),
]
# fmt: on


@pytest.mark.parametrize(
    "desc,registered,has_state,is_orphan",
    OWNERSHIP_CASES,
    ids=[c[0] for c in OWNERSHIP_CASES],
)
async def test_list_orphaned_needs_no_owner_of_any_integration(
    mock_runtime_data, desc: str, registered: bool, has_state: bool, is_orphan: bool
) -> None:
    """A colliding name owned by another integration is never listed or purged."""
    entry = _make_mock_entry_minimal(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]
    handler = create_orphaned_statistics_handler(hass)

    prefix = _get_entity_prefix(entry)
    colliding = f"sensor.{prefix}_round_trip_time"
    recorder = _FakeRecorder(hass, [colliding])

    with (
        patch("homeassistant.components.recorder.statistics.async_list_statistic_ids", side_effect=recorder.list_ids),
        patch("homeassistant.helpers.entity_registry.async_get") as mock_er,
        patch("custom_components.cable_modem_monitor.dev_tools.get_instance", return_value=recorder.instance),
    ):
        _set_ownership(hass, mock_er, [colliding] if registered else [], (colliding,) if has_state else ())
        result = await handler(_make_mock_call({"execute": True}))

    assert result["count"] == int(is_orphan), result["yaml"]
    assert recorder.batches == ([[colliding]] if is_orphan else [])


# A second modem's statistics are not this entry's orphans.
#
# ENTITY_MODEL_SPEC § Entity Prefix: every prefix option produces
# entity_ids under ``cable_modem_``. So the ``none``-prefix entry's
# ``sensor.cable_modem_`` filter also matches the ``model``-prefix
# entry's ``sensor.cable_modem_tps_2000_`` statistics. Those belong to
# another config entry, so they are absent from this entry's registry
# and land in the orphan set.
#
# This is the documented multi-modem setup, not a corner case: the
# config flow deduplicates on the prefix setting, so two modems must
# use different prefix modes.


def _make_two_modem_entries(mock_runtime_data) -> tuple[MagicMock, MagicMock]:
    """Entry A on the ``none`` prefix, entry B on ``model`` — the documented pairing."""
    entry_a = _make_mock_entry(mock_runtime_data, entry_id="entry_a")
    entry_a.data = {}
    entry_b = _make_mock_entry(mock_runtime_data, entry_id="entry_b")
    entry_b.data = {CONF_ENTITY_PREFIX: EntityPrefix.MODEL}
    return entry_a, entry_b


@pytest.mark.asyncio
async def test_list_orphaned_excludes_a_second_modems_statistics(mock_runtime_data) -> None:
    """A second modem's live statistics are never listed as this entry's orphans."""
    entry_a, entry_b = _make_two_modem_entries(mock_runtime_data)
    prefix_a = _get_entity_prefix(entry_a)
    prefix_b = _get_entity_prefix(entry_b)
    # The collision this test exists for: B's prefix extends A's.
    assert prefix_b.startswith(f"{prefix_a}_")

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry_a, entry_b]
    handler = create_orphaned_statistics_handler(hass)

    a_live = f"sensor.{prefix_a}_ds_ch_1_power"
    a_orphan = f"sensor.{prefix_a}_ds_qam_ch_21_power"
    b_live = [f"sensor.{prefix_b}_ds_ch_1_power", f"sensor.{prefix_b}_ds_ch_2_power"]
    stat_ids = [{"statistic_id": sid} for sid in [a_live, a_orphan, *b_live]]

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=stat_ids,
        ),
        patch("homeassistant.helpers.entity_registry.async_get") as mock_er,
    ):
        _set_ownership(hass, mock_er, [a_live, *b_live])
        result = await handler(_make_mock_call())

    assert result["count"] == 1, "only entry A's own orphan is an orphan"
    assert a_orphan in result["yaml"]
    for sid in b_live:
        assert sid not in result["yaml"], f"{sid} belongs to the other modem"


@pytest.mark.asyncio
async def test_list_orphaned_execute_never_purges_a_second_modems_statistics(mock_runtime_data) -> None:
    """execute=True must not clear statistics belonging to another config entry."""
    entry_a, entry_b = _make_two_modem_entries(mock_runtime_data)
    prefix_a = _get_entity_prefix(entry_a)
    prefix_b = _get_entity_prefix(entry_b)

    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry_a, entry_b]
    handler = create_orphaned_statistics_handler(hass)

    a_orphan = f"sensor.{prefix_a}_ds_qam_ch_21_power"
    b_live = [f"sensor.{prefix_b}_ds_ch_1_power", f"sensor.{prefix_b}_ds_ch_2_power"]
    recorder = _FakeRecorder(hass, [a_orphan, *b_live])

    with (
        patch("homeassistant.components.recorder.statistics.async_list_statistic_ids", side_effect=recorder.list_ids),
        patch("homeassistant.helpers.entity_registry.async_get") as mock_er,
        patch("custom_components.cable_modem_monitor.dev_tools.get_instance", return_value=recorder.instance),
    ):
        _set_ownership(hass, mock_er, b_live)
        result = await handler(_make_mock_call({"execute": True}))

    cleared = [sid for batch in recorder.batches for sid in batch]
    assert cleared == [a_orphan], "purge reached another modem's history"
    assert result["count"] == 1


@pytest.mark.asyncio
async def test_list_orphaned_preview_large_list_shows_execute_hint(mock_runtime_data) -> None:
    """Preview of a large list mentions execute: true and shows partial entity list."""
    entry = _make_mock_entry_minimal(mock_runtime_data)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]
    handler = create_orphaned_statistics_handler(hass)
    call = _make_mock_call()

    prefix = _get_entity_prefix(entry)
    orphaned_ids = [f"sensor.{prefix}_ch_{i:03d}_power" for i in range(150)]
    stat_ids = [{"statistic_id": sid} for sid in orphaned_ids]

    with (
        patch(
            "homeassistant.components.recorder.statistics.async_list_statistic_ids",
            new_callable=AsyncMock,
            return_value=stat_ids,
        ),
        patch("homeassistant.helpers.entity_registry.async_get") as mock_er,
    ):
        _set_ownership(hass, mock_er, [])
        result = await handler(call)

    assert result["count"] == 150
    assert "execute: true" in result["yaml"]
    assert "action: recorder.purge_entities" not in result["yaml"]
    # all 150 entities appear in the preview
    for sid in orphaned_ids:
        assert sid in result["yaml"]
    # output is comment lines only — safe to display, nothing executes
    non_comment_lines = [ln for ln in result["yaml"].splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert non_comment_lines == []
