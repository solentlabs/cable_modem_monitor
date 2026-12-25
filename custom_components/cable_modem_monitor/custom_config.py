"""Custom config setup — run a modem.yaml the user edits and report what the attempt did.

The user edits the variant's modem.yaml in the setup dialog and retries;
each failed attempt logs one report built from the records it emitted. A
successful entry keeps the user's text and returns to the catalog file
when the catalog catches up.

See CONFIG_FLOW_SPEC.md § Custom Config Setup.
"""

from __future__ import annotations

import difflib
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Literal

import yaml
from pydantic import ValidationError
from solentlabs.cable_modem_monitor_core.config_loader import validate_modem_config
from solentlabs.cable_modem_monitor_core.models.modem_config import ModemConfig

from .core.log_buffer import sanitize_log_message, strip_logger_prefix

# The loggers an attempt's report reads: Core and this integration.
_CAPTURED_LOGGERS = (
    "solentlabs.cable_modem_monitor_core",
    "custom_components.cable_modem_monitor",
)

# modem.yaml fields that don't change how a set-up modem runs: metadata,
# display values, and what only setup reads from the catalog. Landing a
# user's finding edits several of them (credit, sources, status), so
# comparing them would keep that user from ever matching the catalog.
DESCRIPTIVE_FIELDS = frozenset(
    {
        "attribution",
        "brands",
        "default_host",
        "detection",
        "gaps",
        "hardware",
        "isps",
        "model_aliases",
        "notes",
        "references",
        "sources",
        "status",
    }
)

CatalogSync = Literal["adopt", "repair", "keep"]


class CustomYamlError(ValueError):
    """The edited text is not YAML, or does not match the modem.yaml schema."""


def parse_modem_yaml(text: str) -> ModemConfig:
    """Parse and schema-validate the user's modem.yaml text."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CustomYamlError(f"YAML syntax error: {exc}") from exc
    if not isinstance(data, dict):
        raise CustomYamlError("modem.yaml must be a mapping at the top level")
    try:
        return validate_modem_config(data)
    except ValidationError as exc:
        raise CustomYamlError(f"modem.yaml schema error: {exc}") from exc


def _behavior(text: str) -> Any:
    """Parsed YAML without its descriptive fields, or a sentinel that equals nothing when the text does not parse."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return object()
    if not isinstance(data, dict):
        return data
    return {key: value for key, value in data.items() if key not in DESCRIPTIVE_FIELDS}


def same_config(a: str, b: str) -> bool:
    """Whether two modem.yaml texts run a modem the same way (CONFIG_FLOW_SPEC.md § Custom Config Setup)."""
    return bool(_behavior(a) == _behavior(b))


def catalog_sync_action(*, catalog_text: str, user_text: str, base_text: str) -> CatalogSync:
    """What a custom entry does with the installed catalog file (CONFIG_FLOW_SPEC.md § Custom Config Setup)."""
    if same_config(catalog_text, user_text):
        return "adopt"
    if not same_config(catalog_text, base_text):
        return "repair"
    return "keep"


def yaml_diff(*, base_text: str, user_text: str, label: str) -> str:
    """Unified diff from the catalog text the user started from to the text in use."""
    return "".join(
        difflib.unified_diff(
            base_text.splitlines(keepends=True),
            user_text.splitlines(keepends=True),
            fromfile=f"catalog/{label}",
            tofile=f"custom/{label}",
        )
    )


