"""HNAP resource loader — batched SOAP request to /HNAP1/.

HNAP modems expose all data through a single endpoint via
``GetMultipleHNAPs`` SOAP-style POST requests. Instead of fetching
pages individually, the loader batches all actions into one request.

See RESOURCE_LOADING_SPEC.md HNAP Batching section.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import requests

from ..protocol.hnap import HNAP_ENDPOINT, HNAP_NAMESPACE, compute_auth_header
from .diagnostics import describe_request

if TYPE_CHECKING:
    from ..models.parser_config import ParserConfig

_logger = logging.getLogger(__name__)

# Empty string is used as the action value in GetMultipleHNAPs requests.
# HAR evidence from all known HNAP modems confirms empty string ("").
# Some firmware rejects empty dict ({}) with HTTP 500, while all tested
# firmware accepts empty string. Use "" universally.
_EMPTY_ACTION_VALUE = ""

# The batch-level status, reported when requested actions are missing.
_RESULT_KEY = "GetMultipleHNAPsResult"


@dataclass(frozen=True)
class HnapIncompleteResponse:
    """A batch answer that held some requested actions but not all."""

    result: str | None
    missing: tuple[str, ...]
    present: tuple[str, ...]


class HNAPLoader:
    """Fetch all HNAP data in one batched ``GetMultipleHNAPs`` POST.

    Derives action names from parser.yaml ``response_key`` values
    (strips ``Response`` suffix), builds the batch request, signs it
    with the ``HNAP_AUTH`` header, and returns the resource dict.

    Args:
        session: Authenticated ``requests.Session`` with ``uid`` cookie.
        base_url: Modem base URL (e.g., ``http://192.168.100.1``).
        private_key: HMAC-derived signing key from ``AuthResult``.
        hmac_algorithm: Hash algorithm (``"md5"`` or ``"sha256"``).
        timeout: Per-request timeout in seconds.
    """

    def __init__(
        self,
        session: requests.Session,
        base_url: str,
        private_key: str,
        hmac_algorithm: str = "md5",
        timeout: int = 10,
        headers: frozenset[str] = frozenset(),
    ) -> None:
        self._session = session
        self._url = f"{base_url.rstrip('/')}{HNAP_ENDPOINT}"
        self._private_key = private_key
        self._hmac_algorithm = hmac_algorithm
        self._timeout = timeout
        self._headers = headers
        self.resource_fetches: list[tuple[str, float, int, int, str]] = []
        self.incomplete: HnapIncompleteResponse | None = None

    def fetch(self, parser_config: ParserConfig) -> dict[str, Any]:
        """Fetch all HNAP actions and return the resource dict.

        Args:
            parser_config: Validated ``ParserConfig`` — action names
                are derived from ``response_key`` fields on HNAP
                sections.

        Returns:
            Resource dict with a single ``"hnap_response"`` key
            containing all action responses.

        Raises:
            HNAPLoadError: If the request fails or the response is
                not valid JSON.
            HNAPEmptyAnswerError: If the answer holds none of the
                requested actions.
        """
        actions = _collect_hnap_actions(parser_config)
        if not actions:
            _logger.warning("No HNAP actions to fetch from parser config")
            return {"hnap_response": {}}

        _logger.debug("Fetching %d HNAP actions: %s", len(actions), actions)

        body = {
            "GetMultipleHNAPs": {action: _EMPTY_ACTION_VALUE for action in actions},
        }

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "SOAPAction": f'"{HNAP_NAMESPACE}GetMultipleHNAPs"',
            "HNAP_AUTH": compute_auth_header(
                self._private_key,
                "GetMultipleHNAPs",
                self._hmac_algorithm,
            ),
        }

        self.resource_fetches = []
        start = time.monotonic()
        try:
            response = self._session.post(
                self._url,
                data=json.dumps(body),
                headers=headers,
                timeout=self._timeout,
            )
        except requests.RequestException as e:
            raise HNAPLoadError(
                f"HNAP GetMultipleHNAPs request failed: {type(e).__name__}: {e}",
            ) from e
        elapsed_ms = (time.monotonic() - start) * 1000

        _logger.debug(
            "HNAP POST: %d (%d bytes, %.0fms)",
            response.status_code,
            len(response.content),
            elapsed_ms,
        )
        content_type = response.headers.get("Content-Type", "")
        self.resource_fetches.append(
            (
                HNAP_ENDPOINT,
                round(elapsed_ms, 1),
                len(response.content),
                response.status_code,
                content_type,
            )
        )

        if response.status_code == 401:
            raise HNAPLoadError(
                "HNAP request returned 401 Unauthorized (session may have expired)"
                f"\n  request: {describe_request(response.request, headers=self._headers)}",
                status_code=401,
            )

        if response.status_code >= 400:
            raise HNAPLoadError(
                f"HNAP request returned HTTP {response.status_code}"
                f"\n  request: {describe_request(response.request, headers=self._headers)}",
                status_code=response.status_code,
            )

        try:
            data = response.json()
        except (ValueError, TypeError) as e:
            raise HNAPLoadError(
                f"HNAP response is not valid JSON: {e}",
            ) from e

        if not isinstance(data, dict):
            raise HNAPLoadError(
                f"HNAP response is not a JSON object (got {type(data).__name__})",
            )

        # Unwrap GetMultipleHNAPsResponse if present
        hnap_response = data.get("GetMultipleHNAPsResponse", data)

        _logger.debug(
            "HNAP response contains %d keys",
            len(hnap_response),
        )

        incomplete = _find_missing(hnap_response, actions)
        if incomplete is not None and len(incomplete.missing) == len(actions):
            raise HNAPEmptyAnswerError(incomplete.result)
        self.incomplete = incomplete
        return {"hnap_response": hnap_response}


class HNAPLoadError(Exception):
    """An HNAP resource request failed.

    Attributes:
        status_code: HTTP status code if the error was an HTTP response.
            None for connection/timeout errors and JSON parse errors.
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class HNAPEmptyAnswerError(HNAPLoadError):
    """An HTTP 200 answer held none of the requested actions."""

    def __init__(self, result: str | None) -> None:
        # The collector classifies by session context (RESOURCE_LOADING_SPEC
        # § HNAP Error Classification); no status code, since HTTP said 200.
        super().__init__(
            "HNAP answer held none of the requested actions"
            f" (GetMultipleHNAPsResult: {'absent' if result is None else result})",
        )
        self.result = result


def _find_missing(hnap_response: Any, actions: list[str]) -> HnapIncompleteResponse | None:
    """Report requested actions the answer lacks, with its result token and key names."""
    if not isinstance(hnap_response, dict):
        return None
    missing = tuple(key for key in (f"{action}Response" for action in actions) if key not in hnap_response)
    if not missing:
        return None
    result = hnap_response.get(_RESULT_KEY)
    return HnapIncompleteResponse(
        result=result if result is None or isinstance(result, str) else repr(result),
        missing=missing,
        present=tuple(key for key in hnap_response if key != _RESULT_KEY),
    )


def _collect_hnap_actions(parser_config: ParserConfig) -> list[str]:
    """Derive HNAP action names from parser.yaml response_key values.

    Strips the ``Response`` suffix from each ``response_key`` to
    get the action name used in the ``GetMultipleHNAPs`` request body.

    Args:
        parser_config: Validated ``ParserConfig`` instance.

    Returns:
        List of unique action names.
    """
    seen: set[str] = set()
    actions: list[str] = []

    for section_name in ("downstream", "upstream"):
        section = getattr(parser_config, section_name, None)
        if section is None:
            continue
        response_key = getattr(section, "response_key", None)
        if response_key:
            action = _strip_response_suffix(response_key)
            if action not in seen:
                seen.add(action)
                actions.append(action)

    if parser_config.system_info is not None:
        for source in parser_config.system_info.sources:
            response_key = getattr(source, "response_key", None)
            if response_key:
                action = _strip_response_suffix(response_key)
                if action not in seen:
                    seen.add(action)
                    actions.append(action)

    return actions


def _strip_response_suffix(response_key: str) -> str:
    """Strip ``Response`` suffix from a response key to get action name.

    ``GetCustomerStatusDownstreamChannelInfoResponse``
    → ``GetCustomerStatusDownstreamChannelInfo``
    """
    if response_key.endswith("Response"):
        return response_key[: -len("Response")]
    return response_key
