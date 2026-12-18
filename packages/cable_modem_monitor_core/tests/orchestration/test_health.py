"""Tests for HealthMonitor — lightweight modem probes.

Covers ICMP + TCP + HTTP HEAD probes, probe configurations, status
derivation, logging, and collection evidence (TCP/HEAD probe
suppression). Status derivation uses ICMP + TCP. HEAD is a
latency-only signal that populates http_latency_ms only when the
modem advertises supports_head=True; GET-only modems skip the HEAD
probe entirely (no fallback to GET — its bimodal cold/warm timing
would corrupt the metric).

Use case coverage:
- UC-50: Normal health check — both probes
- UC-53: Outage detection between data polls
- UC-54: ICMP blocked network; a host that can send no ICMP is not blocked
- UC-55: Degraded — TCP fails, ICMP succeeds
- UC-56: Both probes disabled
- UC-57: Health during restart — independent
- UC-58, UC-59: TCP/HEAD skipped only while a collection is active
- UC-59a: ICMP failure forces the TCP probe past the skip gate
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests
from solentlabs.cable_modem_monitor_core.orchestration.models import HealthInfo
from solentlabs.cable_modem_monitor_core.orchestration.modem_health import HealthMonitor
from solentlabs.cable_modem_monitor_core.orchestration.signals import HealthStatus

# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

_MODULE = "solentlabs.cable_modem_monitor_core.orchestration.modem_health"


@pytest.fixture(autouse=True)
def _mock_tcp_socket():
    """Mock socket.create_connection for TCP probe in all health tests.

    Returns a mock socket instantly so TCP connect time is ~0ms.
    Server latency ~ response.elapsed (negligible subtraction).
    """
    mock_sock = MagicMock()
    with patch(f"{_MODULE}.socket.create_connection", return_value=mock_sock):
        yield


@pytest.fixture(autouse=True)
def _icmp_available():
    """Treat the test host as able to send ICMP, so probes reach the mocked echo."""
    with patch(f"{_MODULE}.icmp_available", return_value=True):
        yield


def _make_monitor(
    *,
    supports_icmp: bool = True,
    supports_head: bool = True,
    http_probe: bool = True,
    legacy_ssl: bool = False,
    timeout: int = 5,
) -> tuple[HealthMonitor, MagicMock]:
    """Build a HealthMonitor with a mocked session.

    Patches create_session during construction so no real HTTP session
    is created. Returns the monitor and the mock session so tests can
    set up .head/.get return values with proper typing.
    """
    with patch(f"{_MODULE}.create_session") as mock_cs:
        mock_session = MagicMock()
        mock_cs.return_value = mock_session
        monitor = HealthMonitor(
            base_url="http://192.168.100.1",
            model="T100",
            supports_icmp=supports_icmp,
            supports_head=supports_head,
            http_probe=http_probe,
            legacy_ssl=legacy_ssl,
            timeout=timeout,
        )
    return monitor, mock_session


def _mock_ping_success(latency_ms: float = 4.12) -> tuple[bool, float | None]:
    """Build an icmp.echo result for a reply."""
    return True, latency_ms


def _mock_ping_failure() -> tuple[bool, float | None]:
    """Build an icmp.echo result for no reply."""
    return False, None


def _mock_http_response(latency_s: float = 0.012) -> MagicMock:
    """Build a requests response for a successful HTTP probe."""
    response = MagicMock()
    response.status_code = 200
    from datetime import timedelta

    response.elapsed = timedelta(seconds=latency_s)
    return response


# ------------------------------------------------------------------
# URL host extraction
# ------------------------------------------------------------------


# ┌──────────────────────────────────────┬───────────────────┬─────────────┐
# │ url                                  │ expected          │ description │
# ├──────────────────────────────────────┼───────────────────┼─────────────┤
# │ "http://192.168.100.1"               │ "192.168.100.1"   │ ip_no_port  │
# │ "http://192.168.100.1:8080"          │ "192.168.100.1"   │ ip_with_port│
# │ "https://modem.local/path"           │ "modem.local"     │ hostname    │
# │ "http://10.0.0.1/"                   │ "10.0.0.1"        │ trailing_sl │
# └──────────────────────────────────────┴───────────────────┴─────────────┘
#
# fmt: off
HOST_CASES = [
    ("http://192.168.100.1",      "192.168.100.1", "ip_no_port"),
    ("http://192.168.100.1:8080", "192.168.100.1", "ip_with_port"),
    ("https://modem.local/path",  "modem.local",   "hostname"),
    ("http://10.0.0.1/",          "10.0.0.1",      "trailing_slash"),
]
# fmt: on


@pytest.mark.parametrize(
    "url, expected, _desc",
    HOST_CASES,
    ids=[c[2] for c in HOST_CASES],
)
def test_extract_host(url: str, expected: str, _desc: str) -> None:
    """Verify host extraction from URLs."""
    assert HealthMonitor._extract_host(url) == expected


# ------------------------------------------------------------------
# URL port extraction
# ------------------------------------------------------------------


# ┌──────────────────────────────────────┬──────────┬─────────────┐
# │ url                                  │ expected │ description │
# ├──────────────────────────────────────┼──────────┼─────────────┤
# │ "http://192.168.100.1"               │ 80       │ http_default│
# │ "https://192.168.100.1"              │ 443      │ https_def   │
# │ "http://192.168.100.1:8080"          │ 8080     │ custom_port │
# │ "https://modem.local:9443/path"      │ 9443     │ https_custom│
# │ "http://10.0.0.1/"                   │ 80       │ trailing_sl │
# └──────────────────────────────────────┴──────────┴─────────────┘
#
# fmt: off
PORT_CASES = [
    ("http://192.168.100.1",          80,   "http_default"),
    ("https://192.168.100.1",         443,  "https_default"),
    ("http://192.168.100.1:8080",     8080, "custom_port"),
    ("https://modem.local:9443/path", 9443, "https_custom_port"),
    ("http://10.0.0.1/",              80,   "trailing_slash"),
    ("192.168.100.1",                 80,   "no_scheme"),
]
# fmt: on


@pytest.mark.parametrize(
    "url, expected, _desc",
    PORT_CASES,
    ids=[c[2] for c in PORT_CASES],
)
def test_extract_port(url: str, expected: int, _desc: str) -> None:
    """Verify port extraction from URLs."""
    assert HealthMonitor._extract_port(url) == expected


# ------------------------------------------------------------------
# Session creation
# ------------------------------------------------------------------


class TestSessionCreation:
    """Verify HealthMonitor creates session with correct SSL config."""

    def test_default_session(self) -> None:
        """Default construction passes legacy_ssl=False."""
        with patch(f"{_MODULE}.create_session") as mock_cs:
            mock_cs.return_value = MagicMock()
            HealthMonitor(base_url="http://192.168.100.1")
            mock_cs.assert_called_once_with(legacy_ssl=False)

    def test_legacy_ssl_session(self) -> None:
        """legacy_ssl=True is forwarded to create_session."""
        with patch(f"{_MODULE}.create_session") as mock_cs:
            mock_cs.return_value = MagicMock()
            HealthMonitor(base_url="https://192.168.100.1", legacy_ssl=True)
            mock_cs.assert_called_once_with(legacy_ssl=True)


# ------------------------------------------------------------------
# UC-50: Normal health check — both probes
# ------------------------------------------------------------------


class TestUC50BothProbes:
    """Both ICMP and HTTP probes run and succeed."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_both_pass(self, mock_echo: MagicMock) -> None:
        """ICMP + HTTP both succeed → RESPONSIVE."""
        mock_echo.return_value = _mock_ping_success(4.0)

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response(0.012)
        # A fixed TCP time: the real clock around the mocked socket varies with load.
        with patch.object(monitor, "_measure_tcp_connect", return_value=0.0):
            info = monitor.ping()

        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.icmp_latency_ms == 4.0
        assert info.http_latency_ms == pytest.approx(12.0, abs=0.1)

    @patch(f"{_MODULE}.icmp_echo")
    def test_latest_property(self, mock_echo: MagicMock) -> None:
        """ping() result accessible via latest property."""
        mock_echo.return_value = _mock_ping_success()

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        info = monitor.ping()

        assert monitor.latest is info

    def test_latest_default(self) -> None:
        """latest returns UNKNOWN before first ping()."""
        monitor, session = _make_monitor()
        assert monitor.latest.health_status == HealthStatus.UNKNOWN

    @patch(f"{_MODULE}.icmp_echo")
    def test_no_head_probe_when_unsupported(self, mock_echo: MagicMock) -> None:
        """supports_head=False → HEAD is skipped entirely (no GET fallback).

        TCP probe still runs as the L4 reachability signal, and status
        derivation succeeds via ICMP + TCP. http_latency_ms remains None
        because GET timing is bimodal on most embedded modems and would
        corrupt the metric.
        """
        mock_echo.return_value = _mock_ping_success()

        monitor, session = _make_monitor(supports_head=False)
        info = monitor.ping()

        session.head.assert_not_called()
        session.get.assert_not_called()
        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.http_latency_ms is None
        assert info.tcp_latency_ms is not None

    @patch(f"{_MODULE}.icmp_echo")
    def test_http_probe_does_not_follow_redirects(self, mock_echo: MagicMock) -> None:
        """HTTP probe uses allow_redirects=False — any response is alive."""
        mock_echo.return_value = _mock_ping_success()

        redirect_response = _mock_http_response(0.005)
        redirect_response.status_code = 302

        monitor, session = _make_monitor()
        session.head.return_value = redirect_response
        with patch.object(monitor, "_measure_tcp_connect", return_value=0.0):
            info = monitor.ping()

        session.head.assert_called_once_with(
            "http://192.168.100.1",
            timeout=5,
            allow_redirects=False,
        )
        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.http_latency_ms == pytest.approx(5.0, abs=0.1)