class _AttemptHandler(logging.Handler):
    """Collects the attempt thread's records and passes on only what HA would have logged anyway."""

    def __init__(self, records: list[logging.LogRecord], thread_id: int, thresholds: dict[str, int]) -> None:
        """Collect ``thread_id``'s records; forward any record at or above its logger's prior level."""
        super().__init__(logging.DEBUG)
        self._records = records
        self._thread_id = thread_id
        self._thresholds = thresholds

    def emit(self, record: logging.LogRecord) -> None:
        """Keep the attempt's records; hand HA's handlers only what they would have received."""
        if record.thread == self._thread_id:
            self._records.append(record)
        matches = [name for name in self._thresholds if record.name == name or record.name.startswith(f"{name}.")]
        if not matches:
            return
        # The nearest leveled ancestor held the prior threshold; the package
        # (shortest match) is where propagation was cut, so its parent is HA's.
        threshold = self._thresholds[max(matches, key=len)]
        parent = logging.getLogger(min(matches, key=len)).parent
        if record.levelno >= threshold and parent is not None:
            parent.handle(record)


def _set_level(logger: logging.Logger, level: int) -> None:
    """Set a logger's level even when HA's logger integration pins it."""
    # HA's logger class makes setLevel a no-op for loggers named under
    # `logger: logs:`; orig_setLevel is its own bypass (logger/helpers.py).
    getattr(logger, "orig_setLevel", logger.setLevel)(level)


def _leveled_loggers() -> list[logging.Logger]:
    """The captured packages, then every descendant that has a level of its own."""
    descendants = sorted(
        name
        for name, logger in list(logging.Logger.manager.loggerDict.items())
        if isinstance(logger, logging.Logger)
        and logger.level != logging.NOTSET
        and any(name.startswith(f"{package}.") for package in _CAPTURED_LOGGERS)
    )
    return [logging.getLogger(name) for name in (*_CAPTURED_LOGGERS, *descendants)]


# One capture at a time: two would each detach the loggers from HA's
# handlers and restore each other's settings out of order.
_CAPTURE_LOCK = threading.Lock()


@contextmanager
def capture_attempt() -> Iterator[list[logging.LogRecord]]:
    """Capture every Core and integration record the calling thread emits, DEBUG and above."""
    # The loggers drop to DEBUG so the report holds every step whatever level
    # HA logs at. They stop propagating meanwhile, and the handler forwards
    # only records at or above the prior level, so HA's log gets nothing the
    # attempt added: those lines are unscrubbed, and only the report is.
    # A descendant with its own level (a module named under HA's `logger:
    # logs:`) would still drop DEBUG, so it is lowered too.
    with _CAPTURE_LOCK:
        records: list[logging.LogRecord] = []
        packages = [logging.getLogger(name) for name in _CAPTURED_LOGGERS]
        leveled = _leveled_loggers()
        saved_levels = [lg.level for lg in leveled]
        saved_propagate = [lg.propagate for lg in packages]
        thresholds = {lg.name: lg.getEffectiveLevel() for lg in leveled}
        handler = _AttemptHandler(records, threading.get_ident(), thresholds)
        for lg in leveled:
            _set_level(lg, logging.DEBUG)
        for lg in packages:
            lg.propagate = False
            lg.addHandler(handler)
        try:
            yield records
        finally:
            for lg, propagate in zip(packages, saved_propagate, strict=True):
                lg.removeHandler(handler)
                lg.propagate = propagate
            for lg, level in zip(leveled, saved_levels, strict=True):
                _set_level(lg, level)


def build_report(
    *,
    version: str,
    catalog_file: str,
    host: str,
    outcome: str,
    records: list[logging.LogRecord],
    scrub: Callable[[str], str],
) -> str:
    """The failed attempt's report, logged as one record; scrubbed and sanitized for public pasting."""
    lines = [
        "Cable Modem Monitor custom config report",
        f"integration: {version}",
        f"catalog file: {catalog_file}",
        f"host: {host}",
        f"outcome: {outcome}",
        "log:",
    ]
    for record in records:
        stamp = time.strftime("%H:%M:%S", time.localtime(record.created))
        message = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            message = f"{message} ({type(record.exc_info[1]).__name__}: {record.exc_info[1]})"
        lines.append(f"{stamp} {record.levelname} {strip_logger_prefix(record.name)}: {message}")
    return sanitize_log_message(scrub("\n".join(lines)))
