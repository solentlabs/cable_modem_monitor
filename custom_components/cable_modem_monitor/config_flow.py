"""Config flow for Cable Modem Monitor integration.

Four-step setup wizard that guides the user from "I want to monitor
my modem" to a working integration entry:

    Step 1a  — Select manufacturer ("Auto-detect", "All", or a name)
    Step 1b  — Select model + entity prefix
    Step 2   — Select variant  (skipped for single-variant modems)
    Step 3   — Enter connection details (host, credentials, Edit modem config toggle)
    Step 4   — Validate  (inside the Step 3 submit)

With the toggle on, Steps 1a-3 are followed by a loop on the variant's
modem.yaml until an attempt passes (CONFIG_FLOW_SPEC § Custom Config Setup).

Plus:
    Options flow  — change host, credentials, prefix, intervals
    Reauth flow   — re-enter credentials when circuit breaker opens

See CONFIG_FLOW_SPEC.md for the full specification.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from solentlabs.cable_modem_monitor_catalog import CATALOG_PATH
from solentlabs.cable_modem_monitor_core.catalog_manager import (
    ModemSummary,
    VariantInfo,
)
from solentlabs.cable_modem_monitor_core.detection import detect
from solentlabs.cable_modem_monitor_core.orchestration.events import DetectionChosen
from solentlabs.cable_modem_monitor_core.orchestration.logging import log_event

from .config_flow_detect import NO_ANSWER_ROW, DetectionPlan, Tier1, markdown_literal, plan_detection
from .config_flow_helpers import (
    AUTH_STRATEGY_LABELS,
    CustomAttempt,
    async_auth_strategy_labels,
    async_brand_icon_url,
    build_model_display_name,
    build_model_options,
    default_health_check_interval,
    format_variant_labels,
    get_manufacturers,
    load_modem_catalog,
    load_variant_list,
    read_variant_yaml,
    restart_requires_credentials,
    run_custom_attempt,
    validate_connection,
)
from .const import (
    CONF_CHANNEL_IDENTITY,
    CONF_CHANNEL_ONBOARDING_ELIGIBLE,
    CONF_CUSTOM_BASE_VERSION,
    CONF_CUSTOM_BASE_YAML,
    CONF_CUSTOM_MODEM_YAML,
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
    CONF_USER_SELECTED_MODEM,
    CONF_VARIANT,
    DEFAULT_HEALTH_CHECK_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_HEALTH_CHECK_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_HEALTH_CHECK_INTERVAL,
    MIN_SCAN_INTERVAL,
    VERSION,
    ChannelIdentity,
    EntityPrefix,
)
from .custom_config import CustomYamlError, build_report, same_config
from .lib.host_validation import parse_host_input

_LOGGER = logging.getLogger(__name__)

# Sentinel value for the "All manufacturers" option
_ALL_MANUFACTURERS = "all_manufacturers"

# Sentinel value for the "Auto-detect" option (CONFIG_FLOW_SPEC § Auto-detect)
_AUTO_DETECT = "auto_detect"

# Values of the confirm page's three-way choice (CONFIG_FLOW_SPEC § Auto-detect)
_CONFIRM_YES = "yes"
_CONFIRM_OTHERS = "others"
_CONFIRM_MANUAL = "manual"

# Sentinel value for the default variant (modem.yaml, name=None).
# HA's SelectSelector rejects empty-string option values.
_DEFAULT_VARIANT = "__default__"

# Supported-modem list linked from the model step. Passed as the {catalog_url}
# description placeholder, not written into strings.json, so translators never touch the URL.
_CATALOG_MODEM_LIST_URL = "https://github.com/solentlabs/cable_modem_monitor/blob/main/packages/cable_modem_monitor_catalog/README.md#supported-modems"

# Modem-request guide linked from the no-match page, passed as the {request_url}
# description placeholder like the catalog list URL.
_MODEM_REQUEST_URL = "https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/MODEM_REQUEST.md"

# Custom config step: the user guide and HA's log page, where each failed
# attempt's report lands (CONFIG_FLOW_SPEC § Custom Config Setup).
_CUSTOM_CONFIG_GUIDE_URL = "https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/CUSTOM_CONFIG.md"
_HA_LOGS_PATH = "/config/logs"
_FIELD_MODEM_CONFIG = "modem_config"
# Configure toggle that switches an ordinary entry to a custom config (CONFIG_FLOW_SPEC § Custom Config Setup).
_FIELD_EDIT_MODEM_CONFIG = "edit_modem_config"

# Cooloff window before options-flow validation re-auths the modem.
# Some modems (e.g. MB7621) only allow one logged-in session and
# silently invalidate older sessions when overlapping auths arrive.
# Wait until no collection is in flight and a quiet window has
# elapsed since the last successful collection.
_COOLOFF_QUIET_SECONDS = 5.0
_COOLOFF_POLL_SECONDS = 0.5
_COOLOFF_TIMEOUT_SECONDS = 30.0


# =============================================================================
# Validation error mapping
# =============================================================================


def _validation_error_key(exc: Exception) -> str:
    """Map a validation exception to its strings.json error key."""
    # _raise_validation_failure encodes the classified key as
    # "{kind}:{key}:{message}". The per-type fallbacks cover exceptions
    # raised before classification ran, e.g. protocol detection.
    if isinstance(exc, ConnectionError):
        return "network_unreachable"
    parts = str(exc).split(":", 2)
    if len(parts) >= 2:
        return parts[1]
    return "invalid_auth" if isinstance(exc, PermissionError) else "unknown"


def _validation_failure_key(exc: Exception) -> str:
    """Map any validation failure to its strings.json error key, logging unexpected ones."""
    if isinstance(exc, (ConnectionError, PermissionError, RuntimeError)):
        return _validation_error_key(exc)
    if isinstance(exc, CustomYamlError):
        return "custom_yaml_invalid"
    _LOGGER.error("Unexpected validation error", exc_info=exc)
    return "unknown"


def _catalog_file_label(modem_dir: str, variant: str | None) -> str:
    """The variant file, relative to the catalog (e.g. ``arris/sb8200/modem.yaml``)."""
    return f"{modem_dir}/modem-{variant}.yaml" if variant else f"{modem_dir}/modem.yaml"


def _log_custom_failure(attempt: CustomAttempt, *, catalog_file: str, host: str) -> str:
    """Log a failed custom config attempt's report; return the form error key."""
    error = attempt.error or RuntimeError("unknown")
    error_key = _validation_failure_key(error)
    # The report carries the detail (an LLM reads it); the form points at
    # the report instead of reusing normal setup's credential advice,
    # since an edited config fails a login as readily as a bad password.
    detail = str(error)
    if detail.startswith(("auth_error:", "collection_error:")):
        detail = detail.split(":", 2)[-1]  # drop the "{kind}:{key}:" encoding
    # One WARNING record: HA's log page on HAOS keeps WARNING and up, so
    # the step lines survive inside it.
    _LOGGER.warning(
        "%s",
        build_report(
            version=VERSION,
            catalog_file=catalog_file,
            host=host,
            outcome=f"{error_key}: {detail}",
            records=attempt.records,
            scrub=attempt.scrub,
        ),
    )
    return error_key if isinstance(error, CustomYamlError) else "custom_attempt_failed"


