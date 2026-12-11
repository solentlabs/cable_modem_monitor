"""ICMP echo for setup discovery and the health probe.

Sends one echo request through ``icmplib`` in the order Home Assistant's
``ping`` integration uses: a raw socket, then an unprivileged datagram
socket, then the system ``ping`` command as the last resort. The socket
mode is chosen once per process; when neither a socket nor the command
is available, ICMP is off and a warning is logged once. Synchronous:
callers run it in a worker thread, never on an event loop.

See ORCHESTRATION_SPEC.md § Probe Strategy and ARCHITECTURE_DECISIONS.md
§ ICMP goes through icmplib, not the ping command.
"""

from __future__ import annotations

import functools
import logging
import platform
import re
import shutil
import subprocess

import icmplib

_logger = logging.getLogger(__name__)

# Round-trip time in ping output: "time=4.12 ms", "time=0.5ms", "time<1ms" (Windows).
_PING_TIME_RE = re.compile(r"time[=<](\d+(?:\.\d+)?)\s*ms", re.IGNORECASE)


@functools.lru_cache(maxsize=1)
def socket_mode() -> bool | None:
    """Return True for a raw socket, False for a datagram socket, None when neither opens."""
    # count=0 opens the socket and sends nothing, as HA's ping integration checks.
    for privileged in (True, False):
        try:
            icmplib.ping("127.0.0.1", count=0, timeout=0, privileged=privileged)
        except (icmplib.ICMPLibError, OSError):
            continue
        _logger.debug("ICMP: using %s socket", "raw" if privileged else "datagram")
        return privileged
    _logger.debug("ICMP: no socket permitted, using the ping command")
    return None


@functools.lru_cache(maxsize=1)
def available() -> bool:
    """Return True when this process can send ICMP through a socket or the ping command."""
    if socket_mode() is not None or shutil.which("ping") is not None:
        return True
    _logger.warning(
        "ICMP unavailable: no ICMP socket is permitted and no ping command is on PATH, so ping checks are off. "
        "Install the ping command or allow unprivileged ICMP (net.ipv4.ping_group_range), then restart"
    )
    return False


def echo(host: str, *, timeout: int) -> tuple[bool, float | None]:
    """Send one echo request; return (replied, round-trip ms or None)."""
    if not available():
        return False, None
    privileged = socket_mode()
    if privileged is None:
        return _echo_command(host, timeout)
    try:
        result = icmplib.ping(host, count=1, timeout=timeout, privileged=privileged)
    # ValueError: name resolution raises UnicodeError for a malformed hostname.
    except (icmplib.ICMPLibError, OSError, ValueError) as exc:
        _logger.debug("ICMP %s: %s", host, exc)
        return False, None
    if not result.is_alive:
        return False, None
    return True, result.avg_rtt


def ping_command(host: str, *, timeout: int) -> list[str]:
    """Return the platform's one-echo ping command."""
    system = platform.system().lower()
    if system == "windows":
        return ["ping", "-n", "1", "-w", str(timeout * 1000), host]
    if system == "darwin":
        return ["ping", "-c", "1", "-t", str(timeout), host]
    return ["ping", "-c", "1", "-W", str(timeout), host]


def parse_round_trip(output: str) -> float | None:
    """Return the round-trip ms from ping output, or None if absent."""
    match = _PING_TIME_RE.search(output)
    return float(match.group(1)) if match else None


def _echo_command(host: str, timeout: int) -> tuple[bool, float | None]:
    """Echo through the system ping command."""
    try:
        result = subprocess.run(
            ping_command(host, timeout=timeout),
            capture_output=True,
            text=True,
            timeout=timeout + 2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _logger.debug("ICMP %s: ping command failed: %s", host, exc)
        return False, None
    if result.returncode != 0:
        return False, None
    return True, parse_round_trip(result.stdout)
