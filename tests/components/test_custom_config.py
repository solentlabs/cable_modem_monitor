"""Tests for the custom config setup path (CONFIG_FLOW_SPEC § Custom Config Setup).

TEST DATA TABLES
================
Catalog sync and YAML parsing are table-driven; tables sit at the top
of the file. Flow, repair and diagnostics tests follow.
"""

# cspell:ignore s3cret

from __future__ import annotations

import json
import logging
import string
import threading
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.components.logger import _get_logger_class
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from solentlabs.cable_modem_monitor_catalog import CATALOG_PATH
from solentlabs.cable_modem_monitor_core.models.modem_config import ModemConfig

from custom_components.cable_modem_monitor.config_flow_helpers import (
    CustomAttempt,
    _run_custom_attempt,
    async_brand_icon_url,
)
from custom_components.cable_modem_monitor.const import (
    CONF_CUSTOM_BASE_VERSION,
    CONF_CUSTOM_BASE_YAML,
    CONF_CUSTOM_MODEM_YAML,
    DOMAIN,
    VERSION,
)
from custom_components.cable_modem_monitor.custom_config import (
    DESCRIPTIVE_FIELDS,
    CustomYamlError,
    build_report,
    capture_attempt,
    catalog_sync_action,
    parse_modem_yaml,
    same_config,
)
from custom_components.cable_modem_monitor.diagnostics import _custom_config_section
from custom_components.cable_modem_monitor.repairs import async_sync_with_catalog
from tests.fixture_helpers import load_script
from tests.ha_harness import MockConfigEntry

from .conftest import FAKE_CATALOG, MOCK_ENTRY_DATA, MOCK_SINGLE_VARIANT, MOCK_SUMMARIES, MOCK_VALIDATION_RESULT

_CF = "custom_components.cable_modem_monitor.config_flow"
_OPTIONS_STEPS = json.loads(
    (Path(__file__).resolve().parents[2] / "custom_components/cable_modem_monitor/strings.json").read_text(
        encoding="utf-8"
    )
)["options"]["step"]
_REPAIRS = "custom_components.cable_modem_monitor.repairs"

# Any catalog modem.yaml: the tests need valid text, not a particular modem.
_CATALOG_YAML = next(iter(sorted(CATALOG_PATH.glob("**/modem.yaml")))).read_text(encoding="utf-8")

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

# =============================================================================
# Test Data Tables
# =============================================================================

# ┌───────────────────────┬───────────────────┬───────────────────┬─────────┬──────────────────────────┐
# │ catalog               │ user              │ base              │ action  │ description              │
# ├───────────────────────┼───────────────────┼───────────────────┼─────────┼──────────────────────────┤
# │ a: 1                  │ a: 1              │ a: 0              │ adopt   │ catalog caught up        │
# │ a: 1  # comment       │ a: 1              │ a: 0              │ adopt   │ comments don't count     │
# │ {b: 2, a: 1}          │ a: 1\nb: 2        │ a: 0              │ adopt   │ key order doesn't count  │
# │ a: 2                  │ a: 1              │ a: 0              │ repair  │ catalog changed, differs │
# │ a: 0                  │ a: 1              │ a: 0              │ keep    │ catalog unchanged        │
# │ a: 0                  │ a: 1              │ "a: 0  # old"     │ keep    │ base comments ignored    │
# │ a: 1, notes: new      │ a: 1, notes: old  │ a: 0, notes: old  │ adopt   │ notes don't count        │
# │ a: 0, notes: new      │ a: 1, notes: old  │ a: 0, notes: old  │ keep    │ only the notes changed   │
# │ "a: [1"               │ "a: [1"           │ a: 0              │ repair  │ unparseable never match  │
# │ "- 1"                 │ a: 1              │ a: 0              │ repair  │ not a mapping            │
# └───────────────────────┴───────────────────┴───────────────────┴─────────┴──────────────────────────┘
#
# fmt: off
SYNC_CASES = [
    ("a: 1\n",            "a: 1\n",       "a: 0\n",          "adopt",  "catalog caught up"),
    ("a: 1  # comment\n", "a: 1\n",       "a: 0\n",          "adopt",  "comments don't count"),
    ("{b: 2, a: 1}\n",    "a: 1\nb: 2\n", "a: 0\n",          "adopt",  "key order doesn't count"),
    ("a: 2\n",            "a: 1\n",       "a: 0\n",          "repair", "catalog changed, differs"),
    ("a: 0\n",            "a: 1\n",       "a: 0\n",          "keep",   "catalog unchanged"),
    ("a: 0\n",            "a: 1\n",       "a: 0  # old\n",   "keep",   "base comments ignored"),
    ("a: 1\nnotes: new\n", "a: 1\nnotes: old\n", "a: 0\nnotes: old\n", "adopt", "notes don't count"),
    ("a: 0\nnotes: new\n", "a: 1\nnotes: old\n", "a: 0\nnotes: old\n", "keep", "only the notes changed"),
    ("a: [1",             "a: [1",        "a: 0\n",          "repair", "unparseable never match"),
    ("- 1\n",             "a: 1\n",       "a: 0\n",          "repair", "not a mapping"),
]
# fmt: on

