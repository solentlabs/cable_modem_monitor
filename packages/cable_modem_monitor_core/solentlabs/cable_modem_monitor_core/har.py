"""HAR loading and the HNAP merge Core's replay harness uses.

:func:`load_har_json` is the single HAR loading entry point used across
Core, Catalog and tooling. It detects Git LFS pointers and attempts
auto-recovery, so tests and tooling fail with actionable guidance
instead of an opaque ``JSONDecodeError``.

:func:`merge_hnap_har_responses` flattens a capture's ``GetMultipleHNAPs``
answers for the HNAP mock server (``test_harness.auth.hnap``).

Candidate for future extraction to the ``har-capture`` package.
"""

from __future__ import annotations

import base64
import json
import logging
import subprocess
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)

_LFS_POINTER_PREFIX = "version https://git-lfs.github.com/spec/v1"


# ---------------------------------------------------------------------------
# HAR loading with LFS detection
# ---------------------------------------------------------------------------


class LfsPointerError(RuntimeError):
    """A HAR file is a Git LFS pointer instead of actual content."""


def load_har_json(path: Path | str) -> dict[str, Any]:
    """Read and parse a HAR file, detecting Git LFS pointers.

    If the file is an LFS pointer, attempts ``git lfs pull`` to
    fetch the real content.  Raises :class:`LfsPointerError` with
    install/fix instructions if auto-recovery fails.

    Args:
        path: Path to the HAR file.

    Returns:
        Parsed HAR JSON as a dict.

    Raises:
        FileNotFoundError: If the file does not exist.
        LfsPointerError: If the file is an unresolvable LFS pointer.
        json.JSONDecodeError: If the file is not valid JSON.
    """
    path = Path(path)
    content = path.read_text(encoding="utf-8")

    if content.startswith(_LFS_POINTER_PREFIX):
        content = _resolve_lfs_pointer(path)

    result: dict[str, Any] = json.loads(content)
    return result


def _resolve_lfs_pointer(path: Path) -> str:
    """Attempt to resolve an LFS pointer via ``git lfs pull``."""
    _logger.info("LFS pointer detected for %s — attempting git lfs pull", path.name)

    try:
        subprocess.run(
            ["git", "lfs", "pull"],
            check=True,
            capture_output=True,
            timeout=120,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
        raise LfsPointerError(_lfs_error_message(path)) from e

    content = path.read_text(encoding="utf-8")
    if content.startswith(_LFS_POINTER_PREFIX):
        raise LfsPointerError(_lfs_error_message(path))

    _logger.info("LFS pull succeeded for %s", path.name)
    return content


def _lfs_error_message(path: Path) -> str:
    """Build an actionable error message for unresolved LFS pointers."""
    return (
        f"{path.name} is a Git LFS pointer (not actual HAR content).\n"
        "Install git-lfs and pull the real files:\n"
        "  macOS:  brew install git-lfs\n"
        "  Ubuntu: sudo apt install git-lfs\n"
        "  Then:   git lfs install && git lfs pull"
    )


# ---------------------------------------------------------------------------
# HNAP merge for the replay harness
# ---------------------------------------------------------------------------


def merge_hnap_har_responses(
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Merge all ``GetMultipleHNAPs`` action responses from HAR entries.

    Iterates HAR entries, finds POST /HNAP1/ data requests (excluding
    login), parses JSON response bodies, and merges all action responses
    into one flat dict.

    Args:
        entries: HAR ``log.entries`` list.

    Returns:
        Flat dict mapping action response keys to their response dicts.
        Keys are individual action response names (e.g.,
        ``GetCustomerStatusDownstreamChannelInfoResponse``). Empty dict
        if no HNAP data entries are found.
    """
    merged: dict[str, Any] = {}

    for entry in entries:
        request = entry.get("request", {})
        response = entry.get("response", {})

        if not is_hnap_data_entry(request):
            continue

        body_text = _content_text(response.get("content", {}), request.get("url", ""))
        if not body_text:
            continue

        try:
            data = json.loads(body_text)
        except (ValueError, TypeError):
            continue

        _merge_action_keys(data, merged)

    return merged


def is_hnap_data_entry(request: dict[str, Any]) -> bool:
    """Check if a HAR request is an HNAP data POST (not login).

    Returns ``True`` for POST /HNAP1/ entries whose ``SOAPAction``
    header does not indicate a login request.
    """
    if request.get("method", "").upper() != "POST":
        return False
    if "/HNAP1" not in request.get("url", ""):
        return False
    soap_action = get_soap_action(request)
    return not _is_login_soap_action(soap_action)


def get_soap_action(request: dict[str, Any]) -> str:
    """Extract ``SOAPAction`` header value from a HAR request.

    Case-insensitive header name matching.
    """
    for header in request.get("headers", []):
        if header.get("name", "").lower() == "soapaction":
            return str(header.get("value", ""))
    return ""


def _content_text(content: dict[str, Any], url: str) -> str:
    """Return a HAR content body as text, decoding base64 storage."""
    text: str = content.get("text", "")
    if not text:
        return ""
    if content.get("encoding", "") == "base64":
        try:
            return base64.b64decode(text).decode("utf-8", errors="replace")
        except Exception:
            _logger.debug("Failed to base64-decode response for %s", url)
            return ""
    return text


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_login_soap_action(soap_action: str) -> bool:
    """Check if SOAPAction indicates a login request, not data."""
    return "Login" in soap_action and "GetMultiple" not in soap_action


def _merge_action_keys(
    data: dict[str, Any],
    merged: dict[str, Any],
) -> None:
    """Merge action keys from a GetMultipleHNAPsResponse into merged dict."""
    hnap_resp = data.get("GetMultipleHNAPsResponse", data)
    for key, value in hnap_resp.items():
        if key != "GetMultipleHNAPsResult":
            merged[key] = value
