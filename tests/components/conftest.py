"""Shared fixtures for HA adapter component tests.

Mock boundary: Core I/O (orchestrator, health monitor, config loaders).
All fixtures return realistic but deterministic data for reproducible tests.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from solentlabs.cable_modem_monitor_core.catalog_manager import (
    ModemSummary,
    VariantInfo,
)
from solentlabs.cable_modem_monitor_core.orchestration.models import (
    HealthInfo,
    ModemIdentity,
    ModemSnapshot,
    OrchestratorDiagnostics,
    RestartResult,
)
from solentlabs.cable_modem_monitor_core.orchestration.signals import (
    CollectorSignal,
    ConnectionStatus,
    DocsisStatus,
    HealthStatus,
)

from custom_components.cable_modem_monitor.const import (
    CONF_CHANNEL_IDENTITY,
    CONF_ENTITY_PREFIX,
    CONF_HEALTH_CHECK_INTERVAL,
    CONF_LEGACY_SSL,
    CONF_MANUFACTURER,
    CONF_MODEL,
    CONF_MODEM_DIR,
    CONF_PROTOCOL,
    CONF_SCAN_INTERVAL,
    CONF_SUPPORTS_HEAD,
    CONF_SUPPORTS_ICMP,
    CONF_VARIANT,
    DOMAIN,
    ChannelIdentity,
    EntityPrefix,
)
from custom_components.cable_modem_monitor.coordinator import (
    CableModemRuntimeData,
)
from custom_components.cable_modem_monitor.core.log_buffer import _MONITORED_LOGGERS

# ---------------------------------------------------------------------------
# Canned modem data — realistic minimal set
# ---------------------------------------------------------------------------

MOCK_SYSTEM_INFO: dict[str, Any] = {
    "software_version": "4502.9.016",
    "system_uptime": "2d 5h 30m",
    "downstream_channel_count": 2,
    "upstream_channel_count": 1,
    "total_corrected": 150,
    "total_uncorrected": 3,
    "rate_corrected": 42.0,
    "rate_uncorrected": 0.5,
}

MOCK_DOWNSTREAM: list[dict[str, Any]] = [
    {
        "channel_number": 1,
        "channel_id": 1,
        "channel_type": "qam",
        "lock_status": "locked",
        "frequency": 555000000,
        "power": 2.5,
        "snr": 38.0,
        "corrected": 100,
        "uncorrected": 2,
        "modulation": "256QAM",
    },
    {
        "channel_number": 2,
        "channel_id": 2,
        "channel_type": "ofdm",
        "lock_status": "locked",
        "frequency": 722000000,
        "power": -1.0,
        "snr": 35.5,
        "corrected": 50,
        "uncorrected": 1,
        "modulation": "OFDM",
    },
]

MOCK_UPSTREAM: list[dict[str, Any]] = [
    {
        "channel_number": 1,
        "channel_id": 1,
        "channel_type": "atdma",
        "lock_status": "locked",
        "frequency": 36400000,
        "power": 42.0,
        "modulation": "64QAM",
    },
]

MOCK_MODEM_DATA: dict[str, Any] = {
    "system_info": MOCK_SYSTEM_INFO,
    "downstream": MOCK_DOWNSTREAM,
    "upstream": MOCK_UPSTREAM,
}

MOCK_ENTRY_DATA: dict[str, Any] = {
    "host": "192.168.100.1",
    "username": "admin",
    "password": "password",
    CONF_MANUFACTURER: "Solent Labs",
    CONF_MODEL: "TPS-2000",
    CONF_VARIANT: None,
    CONF_CHANNEL_IDENTITY: ChannelIdentity.ID,
    CONF_ENTITY_PREFIX: EntityPrefix.NONE,
    CONF_MODEM_DIR: "solentlabs/tps-2000",
    CONF_PROTOCOL: "http",
    CONF_LEGACY_SSL: False,
    CONF_SUPPORTS_ICMP: True,
    CONF_SUPPORTS_HEAD: True,
    CONF_SCAN_INTERVAL: 600,
    CONF_HEALTH_CHECK_INTERVAL: 30,
}

MOCK_VALIDATION_RESULT: dict[str, Any] = {
    "protocol": "http",
    "legacy_ssl": False,
    "supports_icmp": True,
    "supports_head": True,
}

# ---------------------------------------------------------------------------
# Stub modem config — for _create_core_components wiring tests
# ---------------------------------------------------------------------------


def _make_stub_modem_config(
    *,
    health_http_probe: bool = True,
    health_supports_icmp: bool = True,
    health_supports_head: bool = True,
    health_config: bool = True,
    hardware: bool = True,
) -> MagicMock:
    """Build a stub ModemConfig with the attributes _create_core_components accesses.

    Args:
        health_http_probe: Value for health.http_probe.
        health_supports_icmp: Value for health.supports_icmp.
        health_supports_head: Value for health.supports_head.
        health_config: If False, config.health is None (no health section).
        hardware: If False, config.hardware is None (no hardware section).
    """
    config = MagicMock()
    config.manufacturer = "Solent Labs"
    config.model = "TPS-2000"
    config.status = "confirmed"

    if hardware:
        config.hardware.docsis_version = "3.0"
        config.hardware.release_date = "2024"
    else:
        config.hardware = None

    if health_config:
        config.health.http_probe = health_http_probe
        config.health.supports_icmp = health_supports_icmp
        config.health.supports_head = health_supports_head
    else:
        config.health = None

    return config


STUB_MODEM_CONFIG = _make_stub_modem_config()

# ---------------------------------------------------------------------------
# Config flow test data — canned catalog entries
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _restore_monitored_loggers() -> Iterator[None]:
    """Restore the diagnostics log buffer's loggers after each test.

    setup_log_buffer attaches a handler to process-global loggers and,
    by design, keeps it across reloads; a test that runs the real setup
    would otherwise leak a filled buffer into later tests.
    """
    saved = {name: (logging.getLogger(name).level, logging.getLogger(name).handlers[:]) for name in _MONITORED_LOGGERS}
    yield
    for name, (level, handlers) in saved.items():
        logger = logging.getLogger(name)
        logger.level = level
        logger.handlers = list(handlers)


FAKE_CATALOG = Path("/fake/catalog")

MOCK_SUMMARIES: list[ModemSummary] = [
    ModemSummary(
        manufacturer="Solent Labs",
        model="TPS-2000",
        default_host="192.168.100.1",
        auth_strategy="none",
        status="confirmed",
        path=FAKE_CATALOG / "solentlabs" / "tps-2000",
    ),
    ModemSummary(
        manufacturer="Solent Labs",
        model="TPS-3000",
        default_host="192.168.100.1",
        auth_strategy="basic",
        status="confirmed",
        path=FAKE_CATALOG / "solentlabs" / "tps-3000",
    ),
]

_TPS2000_DIR = FAKE_CATALOG / "solentlabs" / "tps-2000"
_TPS3000_DIR = FAKE_CATALOG / "solentlabs" / "tps-3000"

MOCK_SINGLE_VARIANT: list[VariantInfo] = [
    VariantInfo(name=None, auth_strategy="none", path=_TPS2000_DIR / "modem.yaml"),
]

MOCK_MULTI_VARIANTS: list[VariantInfo] = [
    VariantInfo(name=None, auth_strategy="basic", isps=["ISP-A"], path=_TPS3000_DIR / "modem.yaml"),
    VariantInfo(name="v2", auth_strategy="form_nonce", isps=["ISP-B"], path=_TPS3000_DIR / "modem-v2.yaml"),
]


# ---------------------------------------------------------------------------
# Core model fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_modem_identity() -> ModemIdentity:
    """A generic ModemIdentity (no real modem names)."""
    return ModemIdentity(
        manufacturer="Solent Labs",
        model="TPS-2000",
        docsis_version="3.0",
        release_date="2024",
        status="confirmed",
    )


@pytest.fixture
def mock_health_info() -> HealthInfo:
    """A healthy HealthInfo."""
    return HealthInfo(
        health_status=HealthStatus.RESPONSIVE,
        icmp_latency_ms=2.5,
        http_latency_ms=15.0,
    )


@pytest.fixture
def mock_modem_snapshot(mock_health_info: HealthInfo) -> ModemSnapshot:
    """A complete ModemSnapshot with modem data."""
    return ModemSnapshot(
        connection_status=ConnectionStatus.ONLINE,
        docsis_status=DocsisStatus.OPERATIONAL,
        modem_data=MOCK_MODEM_DATA,
        health_info=mock_health_info,
        collector_signal=CollectorSignal.OK,
    )


@pytest.fixture
def mock_orchestrator_diagnostics() -> OrchestratorDiagnostics:
    """Orchestrator diagnostics snapshot."""
    return OrchestratorDiagnostics(
        poll_duration=1.5,
        auth_failure_streak=0,
        circuit_breaker_open=False,
        session_is_valid=True,
        last_poll_at="2026-05-01T12:00:00+00:00",
    )


# ---------------------------------------------------------------------------
# Mock Core components
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_orchestrator(
    mock_modem_snapshot: ModemSnapshot,
    mock_orchestrator_diagnostics: OrchestratorDiagnostics,
) -> MagicMock:
    """A mock Orchestrator that returns canned data."""
    orch = MagicMock()
    orch.get_modem_data.return_value = mock_modem_snapshot
    orch.supports_restart = True
    orch.diagnostics.return_value = mock_orchestrator_diagnostics
    orch.restart.return_value = RestartResult(
        success=True,
        elapsed_seconds=3.5,
    )
    orch.reset_connectivity.return_value = None
    return orch


@pytest.fixture
def mock_health_monitor(mock_health_info: HealthInfo) -> MagicMock:
    """A mock HealthMonitor that returns canned data."""
    monitor = MagicMock()
    monitor.ping.return_value = mock_health_info
    return monitor


# ---------------------------------------------------------------------------
# HA integration fixtures
# ---------------------------------------------------------------------------


_COMMON_EN = json.loads(
    (Path(__file__).resolve().parents[2] / "custom_components/cable_modem_monitor/strings.json").read_text(
        encoding="utf-8"
    )
)["common"]


@pytest.fixture
def english_notification_text() -> Iterator[None]:
    """Serve notification text as HA's loader would on an English server, for tests whose hass is a mock.

    A MagicMock hass cannot load translation files; test_notifications.py
    covers the real loader.
    """
    flat = {f"component.{DOMAIN}.common.{key}": text for key, text in _COMMON_EN.items()}
    with patch(
        "custom_components.cable_modem_monitor.notifications.async_get_translations",
        AsyncMock(return_value=flat),
    ):
        yield


@pytest.fixture
def mock_data_coordinator(mock_modem_snapshot: ModemSnapshot) -> MagicMock:
    """A mock DataUpdateCoordinator for modem data."""
    coord = MagicMock()
    coord.data = mock_modem_snapshot
    coord.last_update_success = True
    coord.last_exception = None
    coord.update_interval = "0:10:00"
    # A mocked hass never runs the task; close the coroutine so it is not left unawaited.
    coord.hass.async_create_task.side_effect = lambda coro, *_: coro.close()
    return coord


@pytest.fixture
def mock_health_coordinator(mock_health_info: HealthInfo) -> MagicMock:
    """A mock DataUpdateCoordinator for health probes."""
    coord = MagicMock()
    coord.data = mock_health_info
    coord.last_update_success = True
    coord.update_interval = "0:00:30"
    return coord


@pytest.fixture
def mock_runtime_data(
    mock_orchestrator: MagicMock,
    mock_health_monitor: MagicMock,
    mock_modem_identity: ModemIdentity,
    mock_data_coordinator: MagicMock,
    mock_health_coordinator: MagicMock,
) -> CableModemRuntimeData:
    """Runtime data with mock coordinators.

    Coordinators are injected as fixtures so tests can receive them
    directly (typed as MagicMock) for assertions — no type: ignore
    casts needed.
    """
    return CableModemRuntimeData(
        data_coordinator=mock_data_coordinator,
        health_coordinator=mock_health_coordinator,
        orchestrator=mock_orchestrator,
        health_monitor=mock_health_monitor,
        modem_identity=mock_modem_identity,
    )


async def start_add_modem(hass: HomeAssistant) -> Any:
    """Open the setup flow and choose "Add modem": returns the manufacturer step (CONFIG_FLOW_SPEC § Steps)."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    flow_id = result["flow_id"]
    return await hass.config_entries.flow.async_configure(flow_id, user_input={"next_step_id": "manufacturer"})