# ┌──────────────────────────┬──────────────────────┬──────────────────────┐
# │ text                     │ message fragment     │ description          │
# ├──────────────────────────┼──────────────────────┼──────────────────────┤
# │ "a: [1"                  │ "YAML syntax"        │ not YAML             │
# │ "- 1"                    │ "mapping"            │ not a mapping        │
# │ "unknown_key: 1"         │ "schema"             │ fails ModemConfig    │
# └──────────────────────────┴──────────────────────┴──────────────────────┘
#
# fmt: off
BAD_YAML_CASES = [
    ("a: [1",          "YAML syntax", "not YAML"),
    ("- 1\n",          "mapping",     "not a mapping"),
    ("unknown_key: 1", "schema",      "fails ModemConfig"),
]
# fmt: on

# ┌────────────────────────────────────────────┬──────────────────────────────────┐
# │ logger named under HA's `logger: logs:`    │ description                      │
# ├────────────────────────────────────────────┼──────────────────────────────────┤
# │ solentlabs.cable_modem_monitor_core        │ package level set by the user    │
# │ solentlabs.cable_modem_monitor_core.test   │ a module's own level set         │
# └────────────────────────────────────────────┴──────────────────────────────────┘
#
# fmt: off
HA_LEVEL_OVERRIDE_CASES = [
    ("solentlabs.cable_modem_monitor_core",       "package level set by the user"),
    ("solentlabs.cable_modem_monitor_core.test",  "a module's own level set"),
]
# fmt: on


# =============================================================================
# Pure helpers
# =============================================================================


@pytest.mark.parametrize(("catalog", "user", "base", "action", "desc"), SYNC_CASES, ids=[c[-1] for c in SYNC_CASES])
def test_catalog_sync_action(catalog: str, user: str, base: str, action: str, desc: str):
    """The startup rule compares parsed YAML (CONFIG_FLOW_SPEC § Custom Config Setup)."""
    assert catalog_sync_action(catalog_text=catalog, user_text=user, base_text=base) == action, desc


@pytest.mark.parametrize("field", sorted(DESCRIPTIVE_FIELDS))
def test_descriptive_fields_do_not_count(field: str):
    """A field that doesn't change how a set-up modem runs is a real schema field and is not compared."""
    assert field in ModemConfig.model_fields
    assert same_config(f"a: 1\n{field}: old\n", f"a: 1\n{field}: new\n")


@pytest.mark.parametrize("field", sorted(set(ModemConfig.model_fields) - DESCRIPTIVE_FIELDS))
def test_every_other_field_counts(field: str):
    """A difference in any other field keeps two configs apart."""
    assert not same_config(f"{field}: old\n", f"{field}: new\n")


@pytest.mark.parametrize(("text", "fragment", "desc"), BAD_YAML_CASES, ids=[c[-1] for c in BAD_YAML_CASES])
def test_parse_modem_yaml_rejects(text: str, fragment: str, desc: str):
    """Bad text raises CustomYamlError before anything reaches the modem."""
    with pytest.raises(CustomYamlError, match=fragment):
        parse_modem_yaml(text)


def test_parse_modem_yaml_accepts_catalog_text():
    """Catalog text is valid custom config text."""
    assert parse_modem_yaml(_CATALOG_YAML) is not None