# =============================================================================
# Main config flow — 4-step wizard
# =============================================================================


@config_entries.HANDLERS.register(DOMAIN)
class CableModemMonitorConfigFlow(config_entries.ConfigFlow):
    """Handle initial setup flow for Cable Modem Monitor.

    State is carried across steps via instance attributes.  Each step
    narrows the user's selection until validation confirms everything
    works.
    """

    VERSION = 2
    # Must match MINOR_VERSION in the latest minor step (migrations/v2_3_probe_rediscovery.py)
    MINOR_VERSION = 3

    def __init__(self) -> None:
        """Initialize config flow state."""
        self._summaries: list[ModemSummary] = []
        self._selected_manufacturer: str = _ALL_MANUFACTURERS
        self._selected_summary: ModemSummary | None = None
        self._variants: list[VariantInfo] = []
        # Auth labels for the variant picker, translated when variants load.
        self._auth_labels: dict[str, str] = dict(AUTH_STRATEGY_LABELS)
        self._selected_variant: str | None = None
        # Human label of the selected variant, shown on the connection form
        # so the user can see which variant they are configuring (#176).
        self._selected_variant_label: str = ""
        # Whether the selected variant's restart action needs per-action
        # credentials despite top-level auth "none". Resolved off the event
        # loop at variant selection (reads modem.yaml); read by
        # _build_connection_schema, which must not do I/O.
        self._restart_needs_credentials: bool = False
        # Directory of the selected variant — may differ from summary.path
        # when a sibling transport directory was chosen in Step 2.
        self._selected_modem_dir: Path | None = None
        # Carried from connection step for retry on error
        self._connection_input: dict[str, Any] | None = None
        # Auto-detect state (CONFIG_FLOW_SPEC § Auto-detect). Reset by
        # _leave_detection when the user falls back to manual selection.
        self._detect_attempted: bool = False
        self._detect_plan: DetectionPlan | None = None
        # How the user reached Step 1b/2 from detection, for DetectionChosen.
        self._detect_filtered: bool = False
        # Step 1b lists only these models.
        self._restrict_models: list[ModemSummary] | None = None
        # Address that answered, per matched model; Step 3 host default.
        self._model_hosts: dict[Path, str] = {}
        self._prefill_host: str | None = None
        # Custom config path (CONFIG_FLOW_SPEC § Custom Config Setup): the
        # catalog text the user started from and their current edit.
        self._custom_config: bool = False
        self._custom_base_yaml: str = ""
        self._custom_yaml: str = ""

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> OptionsFlowHandler:
        """Return the options flow handler."""
        return OptionsFlowHandler()

    # -----------------------------------------------------------------
    # Step 0: Choose the setup path
    # -----------------------------------------------------------------

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Open on Step 1a; Step 3's toggle leads to the custom config path."""
        return await self.async_step_manufacturer(user_input)

    # -----------------------------------------------------------------
    # Step 1a: Select manufacturer
    # -----------------------------------------------------------------

    async def async_step_manufacturer(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Step 1a — Select manufacturer, or Auto-detect."""
        if not self._summaries:
            self._summaries = await load_modem_catalog(self.hass)

        if user_input is not None:
            if user_input["manufacturer"] == _AUTO_DETECT:
                return await self._async_run_detection()
            self._selected_manufacturer = user_input["manufacturer"]
            return await self.async_step_model()

        # Home Assistant translates the sentinels and keeps catalog names as labels.
        options = [selector.SelectOptionDict(value=_ALL_MANUFACTURERS, label=_ALL_MANUFACTURERS)] + [
            selector.SelectOptionDict(value=m, label=m) for m in get_manufacturers(self._summaries)
        ]
        if not self._detect_attempted:
            options.insert(1, selector.SelectOptionDict(value=_AUTO_DETECT, label=_AUTO_DETECT))

        icon_url = await async_brand_icon_url(self.hass)
        return self.async_show_form(
            step_id="manufacturer",
            description_placeholders={"icon": f"![Cable Modem Monitor]({icon_url})\n\n" if icon_url else ""},
            data_schema=vol.Schema(
                {
                    vol.Required("manufacturer"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=options,
                            translation_key="manufacturer",
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            ),
        )

    # -----------------------------------------------------------------
    # Step 1b: Select model + entity prefix
    # -----------------------------------------------------------------

    async def async_step_model(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Step 1b — Select model and entity prefix."""
        if user_input is not None:
            # Find the selected summary by model key. Brand rows in the
            # All view suffix the value with "|{brand}" — strip it; both
            # rows resolve to the same modem.
            model_key = user_input["model"].split("|", 1)[0]
            for s in self._summaries:
                if f"{s.manufacturer}/{s.model}" == model_key:
                    self._selected_summary = s
                    break

            if self._selected_summary is None:
                return self.async_abort(reason="unknown_model")

            if self._detect_filtered:
                self._log_chosen("filtered", self._host_for(self._selected_summary), self._selected_summary)
            return await self._async_continue_with_summary(
                self._selected_summary,
                user_input.get(CONF_ENTITY_PREFIX, EntityPrefix.NONE),
                user_input.get(CONF_CHANNEL_IDENTITY, ChannelIdentity.NUMBER),
            )

        if self._restrict_models:
            # Detection's short list: one row per model in detection's order (named entries
            # first); other brands stay in the label rather than adding rows.
            rows = [(f"{s.manufacturer}/{s.model}", build_model_display_name(s)) for s in self._restrict_models]
        else:
            # Build model dropdown — All lists one row per user-facing name
            bucket = None if self._selected_manufacturer == _ALL_MANUFACTURERS else self._selected_manufacturer
            rows = build_model_options(self._summaries, bucket)
        model_options = [selector.SelectOptionDict(value=value, label=label) for value, label in rows]

        # Show selected manufacturer in the step description.
        # "All" becomes empty so the description reads naturally:
        # "Choose a modem model" instead of "Choose a All modem model."
        if self._selected_manufacturer == _ALL_MANUFACTURERS:
            mfr_display = ""
        else:
            mfr_display = f"{self._selected_manufacturer} "

        return self.async_show_form(
            step_id="model",
            description_placeholders={"manufacturer": mfr_display, "catalog_url": _CATALOG_MODEM_LIST_URL},
            data_schema=vol.Schema(
                {
                    vol.Required("model"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=model_options,
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    **self._prefix_identity_fields(),
                }
            ),
        )

    def _prefix_identity_fields(self) -> dict[Any, Any]:
        """Entity prefix and channel identity fields, shared by Step 1b and the Auto-detect pages."""
        prefix_options = _build_prefix_options(self.hass)
        return {
            vol.Required(CONF_ENTITY_PREFIX, default=prefix_options[0]): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=prefix_options,
                    translation_key=CONF_ENTITY_PREFIX,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_CHANNEL_IDENTITY, default=ChannelIdentity.NUMBER): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[ChannelIdentity.NUMBER, ChannelIdentity.ID],
                    translation_key=CONF_CHANNEL_IDENTITY,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
        }

    async def _async_continue_with_summary(
        self,
        summary: ModemSummary,
        entity_prefix: str,
        channel_identity: str,
    ) -> config_entries.ConfigFlowResult:
        """Resolve variants for a chosen modem and advance to Step 2 or Step 3."""
        self._selected_summary = summary

        # Check for variants — includes sibling transport directories
        self._variants = await load_variant_list(
            self.hass,
            summary.path,
            summary.sibling_dirs or None,
        )
        self._auth_labels = await async_auth_strategy_labels(self.hass)

        # Store entity prefix and channel identity for later; the host
        # default carries the address that answered detection, if any.
        self._connection_input = {
            CONF_ENTITY_PREFIX: entity_prefix,
            CONF_CHANNEL_IDENTITY: channel_identity,
        }
        host = self._host_for(summary)
        if host is not None:
            self._connection_input[CONF_HOST] = host

        if len(self._variants) > 1:
            return await self.async_step_variant()

        # Single variant — skip Step 2
        if self._variants:
            await self._apply_variant(self._variants[0])
        else:
            self._selected_modem_dir = summary.path
        return await self.async_step_connection()

    # -----------------------------------------------------------------
    # Auto-detect (CONFIG_FLOW_SPEC § Auto-detect)
    # -----------------------------------------------------------------

    def _host_for(self, summary: ModemSummary) -> str | None:
        """The address that answered for this modem, else the prefill; None means the catalog default."""
        return self._model_hosts.get(summary.path) or self._prefill_host

    def _log_chosen(self, outcome: str, host: str | None, summary: ModemSummary | None) -> None:
        """Emit DetectionChosen for where the Auto-detect flow ended."""
        selected = f"{summary.manufacturer} {summary.model}" if summary else None
        log_event(_LOGGER, DetectionChosen(outcome=outcome, host=host, selected=selected))

    def _leave_detection(self) -> None:
        """Drop the detection state so manual selection starts from the full catalog."""
        self._detect_filtered = False
        self._restrict_models = None
        self._model_hosts = {}
        self._selected_manufacturer = _ALL_MANUFACTURERS

    async def _async_run_detection(self) -> config_entries.ConfigFlowResult:
        """Sweep the catalog addresses off the event loop and open the page the result calls for."""
        self._detect_attempted = True
        try:
            detections = await self.hass.async_add_executor_job(detect, self._summaries)
        except Exception:
            # Auto-detect is a best attempt: a failed sweep must never block manual setup.
            _LOGGER.warning("Auto-detect failed; continuing with manual selection", exc_info=True)
            self._log_chosen("no_match", None, None)
            return await self.async_step_manufacturer()
        plan = plan_detection(detections)
        self._detect_plan = plan
        self._model_hosts = {}
        for entry in plan.tier_1:
            self._model_hosts.setdefault(entry.summary.path, entry.detection.host)
        self._prefill_host = plan.tier_1[0].detection.host if plan.tier_1 else plan.first_answered

        if plan.route == "confirm":
            return await self.async_step_detect_confirm()
        if plan.route == "pick":
            return await self.async_step_detect_pick()
        if plan.route == "filtered_models":
            self._detect_filtered = True
            self._restrict_models = list({e.summary.path: e.summary for e in plan.tier_1}.values())
            return await self.async_step_model()
        self._log_chosen("no_match", plan.first_answered, None)
        if plan.route == "manufacturers":
            # Something answered and nothing identified it: the ordinary manufacturer step, host carried.
            return await self.async_step_manufacturer()
        return await self.async_step_no_match()

    async def async_step_detect_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Confirm the one modem the reply points at, or ask for the other likely matches."""
        plan = self._detect_plan
        if plan is None or plan.route != "confirm":
            return self.async_abort(reason="missing_input")
        candidate = plan.tier_1[0]
        host = candidate.detection.host

        if user_input is not None:
            choice = user_input["choice"]
            prefix = user_input.get(CONF_ENTITY_PREFIX, EntityPrefix.NONE)
            identity = user_input.get(CONF_CHANNEL_IDENTITY, ChannelIdentity.NUMBER)
            if choice == _CONFIRM_YES:
                self._log_chosen("confirmed", host, candidate.summary)
                return await self._async_continue_with_summary(candidate.summary, prefix, identity)
            if choice == _CONFIRM_OTHERS:
                others = list(
                    {
                        e.summary.path: e
                        for e in [*plan.tier_1, *plan.tier_2]
                        if e.summary.path != candidate.summary.path
                    }.values()
                )
                if others:
                    for entry in others:
                        self._model_hosts.setdefault(entry.summary.path, entry.detection.host)
                    self._detect_filtered = True
                    self._restrict_models = [e.summary for e in others]
                    return await self.async_step_model()
                self._log_chosen("rejected", host, None)
                self._leave_detection()
                self._prefill_host = plan.first_answered
                return await self.async_step_manufacturer()
            # Choose manually: back to the start, host carried.
            self._log_chosen("rejected", host, None)
            self._leave_detection()
            self._prefill_host = plan.first_answered
            return await self.async_step_manufacturer()

        return self.async_show_form(
            step_id="detect_confirm",
            description_placeholders={
                "model": markdown_literal(build_model_display_name(candidate.summary)),
                "host": host,
            },
            data_schema=vol.Schema(
                {
                    vol.Required("choice", default=_CONFIRM_YES): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[_CONFIRM_YES, _CONFIRM_OTHERS, _CONFIRM_MANUAL],
                            translation_key="confirm",
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                    **self._prefix_identity_fields(),
                }
            ),
        )

    def _pick_label(self, candidate: Tier1, *, name_host: bool) -> str:
        """Pick-list row: the model label, plus its address when several addresses matched."""
        label = build_model_display_name(candidate.summary)
        return f"{label} ({candidate.detection.host})" if name_host else label

    async def async_step_detect_pick(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Pick among the 2 to 4 modems the page named."""
        plan = self._detect_plan
        if plan is None or not plan.tier_1:
            return self.async_abort(reason="missing_input")

        if user_input is not None:
            index = int(user_input["model"])
            if not 0 <= index < len(plan.tier_1):
                return self.async_abort(reason="unknown_model")
            candidate = plan.tier_1[index]
            self._log_chosen("picked", candidate.detection.host, candidate.summary)
            # A candidate's own address, not the first one that named any model.
            self._model_hosts[candidate.summary.path] = candidate.detection.host
            return await self._async_continue_with_summary(
                candidate.summary,
                user_input.get(CONF_ENTITY_PREFIX, EntityPrefix.NONE),
                user_input.get(CONF_CHANNEL_IDENTITY, ChannelIdentity.NUMBER),
            )

        name_host = len({c.detection.host for c in plan.tier_1}) > 1
        options = [
            selector.SelectOptionDict(value=str(i), label=self._pick_label(c, name_host=name_host))
            for i, c in enumerate(plan.tier_1)
        ]
        return self.async_show_form(
            step_id="detect_pick",
            data_schema=vol.Schema(
                {
                    vol.Required("model"): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.DROPDOWN)
                    ),
                    **self._prefix_identity_fields(),
                }
            ),
        )

    async def async_step_no_match(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Say the modem was not identified, show what answered, and offer manual selection."""
        plan = self._detect_plan
        if user_input is not None:
            self._leave_detection()
            self._prefill_host = plan.first_answered if plan else None
            return await self.async_step_manufacturer()

        return self.async_show_form(
            step_id="no_match",
            description_placeholders={
                "observed": plan.observed if plan else NO_ANSWER_ROW,
                "catalog_url": _CATALOG_MODEM_LIST_URL,
                "request_url": _MODEM_REQUEST_URL,
            },
            data_schema=vol.Schema({}),
        )

    # -----------------------------------------------------------------
    # Step 2: Select variant (conditional)
    # -----------------------------------------------------------------

    async def async_step_variant(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Step 2 — Select variant (only shown for multi-variant modems)."""
        if user_input is not None:
            selected_v = self._find_variant(user_input["variant"])
            if selected_v is None:
                return self.async_abort(reason="unknown_variant")
            await self._apply_variant(selected_v)
            return await self.async_step_connection()

        return self.async_show_form(
            step_id="variant",
            data_schema=vol.Schema(
                {
                    vol.Required("variant"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=self._variant_options(),
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            ),
        )

    def _variant_key(self, variant: VariantInfo) -> str:
        """Composite dropdown value ``{rel_dir}/{name|__default__}`` — unique across sibling dirs."""
        rel = str(variant.path.parent.relative_to(CATALOG_PATH))
        return f"{rel}/{variant.name or _DEFAULT_VARIANT}"

    def _variant_options(self) -> list[selector.SelectOptionDict]:
        """Picker options with disambiguated labels (hw_version shown only to break ties)."""
        labels = format_variant_labels(self._variants, self._auth_labels)
        return [
            selector.SelectOptionDict(value=self._variant_key(v), label=label)
            for v, label in zip(self._variants, labels, strict=True)
        ]

    def _find_variant(self, key: str) -> VariantInfo | None:
        """Resolve a composite variant key back to its VariantInfo."""
        return next((v for v in self._variants if self._variant_key(v) == key), None)

    def _current_variant(self) -> VariantInfo | None:
        """The VariantInfo currently selected, matched by directory and name."""
        return next(
            (
                v
                for v in self._variants
                if v.path.parent == self._selected_modem_dir and v.name == self._selected_variant
            ),
            None,
        )

    async def _apply_variant(self, variant: VariantInfo) -> None:
        """Record the chosen variant + its disambiguated label, and resolve restart creds off-loop."""
        self._selected_variant = variant.name
        self._selected_modem_dir = variant.path.parent
        labels = format_variant_labels(self._variants, self._auth_labels)
        self._selected_variant_label = next(lbl for v, lbl in zip(self._variants, labels, strict=True) if v is variant)
        await self._resolve_restart_credentials()

    # -----------------------------------------------------------------
    # Step 3: Connection details
    # -----------------------------------------------------------------

    async def async_step_connection(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Step 3 — Enter host and credentials."""
        if user_input is not None:
            # The retry form (after a failed validation) may carry an inline variant
            # switch (#176). Apply it before validating; it is recorded as the
            # selected variant, not stored in the connection input.
            rerender = False
            # What the submitted form showed, before the toggle can change it.
            had_credentials = self._shows_credentials()
            self._custom_config = bool(user_input.pop(_FIELD_EDIT_MODEM_CONFIG, False))
            raw_variant = user_input.pop("variant", None)
            if raw_variant is not None:
                switched = self._find_variant(raw_variant)
                current = self._current_variant()
                if switched is not None and (
                    current is None or self._variant_key(switched) != self._variant_key(current)
                ):
                    before_creds = self._shows_credentials()
                    await self._apply_variant(switched)
                    # If the new variant exposes credential fields the previous
                    # form lacked, re-render so the user can fill them before we
                    # validate. HA forms are static — the field set only updates
                    # on a re-render, not when the dropdown changes.
                    rerender = self._shows_credentials() and not before_creds
            # Merge with entity prefix and channel identity from Step 1b
            if self._connection_input:
                user_input[CONF_ENTITY_PREFIX] = self._connection_input.get(CONF_ENTITY_PREFIX, EntityPrefix.NONE)
                user_input[CONF_CHANNEL_IDENTITY] = self._connection_input.get(
                    CONF_CHANNEL_IDENTITY,
                    ChannelIdentity.NUMBER,
                )
            self._connection_input = user_input
            if rerender:
                return self._show_connection_form(include_variant=True)
            if self._custom_config and not had_credentials:
                # An edited config may change the login strategy (CONFIG_FLOW_SPEC § Custom Config Setup).
                return self._show_connection_form(include_variant=raw_variant is not None)
            if self._custom_config:
                return await self.async_step_custom_config()
            return await self._async_validate()

        return self._show_connection_form()

    def _show_connection_form(
        self,
        *,
        errors: dict[str, str] | None = None,
        include_variant: bool = False,
    ) -> config_entries.ConfigFlowResult:
        """Render the connection form, pre-filling anything already entered (#176)."""
        return self.async_show_form(
            step_id="connection",
            data_schema=self._build_connection_schema(defaults=self._connection_input, include_variant=include_variant),
            errors=errors,
            description_placeholders={"variant": self._selected_variant_label},
        )

    def _shows_credentials(self) -> bool:
        """True if the current variant's connection form shows username/password fields."""
        # A custom config may switch the login strategy, so its path always asks.
        if self._custom_config:
            return True
        return self._get_selected_auth_strategy() != "none" or self._restart_needs_credentials

    def _build_connection_schema(
        self,
        defaults: dict[str, Any] | None = None,
        *,
        include_variant: bool = False,
    ) -> vol.Schema:
        """Build the connection form schema based on auth strategy."""
        summary = self._selected_summary
        d = defaults or {}
        default_host = d.get(CONF_HOST, summary.default_host if summary else "192.168.100.1")

        # Determine auth strategy from selected variant
        auth_strategy = self._get_selected_auth_strategy()

        fields: dict[Any, Any] = {}

        # On the retry form, offer an inline variant switch so the user can
        # correct a wrong pick without restarting (#176). Only when there's a
        # choice to make (more than one variant).
        if include_variant and len(self._variants) > 1:
            current = self._current_variant()
            variant_field = (
                vol.Required("variant", default=self._variant_key(current)) if current else vol.Required("variant")
            )
            fields[variant_field] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=self._variant_options(),
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )

        fields[vol.Required(CONF_HOST, default=default_host)] = str

        if auth_strategy != "none" or self._custom_config:
            fields[vol.Optional(CONF_USERNAME, default=d.get(CONF_USERNAME, ""))] = str
            fields[vol.Optional(CONF_PASSWORD, default=d.get(CONF_PASSWORD, ""))] = str
        elif self._restart_needs_credentials:
            # auth_strategy == "none", but the restart action needs per-action
            # auth — show credentials so the user can enable restart from the
            # HA UI. The flag is resolved off the event loop at variant
            # selection (the modem.yaml read must not block the loop).
            fields[vol.Optional(CONF_USERNAME, default=d.get(CONF_USERNAME, ""))] = str
            fields[vol.Optional(CONF_PASSWORD, default=d.get(CONF_PASSWORD, ""))] = str

        fields[vol.Optional(_FIELD_EDIT_MODEM_CONFIG, default=self._custom_config)] = selector.BooleanSelector()
        return vol.Schema(fields)

    async def _resolve_restart_credentials(self) -> None:
        """Resolve, off the event loop, whether the variant's restart needs per-action auth."""
        try:
            modem_dir = self._get_selected_modem_dir()
        except ValueError:
            self._restart_needs_credentials = False
            return
        self._restart_needs_credentials = await self.hass.async_add_executor_job(
            restart_requires_credentials,
            modem_dir,
            self._selected_variant,
        )

    def _get_selected_modem_dir(self) -> Path:
        """Return the modem directory for the currently selected variant.

        Uses ``_selected_modem_dir`` when set (Step 2 result), which may
        differ from ``summary.path`` when a sibling transport directory was
        chosen. Falls back to ``summary.path`` before Step 2 runs.
        """
        if self._selected_modem_dir is not None:
            return self._selected_modem_dir
        if self._selected_summary is not None:
            return self._selected_summary.path
        raise ValueError("No modem directory selected")

    def _get_selected_auth_strategy(self) -> str:
        """Return the auth strategy for the currently selected variant."""
        if self._selected_modem_dir is not None:
            # Match by both directory and name — needed when multiple
            # sibling directories contribute name=None variants.
            for v in self._variants:
                if v.path.parent == self._selected_modem_dir and v.name == self._selected_variant:
                    return v.auth_strategy
        elif self._selected_variant is not None:
            for v in self._variants:
                if v.name == self._selected_variant:
                    return v.auth_strategy
        elif self._variants:
            # Default variant (first in list)
            return self._variants[0].auth_strategy
        elif self._selected_summary:
            return self._selected_summary.auth_strategy
        return "none"

    # -----------------------------------------------------------------
    # Step 4: Validate (inside the Step 3 submit)
    # -----------------------------------------------------------------

    async def _async_validate(self) -> config_entries.ConfigFlowResult:
        """Step 4 — Validate connectivity, auth, and parsing; create the entry or re-show Step 3."""
        if not self._connection_input or not self._selected_summary:
            return self.async_abort(reason="missing_input")

        # Awaited in-step, never behind a progress step: HA announces a
        # finished progress task once, and the frontend misses it when a
        # refused connection fails first (CONFIG_FLOW_SPEC § Step 4).
        try:
            validation = await validate_connection(
                self.hass,
                host=self._connection_input[CONF_HOST],
                username=self._connection_input.get(CONF_USERNAME, ""),
                password=self._connection_input.get(CONF_PASSWORD, ""),
                modem_dir=self._get_selected_modem_dir(),
                variant=self._selected_variant,
            )
        except Exception as exc:
            # For multi-variant modems the form includes an inline variant
            # switch so the user can correct a wrong pick without restarting
            # (#176). The error banner carries the full, translated reason
            # (strings.json config.error).
            return self._show_connection_form(
                errors={"base": _validation_failure_key(exc)},
                include_variant=True,
            )

        return await self._async_create_validated_entry(self._selected_summary, self._connection_input, validation)

    # -----------------------------------------------------------------
    # Custom config loop (CONFIG_FLOW_SPEC § Custom Config Setup)
    # -----------------------------------------------------------------

    async def async_step_custom_config(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Edit the variant's modem.yaml and test it; the entry is created only when an attempt passes."""
        if not self._connection_input or not self._selected_summary:
            return self.async_abort(reason="missing_input")

        if not self._custom_base_yaml:
            self._custom_base_yaml = await self.hass.async_add_executor_job(
                read_variant_yaml, self._get_selected_modem_dir(), self._selected_variant
            )
            self._custom_yaml = self._custom_base_yaml

        if user_input is None:
            return self._show_custom_config_form()

        self._custom_yaml = user_input[_FIELD_MODEM_CONFIG]
        attempt = await run_custom_attempt(
            self.hass,
            host=self._connection_input[CONF_HOST],
            username=self._connection_input.get(CONF_USERNAME, ""),
            password=self._connection_input.get(CONF_PASSWORD, ""),
            modem_dir=self._get_selected_modem_dir(),
            variant=self._selected_variant,
            modem_yaml_text=self._custom_yaml,
        )
        if attempt.validation is not None:
            # The catalog text unchanged makes an ordinary entry: nothing to keep or retire later.
            custom = (
                None
                if same_config(self._custom_yaml, self._custom_base_yaml)
                else {
                    CONF_CUSTOM_MODEM_YAML: self._custom_yaml,
                    CONF_CUSTOM_BASE_YAML: self._custom_base_yaml,
                    CONF_CUSTOM_BASE_VERSION: VERSION,
                }
            )
            return await self._async_create_validated_entry(
                self._selected_summary, self._connection_input, attempt.validation, custom=custom
            )

        form_key = _log_custom_failure(
            attempt,
            catalog_file=_catalog_file_label(
                str(self._get_selected_modem_dir().relative_to(CATALOG_PATH)), self._selected_variant
            ),
            host=self._connection_input[CONF_HOST],
        )
        return self._show_custom_config_form(errors={"base": form_key})

    def _show_custom_config_form(self, *, errors: dict[str, str] | None = None) -> config_entries.ConfigFlowResult:
        """Render the custom config form with the user's current text."""
        return self.async_show_form(
            step_id="custom_config",
            data_schema=vol.Schema(
                {
                    vol.Required(_FIELD_MODEM_CONFIG, default=self._custom_yaml): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                "guide_url": _CUSTOM_CONFIG_GUIDE_URL,
                "logs_url": _HA_LOGS_PATH,
            },
        )

    async def _async_create_validated_entry(
        self,
        summary: ModemSummary,
        conn: dict[str, Any],
        validation: dict[str, Any],
        *,
        custom: dict[str, str] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Create the config entry from the selections and the validation result."""

        # Two dedup keys (CONFIG_FLOW_SPEC § Config Entry Uniqueness).
        # entity_prefix: it controls every entity_id this integration
        # creates, so two entries with the same prefix collide.
        # host: one modem is one entry. The local dev harness skips the
        # host check so a bench can stack entries on the default IP.
        hostname, _ = parse_host_input(conn[CONF_HOST])
        entity_prefix = conn.get(CONF_ENTITY_PREFIX, EntityPrefix.NONE)
        await self.async_set_unique_id(str(entity_prefix))
        self._abort_if_unique_id_configured()
        if not os.getenv("CMM_LOCAL_DEV"):
            self._async_abort_entries_match({CONF_HOST: hostname})

        display_name = build_model_display_name(summary)
        title = f"{summary.manufacturer} {summary.model} ({hostname})"

        modem_dir = str(self._get_selected_modem_dir().relative_to(CATALOG_PATH))

        entry_data: dict[str, Any] = {
            # User selections (Steps 1-2)
            CONF_MANUFACTURER: summary.manufacturer,
            CONF_MODEL: summary.model,
            CONF_VARIANT: self._selected_variant,
            CONF_USER_SELECTED_MODEM: display_name,
            CONF_ENTITY_PREFIX: conn.get(CONF_ENTITY_PREFIX, EntityPrefix.NONE),
            CONF_CHANNEL_IDENTITY: conn.get(CONF_CHANNEL_IDENTITY, ChannelIdentity.NUMBER),
            CONF_MODEM_DIR: modem_dir,
            # Connection (Step 3)
            CONF_HOST: hostname,
            CONF_USERNAME: conn.get(CONF_USERNAME, ""),
            CONF_PASSWORD: conn.get(CONF_PASSWORD, ""),
            # Derived during validation (Step 4)
            CONF_PROTOCOL: validation["protocol"],
            CONF_LEGACY_SSL: validation.get("legacy_ssl", False),
            CONF_SUPPORTS_ICMP: validation["supports_icmp"],
            CONF_SUPPORTS_HEAD: validation["supports_head"],
            # Auth strategy setup params, each under its own key (opaque here)
            **validation.get("setup_params", {}),
            # Polling defaults — health interval adapts to probe capability
            CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
            CONF_HEALTH_CHECK_INTERVAL: default_health_check_interval(
                validation["supports_icmp"],
                validation["supports_head"],
            ),
            # Marks fresh setups as eligible for the one-time channel-bond
            # onboarding notification. Never mutated after create so it
            # doesn't trip the update listener. Upgraded entries lack the
            # key entirely and skip onboarding (silent init instead).
            CONF_CHANNEL_ONBOARDING_ELIGIBLE: True,
            # Custom config path only: the user's modem.yaml and its base.
            **(custom or {}),
        }

        return self.async_create_entry(title=title, data=entry_data)

    # -----------------------------------------------------------------
    # Reauth flow
    # -----------------------------------------------------------------

    async def async_step_reauth(
        self,
        entry_data: dict[str, Any],
    ) -> config_entries.ConfigFlowResult:
        """Handle reauth triggered by circuit breaker."""
        # Store the entry data so reauth_confirm can access it
        self._connection_input = dict(entry_data)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Show connection form for reauthentication."""
        entry_id = self.context.get("entry_id")
        if entry_id is None:
            return self.async_abort(reason="reauth_failed")
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            return self.async_abort(reason="reauth_failed")

        if user_input is not None:
            # Load summary to get modem_dir
            summaries = await load_modem_catalog(self.hass)
            mfr = entry.data[CONF_MANUFACTURER]
            model = entry.data[CONF_MODEL]
            summary = next(
                (s for s in summaries if s.manufacturer == mfr and s.model == model),
                None,
            )
            if summary is None:
                return self.async_abort(reason="reauth_failed")

            modem_dir = CATALOG_PATH / entry.data[CONF_MODEM_DIR] if CONF_MODEM_DIR in entry.data else summary.path
            try:
                result = await validate_connection(
                    self.hass,
                    host=user_input[CONF_HOST],
                    username=user_input.get(CONF_USERNAME, ""),
                    password=user_input.get(CONF_PASSWORD, ""),
                    modem_dir=modem_dir,
                    variant=entry.data.get(CONF_VARIANT),
                    modem_yaml_text=entry.data.get(CONF_CUSTOM_MODEM_YAML),
                )
            except (ConnectionError, PermissionError, RuntimeError) as exc:
                _LOGGER.error("Reauth validation failed: %s", exc)
                # Reauth is where a session-rejection lands for an already
                # configured modem, so it must show the classified key —
                # "check your password" is wrong when login succeeded (#120).
                return self.async_show_form(
                    step_id="reauth_confirm",
                    data_schema=_build_reauth_schema(entry.data),
                    errors={"base": _validation_error_key(exc)},
                )

            # Update entry with new credentials + validation results
            hostname, _ = parse_host_input(user_input[CONF_HOST])
            updated = {
                **entry.data,
                CONF_HOST: hostname,
                CONF_USERNAME: user_input.get(CONF_USERNAME, ""),
                CONF_PASSWORD: user_input.get(CONF_PASSWORD, ""),
                CONF_PROTOCOL: result["protocol"],
                CONF_LEGACY_SSL: result.get("legacy_ssl", False),
                CONF_SUPPORTS_ICMP: result["supports_icmp"],
                CONF_SUPPORTS_HEAD: result["supports_head"],
                # Auth strategy setup params, each under its own key (opaque here)
                **result.get("setup_params", {}),
            }
            self.hass.config_entries.async_update_entry(entry, data=updated)
            await self.hass.config_entries.async_reload(entry.entry_id)
            return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_build_reauth_schema(entry.data),
        )


# =============================================================================
# Duration helpers
# =============================================================================


def _seconds_to_duration(seconds: int) -> dict[str, int]:
    """Convert seconds to a duration dict for DurationSelector."""
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    return {"hours": hours, "minutes": minutes, "seconds": secs}


# Each interval is 0 (off) or inside its range; checked before the
# connection test, on the field itself.
_INTERVAL_BOUNDS = (
    (CONF_SCAN_INTERVAL, MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL),
    (CONF_HEALTH_CHECK_INTERVAL, MIN_HEALTH_CHECK_INTERVAL, MAX_HEALTH_CHECK_INTERVAL),
)


def _interval_errors(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Field errors for intervals that are neither 0 (off) nor inside their range."""
    errors: dict[str, str] = {}
    for field, low, high in _INTERVAL_BOUNDS:
        seconds = _duration_to_seconds(user_input[field])
        if seconds and not low <= seconds <= high:
            errors[field] = f"{field}_out_of_range"
    return errors


def _duration_to_seconds(duration: dict[str, int] | int) -> int:
    """Convert a DurationSelector dict to seconds.

    Accepts raw int for backward compatibility with existing entries.
    """
    if isinstance(duration, int):
        return duration
    return duration.get("hours", 0) * 3600 + duration.get("minutes", 0) * 60 + duration.get("seconds", 0)


# =============================================================================
# Options flow
# =============================================================================


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Handle reconfiguration of connection params and intervals."""

    def __init__(self) -> None:
        """Start with no switch to a custom config in progress."""
        super().__init__()
        # Set when the Edit modem config toggle opens the editor on an ordinary entry.
        self._switch_base_yaml: str | None = None
        # The first form's fields, which the switch's YAML-only editor reuses.
        self._switch_input: dict[str, Any] | None = None

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Show the options form; a custom config entry gets the custom_config step."""
        if CONF_CUSTOM_MODEM_YAML in self.config_entry.data:
            return await self.async_step_custom_config(user_input)
        if user_input is None:
            return self._show_options_form("init", self._current_values())
        self._keep_blank_password(user_input)
        if errors := _interval_errors(user_input):
            return self._show_options_form("init", user_input, errors=errors)
        if user_input.pop(_FIELD_EDIT_MODEM_CONFIG, False):
            return await self._async_start_switch(user_input)
        return await self._async_validate(user_input)

    async def _async_start_switch(self, user_input: dict[str, Any]) -> config_entries.ConfigFlowResult:
        """Open the custom_config step on an ordinary entry, filled with its catalog file's text."""
        entry = self.config_entry
        try:
            base = await self.hass.async_add_executor_job(
                read_variant_yaml, CATALOG_PATH / entry.data[CONF_MODEM_DIR], entry.data.get(CONF_VARIANT)
            )
        except FileNotFoundError:
            # As Configure's own validation does when the catalog no longer has the modem.
            return self.async_abort(reason="unknown_model")
        self._switch_base_yaml = base
        self._switch_input = user_input
        return self._show_switch_form(base)

    async def async_step_custom_config(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Edit a custom config entry's settings and modem config, or switch an ordinary entry; save only on a pass."""
        if user_input is None:
            return self._show_options_form("custom_config", self._current_values())
        if self._switch_input is not None:
            # The switch's editor holds the modem config alone; the rest came from the first form.
            user_input = {**self._switch_input, **user_input}
        else:
            self._keep_blank_password(user_input)
            if errors := _interval_errors(user_input):
                return self._show_options_form("custom_config", user_input, errors=errors)

        entry = self.config_entry
        await self._wait_for_quiet_modem(entry)
        attempt = await run_custom_attempt(
            self.hass,
            host=user_input[CONF_HOST],
            username=user_input.get(CONF_USERNAME, ""),
            password=user_input.get(CONF_PASSWORD, ""),
            modem_dir=CATALOG_PATH / entry.data[CONF_MODEM_DIR],
            variant=entry.data.get(CONF_VARIANT),
            modem_yaml_text=user_input[_FIELD_MODEM_CONFIG],
        )
        if attempt.validation is None:
            form_key = _log_custom_failure(
                attempt,
                catalog_file=_catalog_file_label(entry.data[CONF_MODEM_DIR], entry.data.get(CONF_VARIANT)),
                host=user_input[CONF_HOST],
            )
            if self._switch_input is not None:
                return self._show_switch_form(user_input[_FIELD_MODEM_CONFIG], errors={"base": form_key})
            return self._show_options_form("custom_config", user_input, errors={"base": form_key})
        text = user_input[_FIELD_MODEM_CONFIG]
        extra: dict[str, Any] | None
        if self._switch_base_yaml is None:
            # The base text and version stay: they record where the config started.
            extra = {CONF_CUSTOM_MODEM_YAML: text}
        elif same_config(text, self._switch_base_yaml):
            # The catalog text unchanged keeps an ordinary entry, as setup does.
            extra = None
        else:
            extra = {
                CONF_CUSTOM_MODEM_YAML: text,
                CONF_CUSTOM_BASE_YAML: self._switch_base_yaml,
                CONF_CUSTOM_BASE_VERSION: VERSION,
            }
        return self._apply_validated_options(user_input, attempt.validation, extra=extra)

    def _keep_blank_password(self, user_input: dict[str, Any]) -> None:
        """A blank password field keeps the stored password."""
        if not user_input.get(CONF_PASSWORD):
            user_input[CONF_PASSWORD] = self.config_entry.data.get(CONF_PASSWORD, "")

    def _current_values(self) -> dict[str, Any]:
        """The entry's current settings, as the options form fields."""
        data = self.config_entry.data
        options = self.config_entry.options
        return {
            CONF_HOST: data.get(CONF_HOST, "192.168.100.1"),
            CONF_USERNAME: data.get(CONF_USERNAME, ""),
            CONF_SCAN_INTERVAL: options.get(CONF_SCAN_INTERVAL, data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
            CONF_HEALTH_CHECK_INTERVAL: options.get(
                CONF_HEALTH_CHECK_INTERVAL,
                data.get(CONF_HEALTH_CHECK_INTERVAL, DEFAULT_HEALTH_CHECK_INTERVAL),
            ),
            _FIELD_MODEM_CONFIG: data.get(CONF_CUSTOM_MODEM_YAML, ""),
        }

    def _show_options_form(
        self,
        step_id: str,
        values: Mapping[str, Any],
        *,
        errors: dict[str, str] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Render the options form filled from ``values``; the custom_config step adds the modem config."""
        fields: dict[Any, Any] = {
            vol.Required(CONF_HOST, default=values.get(CONF_HOST, "")): str,
            vol.Optional(CONF_USERNAME, default=values.get(CONF_USERNAME, "")): str,
            vol.Optional(CONF_PASSWORD, default=""): str,
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=_seconds_to_duration(
                    _duration_to_seconds(values.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
                ),
            ): selector.DurationSelector(selector.DurationSelectorConfig(enable_day=False)),
            vol.Required(
                CONF_HEALTH_CHECK_INTERVAL,
                default=_seconds_to_duration(
                    _duration_to_seconds(values.get(CONF_HEALTH_CHECK_INTERVAL, DEFAULT_HEALTH_CHECK_INTERVAL))
                ),
            ): selector.DurationSelector(selector.DurationSelectorConfig(enable_day=False)),
        }
        placeholders = None
        if step_id == "init":
            fields[
                vol.Optional(_FIELD_EDIT_MODEM_CONFIG, default=bool(values.get(_FIELD_EDIT_MODEM_CONFIG, False)))
            ] = selector.BooleanSelector()
        if step_id == "custom_config":
            fields[vol.Required(_FIELD_MODEM_CONFIG, default=values.get(_FIELD_MODEM_CONFIG, ""))] = (
                selector.TextSelector(selector.TextSelectorConfig(multiline=True))
            )
            placeholders = {"guide_url": _CUSTOM_CONFIG_GUIDE_URL, "logs_url": _HA_LOGS_PATH}
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders=placeholders,
        )

    def _show_switch_form(self, text: str, *, errors: dict[str, str] | None = None) -> config_entries.ConfigFlowResult:
        """Render the switch's custom_config step: the modem config field alone."""
        return self.async_show_form(
            step_id="custom_config",
            data_schema=vol.Schema(
                {
                    vol.Required(_FIELD_MODEM_CONFIG, default=text): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    )
                }
            ),
            errors=errors,
            description_placeholders={"guide_url": _CUSTOM_CONFIG_GUIDE_URL, "logs_url": _HA_LOGS_PATH},
        )

    async def _async_validate(self, user_input: dict[str, Any]) -> config_entries.ConfigFlowResult:
        """Validate the submitted options in-step; apply them or re-show the form with the error."""
        entry = self.config_entry
        summaries = await load_modem_catalog(self.hass)
        mfr = entry.data[CONF_MANUFACTURER]
        model = entry.data[CONF_MODEL]
        summary = next(
            (s for s in summaries if s.manufacturer == mfr and s.model == model),
            None,
        )
        if summary is None:
            return self.async_abort(reason="unknown_model")

        # Awaited in-step like the config flow (CONFIG_FLOW_SPEC § Step 4).
        try:
            validation = await self._validate_with_cooloff(
                entry,
                host=user_input[CONF_HOST],
                username=user_input.get(CONF_USERNAME, ""),
                password=user_input.get(CONF_PASSWORD, ""),
                modem_dir=CATALOG_PATH / entry.data[CONF_MODEM_DIR],
                variant=entry.data.get(CONF_VARIANT),
            )
        except Exception as exc:
            return self._show_options_form("init", user_input, errors={"base": _validation_failure_key(exc)})

        return self._apply_validated_options(user_input, validation)

    async def _validate_with_cooloff(
        self,
        entry: config_entries.ConfigEntry,
        *,
        host: str,
        username: str,
        password: str,
        modem_dir: Any,
        variant: str | None,
    ) -> dict[str, Any]:
        """Wait for the modem to be quiet, then run validation.

        Some modems (e.g. Motorola MB7621) only allow one logged-in
        session at a time. Overlapping auth attempts — e.g. options-
        flow validation racing with a regular poll or a recent manual
        refresh — cause the modem to silently invalidate one session
        and serve subsequent requests as the login page, surfacing
        as a spurious "auth failed" error to the user.

        Read collection state from the HealthMonitor (notified by the
        orchestrator) and wait until no collection is active and at
        least ``_COOLOFF_QUIET_SECONDS`` has elapsed since the last
        successful collection.
        """
        await self._wait_for_quiet_modem(entry)
        return await validate_connection(
            self.hass,
            host=host,
            username=username,
            password=password,
            modem_dir=modem_dir,
            variant=variant,
        )

    async def _wait_for_quiet_modem(
        self,
        entry: config_entries.ConfigEntry,
    ) -> None:
        """Block until the modem is quiet enough for a fresh auth."""
        runtime = getattr(entry, "runtime_data", None)
        health = getattr(runtime, "health_monitor", None) if runtime else None
        if health is None:
            return

        deadline = time.monotonic() + _COOLOFF_TIMEOUT_SECONDS
        waited = False
        while time.monotonic() < deadline:
            if health.collection_active:
                await asyncio.sleep(_COOLOFF_POLL_SECONDS)
                waited = True
                continue

            last_success = health.last_collection_success_at
            if last_success is None:
                break

            elapsed = time.monotonic() - last_success
            if elapsed >= _COOLOFF_QUIET_SECONDS:
                break

            await asyncio.sleep(_COOLOFF_QUIET_SECONDS - elapsed)
            waited = True

        if waited:
            _LOGGER.debug("Options-flow validation: waited for modem to settle")

    def _apply_validated_options(
        self,
        inp: dict[str, Any],
        validation: dict[str, Any],
        *,
        extra: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Apply validated options changes; ``extra`` adds entry data fields."""
        hostname, _ = parse_host_input(inp[CONF_HOST])
        entry = self.config_entry

        # Update entry.data with new connection info
        updated_data = {
            **entry.data,
            CONF_HOST: hostname,
            CONF_USERNAME: inp.get(CONF_USERNAME, ""),
            CONF_PASSWORD: inp.get(CONF_PASSWORD, ""),
            CONF_PROTOCOL: validation["protocol"],
            CONF_LEGACY_SSL: validation.get("legacy_ssl", False),
            CONF_SUPPORTS_ICMP: validation["supports_icmp"],
            CONF_SUPPORTS_HEAD: validation["supports_head"],
            # Auth strategy setup params, each under its own key (opaque here)
            **validation.get("setup_params", {}),
            **(extra or {}),
        }

        mfr = entry.data[CONF_MANUFACTURER]
        model = entry.data[CONF_MODEL]
        title = f"{mfr} {model} ({hostname})"

        self.hass.config_entries.async_update_entry(entry, title=title, data=updated_data)

        # Store intervals in options as int seconds (triggers reload via update listener)
        scan = _duration_to_seconds(inp.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        health = _duration_to_seconds(inp.get(CONF_HEALTH_CHECK_INTERVAL, DEFAULT_HEALTH_CHECK_INTERVAL))
        return self.async_create_entry(
            title="",
            data={
                CONF_SCAN_INTERVAL: scan,
                CONF_HEALTH_CHECK_INTERVAL: health,
            },
        )


# =============================================================================
# Shared helpers
# =============================================================================


def _build_prefix_options(hass: HomeAssistant) -> list[EntityPrefix]:
    """Build entity prefix dropdown based on existing entries.

    ``none`` (Default) is only available when no other entry already uses it.
    """
    existing = hass.config_entries.async_entries(DOMAIN)
    none_in_use = any(e.data.get(CONF_ENTITY_PREFIX) == EntityPrefix.NONE for e in existing)

    if none_in_use or existing:
        return [EntityPrefix.MODEL, EntityPrefix.IP]

    return [EntityPrefix.NONE, EntityPrefix.MODEL, EntityPrefix.IP]


def _build_reauth_schema(
    data: dict[str, Any] | Mapping[str, Any],
) -> vol.Schema:
    """Build the reauth form schema (host + credentials)."""
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=data.get(CONF_HOST, "")): str,
            vol.Optional(CONF_USERNAME, default=data.get(CONF_USERNAME, "")): str,
            vol.Optional(CONF_PASSWORD, default=""): str,
        }
    )