# ------------------------------------------------------------------
# UC-53: Outage detection between data polls
# ------------------------------------------------------------------


class TestUC53OutageDetection:
    """Health probes detect outage between data polls."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_detects_modem_down(self, mock_echo: MagicMock) -> None:
        """ICMP + TCP both fail → UNRESPONSIVE."""
        mock_echo.return_value = _mock_ping_failure()

        monitor, session = _make_monitor()
        session.head.side_effect = requests.ConnectionError("refused")
        with patch(
            f"{_MODULE}.socket.create_connection",
            side_effect=OSError("refused"),
        ):
            info = monitor.ping()

        assert info.health_status == HealthStatus.UNRESPONSIVE
        assert info.icmp_latency_ms is None
        assert info.tcp_latency_ms is None
        assert info.http_latency_ms is None


# ------------------------------------------------------------------
# UC-54: ICMP blocked network
# ------------------------------------------------------------------


class TestUC54ICMPBlocked:
    """Network blocks ICMP but TCP works."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_icmp_fail_tcp_pass(self, mock_echo: MagicMock) -> None:
        """ICMP fails + TCP succeeds → ICMP_BLOCKED."""
        mock_echo.return_value = _mock_ping_failure()

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        info = monitor.ping()

        assert info.health_status == HealthStatus.ICMP_BLOCKED

    @patch(f"{_MODULE}.icmp_echo")
    def test_host_without_icmp_is_not_blocked(self, mock_echo: MagicMock) -> None:
        """An entry stored with ICMP on a host that can send none: ICMP not run, status from TCP."""
        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        with patch(f"{_MODULE}.icmp_available", return_value=False):
            info = monitor.ping()

        mock_echo.assert_not_called()
        assert info.icmp_latency_ms is None
        assert info.health_status == HealthStatus.RESPONSIVE