def test_capture_attempt_keeps_this_threads_debug_records_and_restores_levels():
    """DEBUG records from the attempt's thread are captured; other threads' are not."""
    core = logging.getLogger("solentlabs.cable_modem_monitor_core.test")
    parent = logging.getLogger("solentlabs.cable_modem_monitor_core")
    level_before = parent.level

    with capture_attempt() as records:
        core.debug("from the attempt")
        other = threading.Thread(target=lambda: core.debug("from another thread"))
        other.start()
        other.join()

    assert [r.getMessage() for r in records] == ["from the attempt"]
    assert parent.level == level_before


def test_capture_attempt_keeps_added_debug_lines_out_of_has_log():
    """HA's handlers get only what they got before the capture; the report gets every line."""
    package = logging.getLogger("solentlabs.cable_modem_monitor_core")
    child = logging.getLogger("solentlabs.cable_modem_monitor_core.test")
    package.setLevel(logging.INFO)
    seen: list[str] = []

    class _Sink(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record.getMessage())

    sink = _Sink(logging.DEBUG)
    logging.getLogger().addHandler(sink)
    try:
        with capture_attempt() as records:
            child.debug("detail only the report should hold")
            child.warning("a line HA logs anyway")
    finally:
        logging.getLogger().removeHandler(sink)

    assert [r.getMessage() for r in records] == ["detail only the report should hold", "a line HA logs anyway"]
    assert seen == ["a line HA logs anyway"]
    assert package.propagate is True


@pytest.mark.parametrize(("configured", "desc"), HA_LEVEL_OVERRIDE_CASES, ids=[c[-1] for c in HA_LEVEL_OVERRIDE_CASES])
def test_capture_attempt_keeps_debug_under_ha_logger_overrides(configured: str, desc: str, monkeypatch):
    """HA's logger class ignores setLevel on a configured logger; the report still gets DEBUG."""
    configured_logger = logging.getLogger(configured)
    # HA's own class: setLevel is a no-op for a logger named in `logger: logs:`.
    level_before = configured_logger.level
    monkeypatch.setattr(configured_logger, "__class__", _get_logger_class({configured: logging.INFO}))
    # The base method is what HA's orig_setLevel calls; HA's override ignores setLevel here.
    logging.Logger.setLevel(configured_logger, logging.INFO)
    try:
        with capture_attempt() as records:
            logging.getLogger("solentlabs.cable_modem_monitor_core.test").debug("Form login: POST /login")

        assert [r.getMessage() for r in records] == ["Form login: POST /login"], desc
        assert configured_logger.level == logging.INFO, desc
    finally:
        logging.Logger.setLevel(configured_logger, level_before)


def test_build_report_scrubs_and_sanitizes():
    """The report goes through the caller's scrub and the diagnostics sanitizer."""
    record = logging.LogRecord(
        "solentlabs.cable_modem_monitor_core.auth", logging.WARNING, "", 0, "sent s3cret to 10.1.2.3", None, None
    )

    report = build_report(
        version="9.9.9",
        catalog_file="maker/model/modem.yaml",
        host="https://192.168.100.1",
        outcome="invalid_auth",
        records=[record],
        scrub=lambda text: text.replace("s3cret", "[REDACTED]"),
    )

    assert "custom config report" in report
    assert "outcome: invalid_auth" in report
    assert "s3cret" not in report
    assert "10.1.2.3" not in report


def test_report_header_carries_the_phrase_translations_keep():
    """The strings tell users to search the log for this phrase, and the checker keeps it in English (#243)."""
    phrase = "custom config report"
    report = build_report(
        version="9.9.9", catalog_file="m/modem.yaml", host="192.168.100.1", outcome="x", records=[], scrub=str
    )
    assert phrase in report.splitlines()[0]
    assert phrase in load_script("scripts/dev/check-translations-sync.py")._KEEP_ENGLISH


def test_run_custom_attempt_reports_the_failure_and_its_records():
    """A failed attempt returns the exception and every record it logged, scrubbed of the password."""

    def failing_validation(*args: Any) -> dict[str, Any]:
        logging.getLogger("solentlabs.cable_modem_monitor_core.auth").info("posting pw-123")
        raise PermissionError("auth_error:invalid_auth:rejected")

    with patch("custom_components.cable_modem_monitor.config_flow_helpers._run_validation", failing_validation):
        attempt = _run_custom_attempt("192.168.100.1", None, "admin", "pw-123", Path("/x"), None, "a: 1")

    assert attempt.validation is None
    assert isinstance(attempt.error, PermissionError)
    assert [r.getMessage() for r in attempt.records] == ["posting pw-123"]
    assert attempt.scrub("posting pw-123") == "posting [REDACTED]"


