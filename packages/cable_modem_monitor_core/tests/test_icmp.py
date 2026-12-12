"""Tests for icmp.echo(): socket mode selection, availability, socket echo, and the ping-command fallback.

See ORCHESTRATION_SPEC.md § Probe Strategy (How ICMP is sent).
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from icmplib import ICMPLibError, NameLookupError, SocketPermissionError
from solentlabs.cable_modem_monitor_core import icmp

_MODULE = "solentlabs.cable_modem_monitor_core.icmp"
_HOST = "192.168.100.1"


def _set_outcome(mock: MagicMock, outcome: object) -> None:
    """Make the mock raise ``outcome`` if it is an exception, else return it."""
    if isinstance(outcome, Exception):
        mock.side_effect = outcome
    else:
        mock.return_value = outcome


@pytest.fixture(autouse=True)
def _fresh_mode_cache() -> Iterator[None]:
    """Clear the cached socket mode and availability so each test chooses afresh."""
    icmp.socket_mode.cache_clear()
    icmp.available.cache_clear()
    yield
    icmp.socket_mode.cache_clear()
    icmp.available.cache_clear()


# =============================================================================
# socket_mode(): which socket the process can open
# =============================================================================
#
# ┌──────────────────────┬──────────────────────┬──────────┬────────────────────────┐
# │ raw socket           │ datagram socket      │ expected │ description            │
# ├──────────────────────┼──────────────────────┼──────────┼────────────────────────┤
# │ opens                │ (not tried)          │ True     │ root or CAP_NET_RAW    │
# │ permission denied    │ opens                │ False    │ unprivileged datagram  │
# │ permission denied    │ permission denied    │ None     │ fall back to command   │
# │ other socket error   │ opens                │ False    │ any error skips a mode │
# └──────────────────────┴──────────────────────┴──────────┴────────────────────────┘
#
# fmt: off
_DENIED = SocketPermissionError(True)
SOCKET_MODE_CASES = [
    # (raw outcome, datagram outcome, expected, id)
    (None,          None,             True,     "raw"),
    (_DENIED,       None,             False,    "datagram"),
    (_DENIED,       _DENIED,          None,     "command"),
    (OSError("x"),  None,             False,    "raw-other-error"),
]
# fmt: on


@pytest.mark.parametrize(
    "raw, datagram, expected",
    [c[:3] for c in SOCKET_MODE_CASES],
    ids=[c[3] for c in SOCKET_MODE_CASES],
)
def test_socket_mode(raw: Exception | None, datagram: Exception | None, expected: bool | None) -> None:
    """The first socket that opens wins, raw before datagram, as in HA's ping integration."""

    def fake_ping(address: str, *, count: int, timeout: float, privileged: bool) -> MagicMock:
        outcome = raw if privileged else datagram
        if outcome is not None:
            raise outcome
        return MagicMock()

    with patch(f"{_MODULE}.icmplib.ping", side_effect=fake_ping) as mock_ping:
        assert icmp.socket_mode() is expected
        # The check sends nothing: count=0 against loopback.
        for call in mock_ping.call_args_list:
            assert call.args == ("127.0.0.1",)
            assert call.kwargs["count"] == 0


def test_socket_mode_is_chosen_once() -> None:
    """The mode is chosen once per process, not on every probe."""
    with patch(f"{_MODULE}.icmplib.ping", return_value=MagicMock()) as mock_ping:
        icmp.socket_mode()
        icmp.socket_mode()
    assert mock_ping.call_count == 1


# =============================================================================
# available(): a socket or the ping command
# =============================================================================
#
# ┌──────────────┬─────────────────┬──────────┬──────────┬──────────────────────┐
# │ socket_mode  │ ping on PATH    │ expected │ warns    │ description          │
# ├──────────────┼─────────────────┼──────────┼──────────┼──────────────────────┤
# │ True         │ no              │ True     │ no       │ raw socket           │
# │ False        │ no              │ True     │ no       │ datagram socket      │
# │ None         │ yes             │ True     │ no       │ command fallback     │
# │ None         │ no              │ False    │ yes      │ ICMP impossible      │
# └──────────────┴─────────────────┴──────────┴──────────┴──────────────────────┘
#
# fmt: off
AVAILABLE_CASES = [
    # (socket_mode, which("ping"),   expected, warns, id)
    (True,          None,            True,     False, "raw"),
    (False,         None,            True,     False, "datagram"),
    (None,          "/usr/bin/ping", True,     False, "command"),
    (None,          None,            False,    True,  "none"),
]
# fmt: on