# ------------------------------------------------------------------
# UC-55: Degraded — TCP fails, ICMP succeeds
# ------------------------------------------------------------------


class TestUC55Degraded:
    """ICMP works but TCP fails (modem L4 stack not accepting).

    HTTP failures alone no longer affect status — the slow poll catches
    application-layer issues. DEGRADED specifically means L3 reachable
    but L4 unreachable.
    """

    @patch(f"{_MODULE}.icmp_echo")
    def test_icmp_pass_tcp_fail(self, mock_echo: MagicMock) -> None:
        """ICMP succeeds + TCP fails → DEGRADED."""
        mock_echo.return_value = _mock_ping_success(4.0)

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        with patch(
            f"{_MODULE}.socket.create_connection",
            side_effect=OSError("refused"),
        ):
            info = monitor.ping()

        assert info.health_status == HealthStatus.DEGRADED
        assert info.icmp_latency_ms == 4.0
        assert info.tcp_latency_ms is None


# ------------------------------------------------------------------
# UC-56: Both probes disabled
# ------------------------------------------------------------------


class TestUC56NeitherProbe:
    """No probes enabled → UNKNOWN."""

    def test_no_probes(self) -> None:
        """supports_icmp=False + http_probe=False → UNKNOWN."""
        monitor, session = _make_monitor(supports_icmp=False, http_probe=False)
        info = monitor.ping()

        assert info.health_status == HealthStatus.UNKNOWN
        assert info.icmp_latency_ms is None
        assert info.http_latency_ms is None


# ------------------------------------------------------------------
# UC-57: Health during restart — independent
# ------------------------------------------------------------------