# =============================================================================
# Config flow — custom config path
# =============================================================================


async def _reach_custom_config_step(hass: HomeAssistant) -> Any:
    """Manufacturer → model → connection with the toggle on, twice for the no-login TPS-2000 → custom_config."""
    result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"manufacturer": "all_manufacturers"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"model": "Solent Labs/TPS-2000", "entity_prefix": "none"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"host": "192.168.100.1", "edit_modem_config": True}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"host": "192.168.100.1", "edit_modem_config": True}
    )


def _flow_patches(attempt: CustomAttempt) -> Any:
    """Catalog, variant list and attempt stubs for a custom config flow."""
    return (
        patch(f"{_CF}.load_modem_catalog", return_value=MOCK_SUMMARIES),
        patch(f"{_CF}.load_variant_list", return_value=MOCK_SINGLE_VARIANT),
        patch(f"{_CF}.CATALOG_PATH", FAKE_CATALOG),
        patch(f"{_CF}.read_variant_yaml", return_value=_CATALOG_YAML),
        patch(f"{_CF}.run_custom_attempt", AsyncMock(return_value=attempt)),
        patch("custom_components.cable_modem_monitor.async_setup_entry", return_value=True),
    )


async def test_setup_opens_on_the_manufacturer_step(hass: HomeAssistant):
    """No menu: the flow opens on Step 1a, which carries the icon placeholder."""
    with patch(f"{_CF}.load_modem_catalog", return_value=MOCK_SUMMARIES):
        result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manufacturer"
    assert set(result["description_placeholders"]) == {"icon"}


async def test_toggle_on_a_no_login_modem_rerenders_step_3_with_credentials(hass: HomeAssistant):
    """The first toggle-on submit re-shows Step 3 with credential fields and the toggle still on."""
    failed = CustomAttempt(validation=None, error=None, records=[], scrub=lambda t: t)
    p = _flow_patches(failed)
    with p[0], p[1], p[2], p[3], p[4] as attempt_mock, p[5]:
        result: Any = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"manufacturer": "all_manufacturers"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"model": "Solent Labs/TPS-2000", "entity_prefix": "none"}
        )
        before = {str(k) for k in result["data_schema"].schema}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"host": "192.168.100.1", "edit_modem_config": True}
        )

    assert "username" not in before
    assert result["step_id"] == "connection"
    defaults = {str(k): k.default() for k in result["data_schema"].schema}
    assert {"username", "password"} <= set(defaults)
    assert defaults["edit_modem_config"] is True
    attempt_mock.assert_not_called()


async def test_custom_path_opens_the_editor_with_the_catalog_text(hass: HomeAssistant):
    """After Step 3 the custom path shows the variant's modem.yaml instead of validating."""
    failed = CustomAttempt(validation=None, error=None, records=[], scrub=lambda t: t)
    p = _flow_patches(failed)
    with p[0], p[1], p[2], p[3], p[4] as attempt_mock, p[5]:
        result: Any = await _reach_custom_config_step(hass)

    assert result["step_id"] == "custom_config"
    defaults = {str(k): k.default() for k in result["data_schema"].schema}
    assert defaults["modem_config"] == _CATALOG_YAML
    attempt_mock.assert_not_called()


async def test_failed_attempt_keeps_the_form_and_logs_one_report(hass: HomeAssistant, caplog: pytest.LogCaptureFixture):
    """A failure re-shows the form with the error and writes the report as one WARNING."""
    failed = CustomAttempt(
        validation=None, error=PermissionError("auth_error:invalid_auth:rejected"), records=[], scrub=lambda t: t
    )
    p = _flow_patches(failed)
    with p[0], p[1], p[2], p[3], p[4], p[5]:
        result: Any = await _reach_custom_config_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"modem_config": "edited: true"}
        )

    assert result["step_id"] == "custom_config"
    assert result["errors"] == {"base": "custom_attempt_failed"}
    reports = [r for r in caplog.records if "custom config report" in r.getMessage()]
    assert len(reports) == 1
    assert reports[0].levelno == logging.WARNING
    assert "host: 192.168.100.1" in reports[0].getMessage()
    assert "outcome: invalid_auth: rejected" in reports[0].getMessage()