@pytest.mark.parametrize(
    "mode, which, expected, warns",
    [c[:4] for c in AVAILABLE_CASES],
    ids=[c[4] for c in AVAILABLE_CASES],
)
def test_available(
    mode: bool | None, which: str | None, expected: bool, warns: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """ICMP is available through any socket or the command; with neither, a warning says so."""
    with (
        patch(f"{_MODULE}.socket_mode", return_value=mode),
        patch(f"{_MODULE}.shutil.which", return_value=which),
    ):
        assert icmp.available() is expected
    assert ("ICMP unavailable" in caplog.text) is warns


def test_unavailable_warns_once_and_sends_nothing(caplog: pytest.LogCaptureFixture) -> None:
    """With no socket and no command, echo reports no reply and the warning is logged once."""
    with (
        patch(f"{_MODULE}.socket_mode", return_value=None),
        patch(f"{_MODULE}.shutil.which", return_value=None),
        patch(f"{_MODULE}.icmplib.ping") as mock_ping,
        patch(f"{_MODULE}.subprocess.run") as mock_run,
    ):
        assert icmp.echo(_HOST, timeout=3) == (False, None)
        assert icmp.echo(_HOST, timeout=3) == (False, None)
    mock_ping.assert_not_called()
    mock_run.assert_not_called()
    assert caplog.text.count("ICMP unavailable") == 1


# =============================================================================
# echo() through a socket
# =============================================================================
#
# ┌──────────────────────────────┬──────────────────┬──────────────────────────┐
# │ icmplib.ping outcome         │ expected         │ description              │
# ├──────────────────────────────┼──────────────────┼──────────────────────────┤
# │ alive, avg_rtt 4.12          │ (True, 4.12)     │ reply                    │
# │ not alive                    │ (False, None)    │ no reply                 │
# │ NameLookupError              │ (False, None)    │ hostname does not resolve│
# │ ICMPLibError                 │ (False, None)    │ socket error             │
# │ OSError                      │ (False, None)    │ OS error                 │
# │ UnicodeError                 │ (False, None)    │ malformed hostname       │
# └──────────────────────────────┴──────────────────┴──────────────────────────┘
#
# fmt: off
SOCKET_ECHO_CASES = [
    # (ping return or exception,                           expected,       id)
    (MagicMock(is_alive=True, avg_rtt=4.12),               (True, 4.12),   "reply"),
    (MagicMock(is_alive=False, avg_rtt=0.0),               (False, None),  "no-reply"),
    (NameLookupError("modem.invalid"),                     (False, None),  "name-lookup"),
    (ICMPLibError("socket error"),                         (False, None),  "icmplib-error"),
    (OSError("network unreachable"),                       (False, None),  "os-error"),
    (UnicodeError("label too long"),                       (False, None),  "malformed-hostname"),
]
# fmt: on


@pytest.mark.parametrize("privileged", [True, False], ids=["raw", "datagram"])
@pytest.mark.parametrize(
    "outcome, expected",
    [c[:2] for c in SOCKET_ECHO_CASES],
    ids=[c[2] for c in SOCKET_ECHO_CASES],
)
def test_echo_socket(outcome: object, expected: tuple[bool, float | None], privileged: bool) -> None:
    """A socket echo sends one request in the chosen mode and never runs the command."""
    with (
        patch(f"{_MODULE}.socket_mode", return_value=privileged),
        patch(f"{_MODULE}.icmplib.ping") as mock_ping,
        patch(f"{_MODULE}.subprocess.run") as mock_run,
    ):
        _set_outcome(mock_ping, outcome)
        assert icmp.echo(_HOST, timeout=3) == expected
    mock_ping.assert_called_once_with(_HOST, count=1, timeout=3, privileged=privileged)
    mock_run.assert_not_called()


# =============================================================================
# echo() through the ping command (no socket available)
# =============================================================================
#
# ┌─────────────────────────────────────┬──────────────────┬──────────────────────────┐
# │ subprocess.run outcome              │ expected         │ description              │
# ├─────────────────────────────────────┼──────────────────┼──────────────────────────┤
# │ rc 0, "time=4.12 ms"                │ (True, 4.12)     │ reply                    │
# │ rc 0, no time field                 │ (True, None)     │ reply, latency unparsed  │
# │ rc 1                                │ (False, None)    │ no reply                 │
# │ FileNotFoundError                   │ (False, None)    │ ping command missing     │
# │ TimeoutExpired                      │ (False, None)    │ command hung             │
# └─────────────────────────────────────┴──────────────────┴──────────────────────────┘
#
# fmt: off
COMMAND_ECHO_CASES = [
    # (run return or exception,                                         expected,      id)
    (MagicMock(returncode=0, stdout="icmp_seq=1 ttl=64 time=4.12 ms"),  (True, 4.12),  "reply"),
    (MagicMock(returncode=0, stdout="reply received"),                  (True, None),  "reply-unparsed"),
    (MagicMock(returncode=1, stdout="100% packet loss"),                (False, None), "no-reply"),
    (FileNotFoundError("ping"),                                         (False, None), "command-missing"),
    (subprocess.TimeoutExpired(cmd=["ping"], timeout=5),                (False, None), "command-timeout"),
]
# fmt: on


@pytest.mark.parametrize(
    "outcome, expected",
    [c[:2] for c in COMMAND_ECHO_CASES],
    ids=[c[2] for c in COMMAND_ECHO_CASES],
)
def test_echo_command(outcome: object, expected: tuple[bool, float | None]) -> None:
    """With no socket available, echo runs the ping command and parses its round-trip time."""
    with (
        patch(f"{_MODULE}.socket_mode", return_value=None),
        patch(f"{_MODULE}.shutil.which", return_value="/usr/bin/ping"),
        patch(f"{_MODULE}.icmplib.ping") as mock_ping,
        patch(f"{_MODULE}.subprocess.run") as mock_run,
    ):
        _set_outcome(mock_run, outcome)
        assert icmp.echo(_HOST, timeout=3) == expected
    mock_ping.assert_not_called()
    mock_run.assert_called_once()
    assert mock_run.call_args.args[0] == icmp.ping_command(_HOST, timeout=3)
    assert mock_run.call_args.kwargs["timeout"] == 5  # the command's own timeout plus 2s


# =============================================================================
# ping command per platform
# =============================================================================
#
# ┌──────────┬───────────────────────────────────────────┬──────────────┐
# │ system   │ command (timeout 5)                       │ description  │
# ├──────────┼───────────────────────────────────────────┼──────────────┤
# │ Linux    │ ping -c 1 -W 5 HOST                       │ seconds      │
# │ Darwin   │ ping -c 1 -t 5 HOST                       │ seconds      │
# │ Windows  │ ping -n 1 -w 5000 HOST                    │ milliseconds │
# └──────────┴───────────────────────────────────────────┴──────────────┘
#
# fmt: off
PING_COMMAND_CASES = [
    ("Linux",   ["ping", "-c", "1", "-W", "5", _HOST],     "linux"),
    ("Darwin",  ["ping", "-c", "1", "-t", "5", _HOST],     "darwin"),
    ("Windows", ["ping", "-n", "1", "-w", "5000", _HOST],  "windows"),
]
# fmt: on


@pytest.mark.parametrize(
    "system, expected",
    [c[:2] for c in PING_COMMAND_CASES],
    ids=[c[2] for c in PING_COMMAND_CASES],
)
def test_ping_command(system: str, expected: list[str]) -> None:
    """The fallback command uses each platform's count and timeout flags."""
    with patch(f"{_MODULE}.platform.system", return_value=system):
        assert icmp.ping_command(_HOST, timeout=5) == expected


# =============================================================================
# round-trip time in ping output
# =============================================================================
#
# ┌──────────────────────────────┬──────────┬──────────────────────────┐
# │ input                        │ expected │ description              │
# ├──────────────────────────────┼──────────┼──────────────────────────┤
# │ "time=4.12 ms"               │ 4.12     │ Linux/macOS standard     │
# │ "time=0.5 ms"                │ 0.5      │ sub-millisecond          │
# │ "time=123 ms"                │ 123.0    │ integer latency          │
# │ "time<1ms"                   │ 1.0      │ Windows <1ms             │
# │ "time=4.12ms"                │ 4.12     │ no space before ms       │
# │ "no match here"              │ None     │ no time field            │
# └──────────────────────────────┴──────────┴──────────────────────────┘
#
# fmt: off
PING_TIME_CASES = [
    ("time=4.12 ms",  4.12,  "linux_standard"),
    ("time=0.5 ms",   0.5,   "sub_millisecond"),
    ("time=123 ms",   123.0, "integer_latency"),
    ("time<1ms",      1.0,   "windows_lt_1ms"),
    ("time=4.12ms",   4.12,  "no_space_before_ms"),
    ("no match here", None,  "no_time_field"),
]
# fmt: on


@pytest.mark.parametrize(
    "text, expected",
    [c[:2] for c in PING_TIME_CASES],
    ids=[c[2] for c in PING_TIME_CASES],
)
def test_parse_round_trip(text: str, expected: float | None) -> None:
    """The fallback reads the round-trip time from the command's output."""
    assert icmp.parse_round_trip(text) == expected