class TestUC57HealthDuringRestart:
    """Health checks continue independently during restart."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_ping_works_independently(self, mock_echo: MagicMock) -> None:
        """ping() works regardless of restart state (stateless probes)."""
        mock_echo.return_value = _mock_ping_failure()

        monitor, session = _make_monitor()
        session.head.side_effect = requests.ConnectionError("refused")
        with patch(
            f"{_MODULE}.socket.create_connection",
            side_effect=OSError("refused"),
        ):
            info = monitor.ping()

        assert info.health_status == HealthStatus.UNRESPONSIVE


# ------------------------------------------------------------------
# TCP-only mode (supports_icmp=False)
# ------------------------------------------------------------------


class TestTCPOnlyMode:
    """Only TCP probe runs for L4 reachability when ICMP is not supported.

    HTTP HEAD may also run as a latency-only signal but does not affect
    status derivation.
    """

    @patch(f"{_MODULE}.icmp_echo")
    def test_tcp_pass(self, mock_echo: MagicMock) -> None:
        """TCP succeeds (ICMP disabled) → RESPONSIVE."""
        monitor, session = _make_monitor(supports_icmp=False)
        session.head.return_value = _mock_http_response()
        info = monitor.ping()

        mock_echo.assert_not_called()
        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.tcp_latency_ms is not None

    def test_tcp_fail(self) -> None:
        """TCP fails (ICMP disabled) → UNRESPONSIVE."""
        monitor, session = _make_monitor(supports_icmp=False)
        session.head.side_effect = requests.Timeout("timeout")
        with patch(
            f"{_MODULE}.socket.create_connection",
            side_effect=OSError("refused"),
        ):
            info = monitor.ping()

        assert info.health_status == HealthStatus.UNRESPONSIVE


# ------------------------------------------------------------------
# ICMP-only mode (http_probe=False)
# ------------------------------------------------------------------


class TestICMPOnlyMode:
    """Only ICMP runs when HTTP probe is disabled."""

    @pytest.mark.parametrize("http_probe", [True, False])
    def test_http_probe_exposed(self, http_probe: bool) -> None:
        """Consumers read http_probe to skip TCP and HTTP latency entities."""
        monitor, _ = _make_monitor(http_probe=http_probe)
        assert monitor.http_probe is http_probe

    @patch(f"{_MODULE}.icmp_echo")
    def test_icmp_pass(self, mock_echo: MagicMock) -> None:
        """ICMP only, passes → RESPONSIVE."""
        mock_echo.return_value = _mock_ping_success()

        monitor, session = _make_monitor(http_probe=False)
        info = monitor.ping()

        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.http_latency_ms is None

    @patch(f"{_MODULE}.icmp_echo")
    def test_icmp_fail(self, mock_echo: MagicMock) -> None:
        """ICMP only, fails → UNRESPONSIVE."""
        mock_echo.return_value = _mock_ping_failure()

        monitor, session = _make_monitor(http_probe=False)
        info = monitor.ping()

        assert info.health_status == HealthStatus.UNRESPONSIVE


# ------------------------------------------------------------------
# ICMP error handling
# ------------------------------------------------------------------


class TestICMPErrorHandling:
    """The health probe maps icmp.echo results; errors are handled inside icmp.echo (test_icmp.py)."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_no_reply(self, mock_echo: MagicMock) -> None:
        """No reply (timeout, missing command, socket error) → probe fails gracefully."""
        mock_echo.return_value = _mock_ping_failure()

        monitor, session = _make_monitor(supports_icmp=True, http_probe=False, timeout=7)
        info = monitor.ping()

        assert info.icmp_latency_ms is None
        assert info.health_status == HealthStatus.UNRESPONSIVE
        mock_echo.assert_called_once_with("192.168.100.1", timeout=7)

    @patch(f"{_MODULE}.icmp_echo")
    def test_reply_without_latency(self, mock_echo: MagicMock) -> None:
        """A reply whose round-trip time could not be read → success with no latency."""
        mock_echo.return_value = (True, None)

        monitor, session = _make_monitor(supports_icmp=True, http_probe=False)
        info = monitor.ping()

        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.icmp_latency_ms is None


# ------------------------------------------------------------------
# Logging
# ------------------------------------------------------------------