async def test_passing_attempt_creates_the_entry_with_the_custom_fields(hass: HomeAssistant):
    """A pass creates the entry carrying the user's text, its base, and the base version."""
    passed = CustomAttempt(validation=dict(MOCK_VALIDATION_RESULT), error=None, records=[], scrub=lambda t: t)
    p = _flow_patches(passed)
    with p[0], p[1], p[2], p[3], p[4], p[5]:
        result: Any = await _reach_custom_config_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"modem_config": "edited: true"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_CUSTOM_MODEM_YAML] == "edited: true"
    assert result["data"][CONF_CUSTOM_BASE_YAML] == _CATALOG_YAML
    assert result["data"][CONF_CUSTOM_BASE_VERSION]


# =============================================================================
# Options flow — editing a saved custom entry
# =============================================================================


async def _configure_custom_entry(hass: HomeAssistant, attempt: CustomAttempt, modem_config: str) -> tuple[Any, Any]:
    """Open Configure on a custom entry and submit ``modem_config``; return (entry, result)."""
    entry = _custom_entry(hass, user="a: 1\n", base="a: 0\n")
    with (
        patch(f"{_CF}.CATALOG_PATH", FAKE_CATALOG),
        patch(f"{_CF}.run_custom_attempt", AsyncMock(return_value=attempt)),
        patch("custom_components.cable_modem_monitor.async_setup_entry", return_value=True),
    ):
        result: Any = await hass.config_entries.options.async_init(entry.entry_id)
        form = {str(k): k.default() for k in result["data_schema"].schema}
        form.update(modem_config=modem_config, password="")
        result = await hass.config_entries.options.async_configure(result["flow_id"], user_input=form)
    return entry, result


async def test_configure_shows_the_saved_config_on_custom_entries_only(hass: HomeAssistant):
    """A custom entry's Configure opens custom_config with its text; an ordinary entry's has no config field."""
    custom = _custom_entry(hass, user="a: 1\n", base="a: 0\n")
    ordinary = MockConfigEntry(domain=DOMAIN, data=dict(MOCK_ENTRY_DATA))
    ordinary.add_to_hass(hass)

    custom_form: Any = await hass.config_entries.options.async_init(custom.entry_id)
    ordinary_form: Any = await hass.config_entries.options.async_init(ordinary.entry_id)

    assert custom_form["step_id"] == "custom_config"
    assert {str(k): k.default() for k in custom_form["data_schema"].schema}["modem_config"] == "a: 1\n"
    assert ordinary_form["step_id"] == "init"
    assert "modem_config" not in {str(k) for k in ordinary_form["data_schema"].schema}


def _strings_under(node: Any) -> list[str]:
    """Every string in a strings.json step, including its field labels and help."""
    if isinstance(node, str):
        return [node]
    return [text for child in node.values() for text in _strings_under(child)] if isinstance(node, dict) else []


async def test_configure_forms_pass_the_placeholders_their_strings_use(hass: HomeAssistant):
    """The options form picks its step at runtime, so tests/components/test_translation_placeholders.py cannot."""
    custom = _custom_entry(hass, user="a: 1\n", base="a: 0\n")
    ordinary = MockConfigEntry(domain=DOMAIN, data=dict(MOCK_ENTRY_DATA))
    ordinary.add_to_hass(hass)

    for entry in (custom, ordinary):
        form: Any = await hass.config_entries.options.async_init(entry.entry_id)
        used = {
            field
            for text in _strings_under(_OPTIONS_STEPS[form["step_id"]])
            for _, field, _, _ in string.Formatter().parse(text)
            if field is not None
        }
        assert set(form["description_placeholders"] or {}) == used, form["step_id"]


async def test_configure_failure_logs_the_report_and_saves_nothing(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
):
    """A failed test re-shows the form with the user's text and leaves the entry as it was."""
    failed = CustomAttempt(
        validation=None, error=PermissionError("auth_error:invalid_auth:rejected"), records=[], scrub=lambda t: t
    )

    entry, result = await _configure_custom_entry(hass, failed, "a: 2\n")

    assert result["step_id"] == "custom_config"
    assert result["errors"] == {"base": "custom_attempt_failed"}
    assert {str(k): k.default() for k in result["data_schema"].schema}["modem_config"] == "a: 2\n"
    assert len([r for r in caplog.records if "custom config report" in r.getMessage()]) == 1
    assert entry.data[CONF_CUSTOM_MODEM_YAML] == "a: 1\n"


