"""Resource dicts from a HAR capture, as the parser coordinator receives them.

Authoring-time reading of captures for the intake pipeline: golden-file
generation and per-transport format analysis. Core's replay harness does
not use it; it serves captures over HTTP instead.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlparse
from xml.etree.ElementTree import Element, ParseError

import defusedxml.ElementTree as DefusedET
from bs4 import BeautifulSoup
from solentlabs.cable_modem_monitor_core.har import load_har_json, merge_hnap_har_responses
from solentlabs.cable_modem_monitor_core.loaders.html_normalize import normalize_html

if TYPE_CHECKING:
    from solentlabs.cable_modem_monitor_core.models.parser_config.config import ResourceRequest

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_resource_dict(
    har_path: str,
    transport: str | None = None,
    getter_endpoint: str = "/xml/getter.xml",
    requests: Mapping[str, ResourceRequest] | None = None,
    selected: Collection[str] = (),
) -> dict[str, Any]:
    """Build a resource dict from HAR response bodies.

    ``transport="json_rpc"`` produces ``{method: result, ...}`` and
    ``transport="cbn"`` produces ``{fun: Element, ...}``. Otherwise the
    transport is auto-detected: HNAP entries produce
    ``{"hnap_response": {...}}``, HTTP entries produce
    ``{path: BeautifulSoup, ...}``.

    Args:
        har_path: Path to the HAR file.
        transport: The entry's transport, when the caller knows it.
        getter_endpoint: The CBN getter path (``form_cbn`` auth's field).
        requests: parser.yaml's ``requests:`` map; a path it declares takes
            only a response to that request.
        selected: Fetch-list paths that carry a query (``/setup.cgi?todo=A``);
            each is keyed by the declared string and takes the last 200
            response whose query holds every declared parameter.

    Returns:
        Resource dict for the ``ModemParserCoordinator``.
    """
    path = Path(har_path)
    har_data = load_har_json(path)
    entries = har_data.get("log", {}).get("entries", [])

    # Never sniffed: form-login firmware makes JSON-RPC plumbing calls too
    # (OpenWrt LuCI ubus), so only the entry's transport can say so.
    if transport == "json_rpc":
        return json_rpc_har_results(entries)
    if transport == "cbn":
        return cbn_har_results(entries, getter_endpoint)

    hnap_resources = _build_hnap_resources(entries)
    if hnap_resources:
        return hnap_resources

    return _build_http_resources(entries, requests or {}, selected)


def json_rpc_har_results(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """``method → result`` for a capture's JSON-RPC 2.0 calls, as the loader hands them to a parser.

    Same choice as the replay server when a method was called more than
    once: a reply carrying ``result`` beats one carrying ``error``, and the
    later result wins. See RESOURCE_LOADING_SPEC.md § JSON-RPC Transport.
    """
    results: dict[str, Any] = {}
    for entry in entries:
        request = entry.get("request", {})
        try:
            call = json.loads((request.get("postData") or {}).get("text") or "null")
            reply = json.loads(_content_text(entry.get("response", {}).get("content", {}), request.get("url", "")))
        except ValueError:
            continue
        if not isinstance(call, dict) or call.get("jsonrpc") != "2.0" or not isinstance(call.get("method"), str):
            continue
        if not isinstance(reply, dict) or "result" not in reply:
            continue
        result = reply["result"]
        results[call["method"]] = result if isinstance(result, dict) else {"_raw": result}
    return results


def cbn_har_results(entries: list[dict[str, Any]], getter_endpoint: str = "/xml/getter.xml") -> dict[str, Element]:
    """``fun → XML root`` for a capture's CBN getter calls, as the CBN loader hands them to a parser.

    Only the getter carries data; setter calls (login, logout, restart)
    share the fun namespace syntax but not its meaning. A body that does
    not parse is skipped, and the later answer wins, as for JSON-RPC.
    See RESOURCE_LOADING_SPEC.md § CBN XML POST Loading.
    """
    results: dict[str, Element] = {}
    for entry in entries:
        request = entry.get("request", {})
        url = request.get("url", "")
        if request.get("method", "").upper() != "POST" or urlparse(url).path != getter_endpoint:
            continue
        fun = dict(parse_qsl((request.get("postData") or {}).get("text") or "")).get("fun")
        text = _content_text(entry.get("response", {}).get("content", {}), url)
        if not fun or not text.strip():
            continue
        try:
            results[fun] = DefusedET.fromstring(text)
        except ParseError:
            continue
    return results


# ---------------------------------------------------------------------------
# Transport-specific builders
# ---------------------------------------------------------------------------


def _build_hnap_resources(
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build HNAP resource dict by merging GetMultipleHNAPs responses.

    Returns empty dict if no HNAP data entries are found.
    """
    merged = merge_hnap_har_responses(entries)
    if not merged:
        return {}
    return {"hnap_response": merged}


def _build_http_resources(
    entries: list[dict[str, Any]],
    requests: Mapping[str, ResourceRequest],
    selected: Collection[str] = (),
) -> dict[str, Any]:
    """Build HTTP resource dict from HAR entries.

    Extracts response bodies keyed by URL path. For duplicate paths,
    last successful (200) response wins. Decoding uses Content-Type
    first, then body sniffing for JSON served as ``text/html``.
    """
    resources: dict[str, Any] = {}

    for entry in entries:
        request = entry.get("request", {})
        response = entry.get("response", {})

        status = response.get("status", 0)
        if status != 200:
            continue

        url = request.get("url", "")
        url_path = urlparse(url).path
        if not url_path:
            continue
        # A path parser.yaml fetches by POST is read from that POST, as the
        # loader fetches it: a GET of the same URL may serve empty tables
        if url_path in requests and not _answers_request(request, requests[url_path]):
            continue

        content = response.get("content", {})
        text = _content_text(content, url_path)
        if not text:
            continue

        decoded = _decode_har_entry(text, content.get("mimeType", ""), url_path)
        if decoded is not None:
            resources[url_path] = decoded
            for declared in selected:
                if _answers_query(url, declared):
                    resources[declared] = decoded

    return resources


def _answers_query(url: str, declared: str) -> bool:
    """Whether a captured URL is the declared ``path?query``: same path, every declared parameter present."""
    wanted = urlparse(declared)
    got = urlparse(url)
    if got.path != wanted.path:
        return False
    sent = set(parse_qsl(got.query, keep_blank_values=True))
    return bool(wanted.query) and set(parse_qsl(wanted.query, keep_blank_values=True)) <= sent


def _answers_request(request: dict[str, Any], spec: ResourceRequest) -> bool:
    """Whether a captured request is the declared one: its method, and every declared form field."""
    if request.get("method", "").upper() != spec.method:
        return False
    post_data = request.get("postData") or {}
    # The body text is what went on the wire; params can be sanitized apart
    # from it, or kept encoded, so they stand in only when there is no text.
    text = post_data.get("text") or ""
    if text:
        sent = dict(parse_qsl(text, keep_blank_values=True))
    else:
        sent = {p.get("name", ""): p.get("value", "") for p in post_data.get("params") or []}
    return all(sent.get(name) == value for name, value in spec.form.items())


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


def _decode_har_entry(text: str, mime_type: str, url_path: str) -> Any:
    """Decode a HAR response body into a resource value.

    Tries Content-Type first, then body sniffing for JSON served as
    ``text/html`` (common with ``.asp`` endpoints on GoAhead-Webs
    firmware).
    """
    if _is_json_content(mime_type):
        try:
            return _wrap_json(json.loads(text))
        except (ValueError, TypeError):
            _logger.debug("Failed to parse JSON for %s", url_path)
            return None

    if _is_json_body(text):
        try:
            return _wrap_json(json.loads(text))
        except (ValueError, TypeError):
            return BeautifulSoup(normalize_html(text), "html.parser")

    if _is_html_content(mime_type, text):
        return BeautifulSoup(normalize_html(text), "html.parser")

    return None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _wrap_json(data: Any) -> Any:
    """Wrap non-dict JSON in ``{"_raw": data}``.

    Mirrors the HTTP resource loader's behaviour so that root-level
    arrays are accessible via ``array_path: "_raw"`` in parser.yaml.
    """
    if isinstance(data, dict):
        return data
    return {"_raw": data}


def _is_json_content(mime_type: str) -> bool:
    """Check if content is JSON based on MIME type."""
    return "json" in mime_type.lower()


def _is_json_body(text: str) -> bool:
    """Check if response body looks like JSON regardless of Content-Type.

    Some modem firmware (e.g., GoAhead-Webs) serves JSON from ``.asp``
    endpoints with ``Content-Type: text/html``.
    """
    stripped = text.lstrip()
    return stripped[:1] in ("{", "[")


def _is_html_content(mime_type: str, text: str) -> bool:
    """Check if content is HTML based on MIME type or content sniffing."""
    mime_lower = mime_type.lower()
    if "html" in mime_lower or "text/plain" in mime_lower:
        return True
    text_start = text[:500].strip().lower()
    return text_start.startswith(("<!doctype", "<html", "<table", "<head"))