class TestHealthLogging:
    """Verify logging contract."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_first_responsive_logs_info(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """First RESPONSIVE check (status transition) logs at INFO."""
        mock_echo.return_value = _mock_ping_success(4.0)

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        with caplog.at_level("INFO"):
            monitor.ping()

        assert "Health check [T100]: responsive" in caplog.text

    @patch(f"{_MODULE}.icmp_echo")
    def test_routine_responsive_logs_debug(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Repeated RESPONSIVE checks (no transition) log at DEBUG."""
        mock_echo.return_value = _mock_ping_success(4.0)

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        monitor.ping()  # first check — transitions UNKNOWN → RESPONSIVE

        caplog.clear()
        with caplog.at_level("DEBUG"):
            monitor.ping()  # second check — still RESPONSIVE

        assert "Health check [T100]: responsive" in caplog.text
        # Verify it was DEBUG, not INFO
        for record in caplog.records:
            if "Health check:" in record.message:
                assert record.levelname == "DEBUG"

    @patch(f"{_MODULE}.icmp_echo")
    def test_degraded_logs_warning(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """DEGRADED logs at WARNING level (ICMP ok, TCP fails)."""
        mock_echo.return_value = _mock_ping_success()

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        with (
            patch(
                f"{_MODULE}.socket.create_connection",
                side_effect=OSError("refused"),
            ),
            caplog.at_level("WARNING"),
        ):
            monitor.ping()

        assert "Health check [T100]: degraded" in caplog.text

    @patch(f"{_MODULE}.icmp_echo")
    def test_unresponsive_logs_warning(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """UNRESPONSIVE logs at WARNING level (ICMP and TCP both fail)."""
        mock_echo.return_value = _mock_ping_failure()

        monitor, session = _make_monitor()
        session.head.side_effect = requests.ConnectionError("refused")
        with (
            patch(
                f"{_MODULE}.socket.create_connection",
                side_effect=OSError("refused"),
            ),
            caplog.at_level("WARNING"),
        ):
            monitor.ping()

        assert "Health check [T100]: unresponsive" in caplog.text


# ------------------------------------------------------------------
# Collection evidence — HTTP probe suppression
#
# See ORCHESTRATION_SPEC.md § HealthMonitor / Collection Evidence.
# The orchestrator signals collection start/end; the health monitor
# skips the TCP/HEAD probes only while a collection is active. A
# completed collection does not suppress the next ping. ICMP always runs.
# ------------------------------------------------------------------

# Status derivation matrix with collection evidence.
#
# An ICMP failure forces the TCP probe past the skip gate (UC-59a) —
# the autouse socket mock makes the forced probe succeed, so the
# icmp=fail rows confirm ICMP_BLOCKED with a real TCP measurement.
#
# ┌─────────────────────┬──────────┬──────────────┬────────────┬────────────┬──────────────────┐
# │ evidence_state      │ icmp     │ status       │ http_calls │ tcp_probed │ description      │
# ├─────────────────────┼──────────┼──────────────┼────────────┼────────────┼──────────────────┤
# │ active              │ pass     │ RESPONSIVE   │ 0          │ no         │ active_icmp_pass │
# │ active              │ fail     │ ICMP_BLOCKED │ 0          │ forced     │ active_icmp_fail │
# │ active              │ disabled │ RESPONSIVE   │ 0          │ no         │ active_no_icmp   │
# │ recent_success      │ pass     │ RESPONSIVE   │ 1          │ normal     │ recent_icmp_pass │
# │ recent_success      │ fail     │ ICMP_BLOCKED │ 1          │ normal     │ recent_icmp_fail │
# │ failed_collection   │ pass     │ RESPONSIVE   │ 1          │ normal     │ failed_icmp_pass │
# │ no_evidence         │ pass     │ RESPONSIVE   │ 1          │ normal     │ none_icmp_pass   │
# └─────────────────────┴──────────┴──────────────┴────────────┴────────────┴──────────────────┘
#
# fmt: off
EVIDENCE_CASES = [
    ("active",            "pass",     HealthStatus.RESPONSIVE,   0, False, "active_icmp_pass"),
    ("active",            "fail",     HealthStatus.ICMP_BLOCKED, 0, True,  "active_icmp_fail"),
    ("active",            "disabled", HealthStatus.RESPONSIVE,   0, False, "active_no_icmp"),
    ("recent_success",    "pass",     HealthStatus.RESPONSIVE,   1, True,  "recent_icmp_pass"),
    ("recent_success",    "fail",     HealthStatus.ICMP_BLOCKED, 1, True,  "recent_icmp_fail"),
    ("failed_collection", "pass",     HealthStatus.RESPONSIVE,   1, True,  "failed_icmp_pass"),
    ("no_evidence",       "pass",     HealthStatus.RESPONSIVE,   1, True,  "none_icmp_pass"),
]
# fmt: on


def _setup_evidence(
    monitor: HealthMonitor,
    session: MagicMock,
    state: str,
) -> None:
    """Apply collection evidence state to the monitor.

    All states that expect HTTP suppression require a prior ping()
    to establish a baseline — the first ping never skips HTTP so
    consumers get at least one real measurement.
    """
    if state == "active":
        session.head.return_value = _mock_http_response()
        monitor.ping()  # establish baseline
        session.head.reset_mock()
        monitor.record_collection_start()
    elif state == "recent_success":
        session.head.return_value = _mock_http_response()
        monitor.ping()  # establish baseline
        session.head.reset_mock()
        monitor.record_collection_start()
        monitor.record_collection_end(success=True)
    elif state == "failed_collection":
        monitor.record_collection_start()
        monitor.record_collection_end(success=False)
    # no_evidence: nothing to do


@pytest.mark.parametrize(
    "evidence_state, icmp, expected_status, http_calls, tcp_probed, _desc",
    EVIDENCE_CASES,
    ids=[c[5] for c in EVIDENCE_CASES],
)
@patch(f"{_MODULE}.icmp_echo")
def test_collection_evidence_matrix(
    mock_echo: MagicMock,
    evidence_state: str,
    icmp: str,
    expected_status: HealthStatus,
    http_calls: int,
    tcp_probed: bool,
    _desc: str,
) -> None:
    """Verify HTTP probe suppression and status derivation with collection evidence."""
    # ICMP setup
    if icmp == "disabled":
        monitor, session = _make_monitor(supports_icmp=False)
    elif icmp == "pass":
        mock_echo.return_value = _mock_ping_success(1.5)
        monitor, session = _make_monitor()
    else:
        mock_echo.return_value = _mock_ping_failure()
        monitor, session = _make_monitor()

    # Evidence setup
    _setup_evidence(monitor, session, evidence_state)

    # HTTP response for cases where the probe should run
    if http_calls > 0:
        session.head.return_value = _mock_http_response()

    info = monitor.ping()

    assert info.health_status == expected_status
    assert session.head.call_count == http_calls
    assert (info.tcp_latency_ms is not None) == tcp_probed
    if http_calls == 0:
        assert info.http_latency_ms is None
    else:
        assert info.http_latency_ms is not None


# ------------------------------------------------------------------
# Collection evidence — behavioral tests (multi-step, stay inline)
# ------------------------------------------------------------------


class TestCollectionEvidenceBehavior:
    """Multi-step behavioral tests for collection evidence lifecycle."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_every_ping_probes_when_a_poll_lands_between_pings(self, mock_echo: MagicMock) -> None:
        """Health interval >= poll interval: every ping still measures TCP and HEAD live."""
        # A poll completes between every pair of pings at this cadence. A
        # skip keyed on "collection since the last ping" froze the latency
        # sensors at the startup reading (MB7621 soak, 1h/1h intervals).
        mock_echo.return_value = _mock_ping_success()
        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        monitor.ping()  # baseline

        for _ in range(3):
            monitor.record_collection_start()
            monitor.record_collection_end(success=True)
            session.head.reset_mock()
            info = monitor.ping()
            assert session.head.call_count == 1
            assert info.tcp_latency_ms is not None
            assert info.http_latency_ms is not None

    @patch(f"{_MODULE}.icmp_echo")
    def test_tcp_failure_right_after_poll_is_degraded(self, mock_echo: MagicMock) -> None:
        """A live TCP failure after a successful poll reads DEGRADED; the newer reading wins."""
        mock_echo.return_value = _mock_ping_success()
        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        monitor.ping()  # baseline
        monitor.record_collection_start()
        monitor.record_collection_end(success=True)

        with patch(f"{_MODULE}.socket.create_connection", side_effect=OSError("refused")):
            info = monitor.ping()

        assert info.health_status == HealthStatus.DEGRADED

    @patch(f"{_MODULE}.icmp_echo")
    def test_collection_end_clears_active_flag(self, mock_echo: MagicMock) -> None:
        """record_collection_end(False) clears active flag; HTTP runs normally."""
        mock_echo.return_value = _mock_ping_success()

        monitor, session = _make_monitor()
        monitor.record_collection_start()
        monitor.record_collection_end(success=False)

        session.head.return_value = _mock_http_response()
        info = monitor.ping()

        session.head.assert_called_once()
        assert info.http_latency_ms is not None

    @patch(f"{_MODULE}.icmp_echo")
    def test_http_disabled_ignores_evidence(self, mock_echo: MagicMock) -> None:
        """http_probe=False — evidence has no effect on already-disabled probe."""
        mock_echo.return_value = _mock_ping_success()

        monitor, session = _make_monitor(http_probe=False)
        monitor.record_collection_start()
        info = monitor.ping()

        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.http_latency_ms is None

    @patch(f"{_MODULE}.icmp_echo")
    def test_first_ping_never_skips_http(self, mock_echo: MagicMock) -> None:
        """First ping always runs HTTP — consumers need a real baseline."""
        mock_echo.return_value = _mock_ping_success()

        monitor, session = _make_monitor()
        monitor.record_collection_start()

        session.head.return_value = _mock_http_response()
        info = monitor.ping()

        session.head.assert_called_once()
        assert info.http_latency_ms is not None

    @patch(f"{_MODULE}.icmp_echo")
    def test_logs_skipped_active(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Log detail shows 'TCP/HEAD skipped' when collection suppresses probes."""
        mock_echo.return_value = _mock_ping_success(1.5)

        monitor, session = _make_monitor()

        # Baseline ping
        session.head.return_value = _mock_http_response()
        monitor.ping()

        monitor.record_collection_start()

        with caplog.at_level("DEBUG"):
            monitor.ping()

        assert "TCP/HEAD skipped (collection active)" in caplog.text

    @patch(f"{_MODULE}.icmp_echo")
    def test_completed_collection_logs_no_skip(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A ping after a completed collection logs live probes, not a skip."""
        mock_echo.return_value = _mock_ping_success(1.5)

        monitor, session = _make_monitor()

        # Baseline ping
        session.head.return_value = _mock_http_response()
        monitor.ping()

        # Collection completes (not active — already ended)
        monitor.record_collection_start()
        monitor.record_collection_end(success=True)

        with caplog.at_level("DEBUG"):
            monitor.ping()

        assert "skipped" not in caplog.text


# ------------------------------------------------------------------
# Collection evidence — ICMP contradiction override (UC-59a)
#
# An in-flight collection is not yet proof of anything; a failing ICMP
# probe is a current observation. The override forces the TCP probe
# past the skip gate so status derivation uses a live reading instead
# of fabricating tcp_ok=True, which would report a false ICMP_BLOCKED
# for a modem that went down mid-poll.
# ------------------------------------------------------------------


class TestIcmpFailureOverridesSkipGate:
    """A failing ICMP probe forces the TCP probe past the skip gate."""

    @staticmethod
    def _monitor_mid_collection(mock_echo: MagicMock) -> tuple[HealthMonitor, MagicMock]:
        """Monitor with a consumed baseline ping and a collection in flight."""
        mock_echo.return_value = _mock_ping_success()
        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response()
        monitor.ping()  # baseline — first ping never skips
        session.head.reset_mock()
        monitor.record_collection_start()
        return monitor, session

    @patch(f"{_MODULE}.icmp_echo")
    def test_dead_modem_is_unresponsive_not_icmp_blocked(self, mock_echo: MagicMock) -> None:
        """Outage mid-poll: ICMP fail + forced TCP fail → UNRESPONSIVE."""
        monitor, session = self._monitor_mid_collection(mock_echo)
        mock_echo.return_value = _mock_ping_failure()

        with patch(f"{_MODULE}.socket.create_connection", side_effect=OSError):
            info = monitor.ping()

        assert info.health_status == HealthStatus.UNRESPONSIVE
        session.head.assert_not_called()

    @patch(f"{_MODULE}.icmp_echo")
    def test_live_modem_confirms_icmp_blocked(self, mock_echo: MagicMock) -> None:
        """ICMP fail + forced TCP pass → ICMP_BLOCKED backed by a real measurement."""
        monitor, session = self._monitor_mid_collection(mock_echo)
        mock_echo.return_value = _mock_ping_failure()

        info = monitor.ping()

        assert info.health_status == HealthStatus.ICMP_BLOCKED
        assert info.tcp_latency_ms is not None
        assert info.http_latency_ms is None
        session.head.assert_not_called()

    @patch(f"{_MODULE}.icmp_echo")
    def test_log_shows_forced_tcp(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Log detail names the skip reason and the forced TCP probe."""
        monitor, _session = self._monitor_mid_collection(mock_echo)
        mock_echo.return_value = _mock_ping_failure()

        with (
            patch(f"{_MODULE}.socket.create_connection", side_effect=OSError),
            caplog.at_level("DEBUG"),
        ):
            monitor.ping()

        assert "HEAD skipped (collection active; TCP forced by ICMP failure)" in caplog.text


# ------------------------------------------------------------------
# TCP connect probe
# ------------------------------------------------------------------


class TestTCPConnectProbe:
    """Verify TCP connect timing is measured and logged separately."""

    @patch(f"{_MODULE}.icmp_echo")
    def test_tcp_time_in_log(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Log includes TCP connect time when probe succeeds."""
        mock_echo.return_value = _mock_ping_success(3.0)

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response(0.012)

        with caplog.at_level("INFO"):
            monitor.ping()

        assert "TCP " in caplog.text

    @patch(f"{_MODULE}.icmp_echo")
    def test_tcp_failure_logs_failed(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Log shows 'TCP failed' when TCP probe fails (status: DEGRADED).

        TCP is now the primary L4 signal, so its failure is logged
        explicitly rather than silently omitted.
        """
        mock_echo.return_value = _mock_ping_success(3.0)

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response(0.012)

        with (
            patch(
                f"{_MODULE}.socket.create_connection",
                side_effect=OSError("refused"),
            ),
            caplog.at_level("WARNING"),
        ):
            info = monitor.ping()

        assert "TCP failed" in caplog.text
        assert info.health_status == HealthStatus.DEGRADED
        assert info.tcp_latency_ms is None
        # http_latency_ms uses full elapsed when TCP is unavailable
        assert info.http_latency_ms is not None

    @patch(f"{_MODULE}.icmp_echo")
    def test_server_latency_subtracts_tcp(self, mock_echo: MagicMock) -> None:
        """http_latency_ms reflects server time, not total elapsed."""
        mock_echo.return_value = _mock_ping_success(3.0)

        monitor, session = _make_monitor()
        # elapsed=12ms, TCP probe will measure ~2ms
        session.head.return_value = _mock_http_response(0.012)

        # Override the autouse fixture with a controlled TCP time
        with patch.object(monitor, "_measure_tcp_connect", return_value=2.0):
            info = monitor.ping()

        # server_ms = 12.0 - 2.0 = 10.0
        assert info.http_latency_ms == pytest.approx(10.0, abs=0.1)

    @patch(f"{_MODULE}.icmp_echo")
    def test_tcp_exceeds_elapsed_uses_full_elapsed(self, mock_echo: MagicMock) -> None:
        """When TCP >= elapsed (pool warm edge case), use full elapsed."""
        mock_echo.return_value = _mock_ping_success(3.0)

        monitor, session = _make_monitor()
        session.head.return_value = _mock_http_response(0.005)  # 5ms

        # TCP took longer than the full request (shouldn't subtract)
        with patch.object(monitor, "_measure_tcp_connect", return_value=10.0):
            info = monitor.ping()

        # No subtraction — use full elapsed
        assert info.http_latency_ms == pytest.approx(5.0, abs=0.1)

    @patch(f"{_MODULE}.icmp_echo")
    def test_tcp_logged_http_failed(self, mock_echo: MagicMock) -> None:
        """TCP runs even when HEAD fails — HEAD failure no longer affects status.

        ICMP + TCP both succeed → RESPONSIVE. A failed HEAD means
        http_latency_ms is None, but the modem is still considered
        reachable at L3 and L4. Application-layer issues surface via
        slow-poll instead.
        """
        mock_echo.return_value = _mock_ping_success(3.0)

        monitor, session = _make_monitor()
        session.head.side_effect = requests.Timeout("timeout")

        with patch.object(monitor, "_measure_tcp_connect", return_value=2.0):
            info = monitor.ping()

        assert info.health_status == HealthStatus.RESPONSIVE
        assert info.tcp_latency_ms == 2.0
        assert info.http_latency_ms is None

    @patch(f"{_MODULE}.icmp_echo")
    def test_http_ok_no_latency_detail(self, mock_echo: MagicMock) -> None:
        """Probe detail shows 'HTTP HEAD OK' when success but no latency."""
        mock_echo.return_value = _mock_ping_success(3.0)

        monitor, session = _make_monitor()
        # Build a HealthInfo with http_ok=True but no http_latency_ms
        info = HealthInfo(health_status=HealthStatus.RESPONSIVE)
        detail = monitor._probe_detail(
            info,
            icmp_ok=True,
            tcp_ok=True,
            http_ok=True,
        )
        assert "HTTP HEAD OK" in detail

    @patch(f"{_MODULE}.icmp_echo")
    def test_no_tcp_when_probes_skipped(
        self,
        mock_echo: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """TCP probe does not run when collection evidence skips probes."""
        mock_echo.return_value = _mock_ping_success(1.5)

        monitor, session = _make_monitor()

        # Baseline ping
        session.head.return_value = _mock_http_response()
        monitor.ping()

        monitor.record_collection_start()

        caplog.clear()
        with caplog.at_level("DEBUG"):
            monitor.ping()

        assert "TCP " not in caplog.text
        assert "TCP/HEAD skipped" in caplog.text