async def test_configure_rejects_an_out_of_range_interval_before_testing(hass: HomeAssistant):
    """The custom config Configure screen refuses a bad interval on its field and never runs the test."""
    entry = _custom_entry(hass, user="a: 1\n", base="a: 0\n")
    attempt = AsyncMock()
    with (
        patch(f"{_CF}.CATALOG_PATH", FAKE_CATALOG),
        patch(f"{_CF}.run_custom_attempt", attempt),
        patch("custom_components.cable_modem_monitor.async_setup_entry", return_value=True),
    ):
        result: Any = await hass.config_entries.options.async_init(entry.entry_id)
        form = {str(k): k.default() for k in result["data_schema"].schema}
        form.update(password="", scan_interval={"hours": 0, "minutes": 0, "seconds": 5})
        result = await hass.config_entries.options.async_configure(result["flow_id"], user_input=form)

    assert result["step_id"] == "custom_config"
    assert result["errors"] == {"scan_interval": "scan_interval_out_of_range"}
    attempt.assert_not_called()


async def test_configure_pass_saves_the_text_and_keeps_the_base(hass: HomeAssistant):
    """A pass stores the new text; the base text, base version and password stay."""
    passed = CustomAttempt(validation=dict(MOCK_VALIDATION_RESULT), error=None, records=[], scrub=lambda t: t)

    entry, result = await _configure_custom_entry(hass, passed, "a: 2\n")

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_CUSTOM_MODEM_YAML] == "a: 2\n"
    assert entry.data[CONF_CUSTOM_BASE_YAML] == "a: 0\n"
    assert entry.data[CONF_CUSTOM_BASE_VERSION] == "1"
    assert entry.data["password"] == MOCK_ENTRY_DATA["password"]


# =============================================================================
# Options flow — switching an ordinary entry to a custom config
# =============================================================================

# ┌──────────────────┬───────────────┬──────────────────────────────┐
# │ submitted text   │ custom fields │ description                  │
# ├──────────────────┼───────────────┼──────────────────────────────┤
# │ "edited: true"   │ stored        │ edited text makes it custom  │
# │ catalog text     │ absent        │ unchanged text stays catalog │
# └──────────────────┴───────────────┴──────────────────────────────┘
#
# fmt: off
SWITCH_PASS_CASES = [
    ("edited: true\n", True,  "edited text makes it custom"),
    (_CATALOG_YAML,    False, "unchanged text stays catalog"),
]
# fmt: on


async def _switch_ordinary_entry(
    hass: HomeAssistant, attempt: CustomAttempt, *, first: dict[str, Any], modem_config: str | None
) -> tuple[Any, Any, AsyncMock]:
    """Configure an ordinary entry with the toggle on, then submit ``modem_config`` unless None."""
    entry = MockConfigEntry(domain=DOMAIN, data=dict(MOCK_ENTRY_DATA))
    entry.add_to_hass(hass)
    attempt_mock = AsyncMock(return_value=attempt)
    with (
        patch(f"{_CF}.CATALOG_PATH", FAKE_CATALOG),
        patch(f"{_CF}.read_variant_yaml", return_value=_CATALOG_YAML),
        patch(f"{_CF}.run_custom_attempt", attempt_mock),
        patch("custom_components.cable_modem_monitor.async_setup_entry", return_value=True),
    ):
        result: Any = await hass.config_entries.options.async_init(entry.entry_id)
        form = {str(k): k.default() for k in result["data_schema"].schema}
        form.update({"password": "", "edit_modem_config": True, **first})
        result = await hass.config_entries.options.async_configure(result["flow_id"], user_input=form)
        if modem_config is not None:
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], user_input={"modem_config": modem_config}
            )
    return entry, result, attempt_mock


async def test_switch_toggle_is_off_by_default_on_ordinary_entries(hass: HomeAssistant):
    """An ordinary entry's Configure offers the toggle, off."""
    entry = MockConfigEntry(domain=DOMAIN, data=dict(MOCK_ENTRY_DATA))
    entry.add_to_hass(hass)

    result: Any = await hass.config_entries.options.async_init(entry.entry_id)

    assert {str(k): k.default() for k in result["data_schema"].schema}["edit_modem_config"] is False


async def test_switch_opens_a_yaml_only_editor_with_the_catalog_text(hass: HomeAssistant):
    """The toggle skips validation and opens custom_config with only the modem config field, from the catalog."""
    failed = CustomAttempt(validation=None, error=None, records=[], scrub=lambda t: t)
    with patch(f"{_CF}.OptionsFlowHandler._async_validate") as validate:
        _, result, attempt = await _switch_ordinary_entry(hass, failed, first={"host": "10.0.0.1"}, modem_config=None)

    assert result["step_id"] == "custom_config"
    defaults = {str(k): k.default() for k in result["data_schema"].schema}
    assert defaults == {"modem_config": _CATALOG_YAML}
    assert set(result["description_placeholders"]) == {"guide_url", "logs_url"}
    validate.assert_not_called()
    attempt.assert_not_called()


@pytest.mark.parametrize(("text", "custom", "desc"), SWITCH_PASS_CASES, ids=[c[-1] for c in SWITCH_PASS_CASES])
async def test_switch_pass_keeps_the_entry_and_stores_custom_fields_only_for_edited_text(
    hass: HomeAssistant, text: str, custom: bool, desc: str
):
    """A pass updates the same entry; edited text adds the custom fields with the catalog text as base."""
    passed = CustomAttempt(validation=dict(MOCK_VALIDATION_RESULT), error=None, records=[], scrub=lambda t: t)

    entry, result, _ = await _switch_ordinary_entry(hass, passed, first={}, modem_config=text)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [e.entry_id for e in hass.config_entries.async_entries(DOMAIN)] == [entry.entry_id]
    assert (CONF_CUSTOM_MODEM_YAML in entry.data) is custom
    if custom:
        assert entry.data[CONF_CUSTOM_MODEM_YAML] == text
        assert entry.data[CONF_CUSTOM_BASE_YAML] == _CATALOG_YAML
        assert entry.data[CONF_CUSTOM_BASE_VERSION] == VERSION


async def test_switch_failure_saves_nothing(hass: HomeAssistant):
    """A failed attempt re-shows the editor and leaves the entry on its catalog file."""
    failed = CustomAttempt(
        validation=None, error=PermissionError("auth_error:invalid_auth:rejected"), records=[], scrub=lambda t: t
    )

    entry, result, _ = await _switch_ordinary_entry(hass, failed, first={}, modem_config="edited: true\n")

    assert result["step_id"] == "custom_config"
    assert result["errors"] == {"base": "custom_attempt_failed"}
    assert {str(k): k.default() for k in result["data_schema"].schema} == {"modem_config": "edited: true\n"}
    assert entry.data == MOCK_ENTRY_DATA


async def test_switch_aborts_when_the_catalog_file_is_gone(hass: HomeAssistant):
    """No catalog file to start from aborts as Configure's validation does, leaving the entry as it was."""
    entry = MockConfigEntry(domain=DOMAIN, data=dict(MOCK_ENTRY_DATA))
    entry.add_to_hass(hass)
    with (
        patch(f"{_CF}.CATALOG_PATH", FAKE_CATALOG),
        patch(f"{_CF}.read_variant_yaml", side_effect=FileNotFoundError),
    ):
        result: Any = await hass.config_entries.options.async_init(entry.entry_id)
        form = {str(k): k.default() for k in result["data_schema"].schema}
        form.update({"password": "", "edit_modem_config": True})
        result = await hass.config_entries.options.async_configure(result["flow_id"], user_input=form)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unknown_model"
    assert entry.data == MOCK_ENTRY_DATA


async def test_switch_tests_with_the_first_forms_connection_fields(hass: HomeAssistant):
    """The attempt uses the host and password submitted with the toggle, and a pass saves them."""
    passed = CustomAttempt(validation=dict(MOCK_VALIDATION_RESULT), error=None, records=[], scrub=lambda t: t)

    entry, _, attempt = await _switch_ordinary_entry(
        hass, passed, first={"host": "10.0.0.1", "password": "new-pass"}, modem_config="a: 1\n"
    )

    assert attempt.call_args.kwargs["host"] == "10.0.0.1"
    assert attempt.call_args.kwargs["password"] == "new-pass"
    assert entry.data["host"] == "10.0.0.1"
    assert entry.data["password"] == "new-pass"


# =============================================================================
# Startup catalog sync
# =============================================================================


def _custom_fields(*, user: str, base: str) -> dict[str, str]:
    """The three entry fields a custom config setup stores."""
    return {CONF_CUSTOM_MODEM_YAML: user, CONF_CUSTOM_BASE_YAML: base, CONF_CUSTOM_BASE_VERSION: "1"}


def _custom_entry(hass: HomeAssistant, *, user: str, base: str) -> MockConfigEntry:
    """A custom config entry added to hass."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**MOCK_ENTRY_DATA, **_custom_fields(user=user, base=base)},
    )
    entry.add_to_hass(hass)
    return entry


async def test_sync_adopts_an_identical_catalog_file_and_notifies(hass: HomeAssistant):
    """Catalog equal to the user's text: custom fields dropped, user notified."""
    entry = _custom_entry(hass, user="a: 1\n", base="a: 0\n")
    calls = MagicMock()
    hass.services.async_register("persistent_notification", "create", calls)

    with patch(f"{_REPAIRS}.read_variant_yaml", return_value="a: 1  # now in the catalog\n"):
        await async_sync_with_catalog(hass, entry)
        await hass.async_block_till_done()

    assert CONF_CUSTOM_MODEM_YAML not in entry.data
    assert calls.call_count == 1


async def test_sync_raises_a_repair_when_the_catalog_changed(hass: HomeAssistant):
    """Catalog changed and differs from the user's text: fixable repair, custom fields kept."""
    entry = _custom_entry(hass, user="a: 1\n", base="a: 0\n")

    with patch(f"{_REPAIRS}.read_variant_yaml", return_value="a: 2\n"):
        await async_sync_with_catalog(hass, entry)

    issue = ir.async_get(hass).async_get_issue(DOMAIN, f"custom_config_catalog_changed_{entry.entry_id}")
    assert issue is not None and issue.is_fixable
    assert entry.data[CONF_CUSTOM_MODEM_YAML] == "a: 1\n"


async def test_sync_keeps_the_users_text_when_the_catalog_is_unchanged(hass: HomeAssistant):
    """Catalog unchanged since setup: nothing happens."""
    entry = _custom_entry(hass, user="a: 1\n", base="a: 0\n")

    with patch(f"{_REPAIRS}.read_variant_yaml", return_value="a: 0\n"):
        await async_sync_with_catalog(hass, entry)

    assert entry.data[CONF_CUSTOM_MODEM_YAML] == "a: 1\n"
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"custom_config_catalog_changed_{entry.entry_id}") is None


# =============================================================================
# Diagnostics
# =============================================================================


def test_diagnostics_carry_the_diff_for_custom_entries_only():
    """The custom_config block holds the base→user diff; other entries get none."""
    custom = {**MOCK_ENTRY_DATA, **_custom_fields(user="a: 1\n", base="a: 0\n")}

    section = _custom_config_section(custom)["custom_config"]

    assert "-a: 0" in section["diff"] and "+a: 1" in section["diff"]
    assert _custom_config_section(MOCK_ENTRY_DATA) == {}


async def test_sync_keeps_the_users_text_when_the_catalog_file_is_gone(hass: HomeAssistant):
    """A catalog that dropped the variant file leaves the custom config in use."""
    entry = _custom_entry(hass, user="a: 1\n", base="a: 0\n")

    with patch(f"{_REPAIRS}.read_variant_yaml", side_effect=FileNotFoundError("gone")):
        await async_sync_with_catalog(hass, entry)

    assert entry.data[CONF_CUSTOM_MODEM_YAML] == "a: 1\n"


async def test_unchanged_catalog_text_creates_an_ordinary_entry(hass: HomeAssistant):
    """Submitting the catalog text as-is (comments aside) stores no custom fields."""
    passed = CustomAttempt(validation=dict(MOCK_VALIDATION_RESULT), error=None, records=[], scrub=lambda t: t)
    p = _flow_patches(passed)
    with p[0], p[1], p[2], p[3], p[4], p[5]:
        result: Any = await _reach_custom_config_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={"modem_config": _CATALOG_YAML + "# note\n"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_CUSTOM_MODEM_YAML not in result["data"]


async def test_brand_icon_is_served_once_and_skipped_without_http(hass: HomeAssistant):
    """The first screen's icon path is registered once; a headless HA gets no icon."""
    assert await async_brand_icon_url(hass) is None

    hass.config.components.add("http")
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    first = await async_brand_icon_url(hass)
    second = await async_brand_icon_url(hass)

    assert first == second == "/cable_modem_monitor/static/setup-icon.svg"
    hass.http.async_register_static_paths.assert_awaited_once()
