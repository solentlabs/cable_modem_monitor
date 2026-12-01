"""The placeholders code passes match the ones its English strings use.

A string's ``{placeholder}`` is filled from the dict the code passes with
it: ``description_placeholders`` on a shown step, ``translation_placeholders``
on a raised exception or a repair issue. When the two disagree the user sees
a raw ``{name}`` or loses the value; 7407d11f fixed one such rename. The
check reads the source, so it covers every call whose step, key and dict are
literals; the one form that picks its step at runtime is in ``_RUNTIME``,
and tests/components/test_custom_config.py renders it.
"""

# cspell:ignore orelse

from __future__ import annotations

import ast
import json
import string
from pathlib import Path
from typing import Any

import pytest

from custom_components.cable_modem_monitor import config_flow

_COMPONENT_DIR = Path(__file__).resolve().parents[2] / "custom_components" / "cable_modem_monitor"
_STRINGS = json.loads((_COMPONENT_DIR / "strings.json").read_text(encoding="utf-8"))
_SOURCES = sorted(_COMPONENT_DIR.rglob("*.py"))

# Functions that choose a form's step and placeholders at runtime, with the steps they show.
_RUNTIME = {"_show_options_form": ("options", ("init", "custom_config"))}

# dev_tools.py fills the card's common.card_* strings with str.format: a
# legend label with its channel, a channel graph title with its channel
# type. Any other card string takes none. test_services.py renders both.
_CARD_LABEL_FILLS = {"card_channel": {"channel"}}
_CARD_CHANNEL_TITLES = ("card_title_ds_", "card_title_us_")


def _placeholders(text: str) -> set[str]:
    """Placeholder names as Home Assistant parses them."""
    return {field for _, field, _, _ in string.Formatter().parse(text) if field is not None}


def _leaves(node: Any) -> list[str]:
    """Every string under a strings.json node."""
    if isinstance(node, str):
        return [node]
    return [text for child in node.values() for text in _leaves(child)] if isinstance(node, dict) else []


def _owners(tree: ast.AST) -> tuple[dict[ast.AST, str], dict[ast.AST, str]]:
    """Map every node to its enclosing class and function names."""
    classes: dict[ast.AST, str] = {}
    functions: dict[ast.AST, str] = {}
    for scope in ast.walk(tree):
        if isinstance(scope, ast.ClassDef):
            classes.update(dict.fromkeys(ast.walk(scope), scope.name))
        elif isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.update(dict.fromkeys(ast.walk(scope), scope.name))
    return classes, functions


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and isinstance(getattr(config_flow, node.id, None), str):
        return getattr(config_flow, node.id)
    return None


def _arms(node: ast.expr | None) -> list[str] | None:
    """A key's possible values: one literal, or both literal arms of a conditional."""
    if isinstance(node, ast.IfExp):
        body, orelse = _arms(node.body), _arms(node.orelse)
        return body + orelse if body is not None and orelse is not None else None
    value = _literal(node)
    return None if value is None else [value]


def _targets(file: str, cls: str, call: ast.Call, keywords: dict[str, ast.expr], strings: dict[str, Any]) -> list[str]:
    """The strings.json paths whose strings this call's placeholders fill; empty if not a translated call."""
    name = getattr(call.func, "attr", None) or getattr(call.func, "id", None) or ""
    if name in ("async_show_form", "async_show_menu"):
        step = _literal(keywords.get("step_id"))
        if step is None:
            return []
        if file == "repairs.py":
            issues = [
                key for key, issue in strings["issues"].items() if step in issue.get("fix_flow", {}).get("step", {})
            ]
            return [f"issues.{issues[0]}.fix_flow.step.{step}" if len(issues) == 1 else f"<ambiguous step {step}>"]
        return [f"{'options' if 'Options' in cls else 'config'}.step.{step}"]
    keys = _arms(keywords.get("translation_key")) or []
    if name == "async_create_issue":
        return [f"issues.{key}" for key in keys]
    # Every Home Assistant exception that renders a translation takes translation_domain.
    return [f"exceptions.{key}" for key in keys] if "translation_domain" in keywords else []


def _resolve(path: str, strings: dict[str, Any]) -> Any:
    node: Any = strings
    for part in path.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node


def _problems(sources: dict[str, str], strings: dict[str, Any], runtime: dict[str, Any]) -> list[str]:
    """Every call whose passed placeholders differ from its strings', and every string nothing fills."""
    problems: list[str] = []
    filled: set[str] = {f"{section}.step.{step}" for section, steps in runtime.values() for step in steps}
    for file, source in sources.items():
        tree = ast.parse(source)
        classes, functions = _owners(tree)
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
            keywords = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            passed = keywords.get("description_placeholders", keywords.get("translation_placeholders"))
            where = f"{file}:{call.lineno}"
            if functions.get(call) in runtime:
                continue
            name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
            if name in _NOTIFY_CALLS and file != "notifications.py":
                problems.extend(_check_common(where, name, call, keywords, strings, filled))
                continue
            paths = _targets(file, classes.get(call, ""), call, keywords, strings)
            if not paths and passed is not None:
                problems.append(f"{where}: passes placeholders for a step or key the test cannot resolve")
            for path in paths:
                problems.extend(_check_call(where, path, passed, strings, filled))
    problems.extend(_check_card_text(strings, filled))
    for path in _placeholder_strings(strings):
        if not any(path == f or path.startswith(f + ".") for f in filled):
            problems.append(f"{path}: has placeholders but no call fills them")
    return problems


# The notification helpers and the common keys each call fills; notifications.py implements them.
_NOTIFY_CALLS = {"async_notify": ("_title", "_message"), "async_common_text": ("",)}


def _check_common(
    where: str, name: str, call: ast.Call, keywords: dict[str, ast.expr], strings: dict[str, Any], filled: set[str]
) -> list[str]:
    """Compare a notification call's placeholders with those of the common strings it renders."""
    key = _literal(call.args[1]) if len(call.args) > 1 else None
    if key is None:
        return [f"{where}: a notification key the test cannot resolve"]
    keys = [key + suffix for suffix in _NOTIFY_CALLS[name]]
    common = strings.get("common", {})
    if missing := [k for k in keys if k not in common]:
        return [f"{where}: common.{missing[0]} is not in strings.json"]
    filled.update(f"common.{k}" for k in keys)
    used: set[str] = set().union(*(_placeholders(common[k]) for k in keys))
    passed = keywords.get("placeholders", call.args[2] if len(call.args) > 2 else None)
    if passed is not None and not (isinstance(passed, ast.Dict) and all(_literal(k) for k in passed.keys)):
        return [f"{where}: placeholders built at runtime; pass a literal dict"]
    given = {k for k in (_literal(k) for k in passed.keys) if k} if isinstance(passed, ast.Dict) else set()
    if given != used:
        return [f"{where}: common.{key} uses {sorted(used)}, code passes {sorted(given)}"]
    return []


def _check_card_text(strings: dict[str, Any], filled: set[str]) -> list[str]:
    """Compare each card string's placeholders with the ones dev_tools.py fills it with."""
    problems: list[str] = []
    for key, text in strings.get("common", {}).items():
        if not key.startswith("card_"):
            continue
        allowed = _CARD_LABEL_FILLS.get(key, {"type"} if key.startswith(_CARD_CHANNEL_TITLES) else set())
        if used := _placeholders(text) - allowed:
            problems.append(f"common.{key}: uses {sorted(used)}, the card fills only {sorted(allowed)}")
        filled.add(f"common.{key}")
    return problems


def _check_call(where: str, path: str, passed: ast.expr | None, strings: dict[str, Any], filled: set[str]) -> list[str]:
    """Compare one call's passed placeholders with those its strings use."""
    node = _resolve(path, strings)
    if node is None:
        return [f"{where}: {path} is not in strings.json"]
    if path.startswith("issues.") and ".fix_flow." not in path and isinstance(node, dict):
        # An issue fills its own strings; the repairs flow fills its fix-flow steps.
        filled.update(f"{path}.{key}" for key in node if key != "fix_flow")
    else:
        filled.add(path)
    # An issue's fix-flow steps take their placeholders from the repairs flow, not the issue.
    texts = _leaves({k: v for k, v in node.items() if k != "fix_flow"} if isinstance(node, dict) else node)
    used: set[str] = set().union(*(_placeholders(text) for text in texts))
    if passed is not None and not (isinstance(passed, ast.Dict) and all(_literal(k) for k in passed.keys)):
        return [f"{where}: placeholders built at runtime; list the function in _RUNTIME"]
    given = {key for key in (_literal(k) for k in passed.keys) if key} if isinstance(passed, ast.Dict) else set()
    if given != used:
        return [f"{where}: {path} uses {sorted(used)}, code passes {sorted(given)}"]
    return []


def _placeholder_strings(strings: dict[str, Any], prefix: str = "") -> list[str]:
    """Paths of translated strings that contain a placeholder (services excluded: they are not rendered with any)."""
    found: list[str] = []
    for key, value in strings.items():
        path = f"{prefix}.{key}" if prefix else key
        if path == "services":
            continue
        if isinstance(value, dict):
            found.extend(_placeholder_strings(value, path))
        elif isinstance(value, str) and _placeholders(value):
            found.append(path)
    return found


def test_code_passes_the_placeholders_its_strings_use() -> None:
    """Every literal call and every placeholder string, across the integration."""
    sources = {path.relative_to(_COMPONENT_DIR).as_posix(): path.read_text(encoding="utf-8") for path in _SOURCES}
    assert _problems(sources, _STRINGS, _RUNTIME) == []


_STRINGS_FIXTURE = {
    "config": {"step": {"model": {"description": "Pick a {manufacturer} model"}}},
    "common": {"done_title": "Done [{model}]", "done_message": "{model} finished."},
    "exceptions": {"failed": {"message": "Failed: {error}"}},
    "issues": {},
}
_FLOW = "class CableModemMonitorConfigFlow:\n    def async_step_model(self):\n        {call}\n"

# fmt: off
VIOLATIONS = [
    pytest.param('self.async_show_form(step_id="model", description_placeholders={"maker": m})',
                 "code passes ['maker']", id="renamed"),
    pytest.param('self.async_show_form(step_id="model")', "code passes []", id="not-passed"),
    pytest.param('raise HomeAssistantError(translation_domain=D, translation_key="failed", '
                 'translation_placeholders={})', "uses ['error']", id="exception-missing"),
    pytest.param('self.async_show_form(step_id="model", description_placeholders=values)',
                 "built at runtime", id="dynamic-dict"),
    pytest.param('raise HomeAssistantError(translation_domain=D, translation_key="missing")',
                 "not in strings.json", id="unknown-key"),
    pytest.param('raise HomeAssistantError(translation_domain=D, translation_key="failed" if a else "missing", '
                 'translation_placeholders={"error": e})', "not in strings.json", id="conditional-key-arm"),
]
# fmt: on


VIOLATIONS += [
    pytest.param(
        'await async_notify(h, "done", notification_id=n, placeholders={"name": m})',
        "common.done uses ['model']",
        id="notification-renamed",
    ),
    pytest.param(
        'await async_notify(h, "gone", notification_id=n)', "common.gone_title is not in", id="notification-unknown"
    ),
    pytest.param(
        'raise ConfigEntryNotReady(translation_domain=D, translation_key="missing")',
        "not in strings.json",
        id="non-error-exception-class",
    ),
]


@pytest.mark.parametrize(("call", "expected"), VIOLATIONS)
def test_each_mismatch_is_reported(call: str, expected: str) -> None:
    """Live counterparts: each rule fires on a mismatch."""
    problems = _problems({"config_flow.py": _FLOW.format(call=call)}, _STRINGS_FIXTURE, {})
    assert any(expected in p for p in problems), problems


def test_unfilled_placeholder_string_is_reported() -> None:
    """A string whose placeholders no call supplies would render raw."""
    problems = _problems({"config_flow.py": _FLOW.format(call="pass")}, _STRINGS_FIXTURE, {})
    assert any("config.step.model.description: has placeholders but no call fills them" in p for p in problems)


def test_unfilled_fix_flow_step_is_reported() -> None:
    """Creating an issue does not fill its fix-flow steps; only the repairs flow does."""
    strings = {
        **_STRINGS_FIXTURE,
        "issues": {"stale": {"title": "Stale", "fix_flow": {"step": {"confirm": {"description": "Fix {title}"}}}}},
    }
    call = 'ir.async_create_issue(h, D, "i", translation_key="stale")'
    problems = _problems({"config_flow.py": _FLOW.format(call=call)}, strings, {})
    assert any("issues.stale.fix_flow.step.confirm.description: has placeholders" in p for p in problems), problems


# ┌──────────────────────┬────────────────────────┬───────────────────────────────┐
# │ card string          │ text                   │ description                   │
# ├──────────────────────┼────────────────────────┼───────────────────────────────┤
# │ card_row_status      │ "Status {model}"       │ a row takes no placeholder    │
# │ card_channel         │ "Ch {number}"          │ the label is filled by channel│
# │ card_title_ds_power  │ "DS {kind} Power"      │ a title is filled by type     │
# │ card_title_latency   │ "Latency {type}"       │ only channel titles take type │
# └──────────────────────┴────────────────────────┴───────────────────────────────┘
# fmt: off
CARD_VIOLATIONS = [
    pytest.param("card_row_status",     "Status {model}",  "card_row_status: uses ['model']",     id="row"),
    pytest.param("card_channel",        "Ch {number}",     "card_channel: uses ['number']",       id="label"),
    pytest.param("card_title_ds_power", "DS {kind} Power", "card_title_ds_power: uses ['kind']",  id="title"),
    pytest.param("card_title_latency",  "Latency {type}",  "card_title_latency: uses ['type']",   id="other_title"),
]
# fmt: on


@pytest.mark.parametrize(("key", "text", "expected"), CARD_VIOLATIONS)
def test_card_string_with_a_placeholder_the_card_does_not_fill_is_reported(key: str, text: str, expected: str) -> None:
    """A card string may use only the placeholder dev_tools.py fills it with."""
    strings = {**_STRINGS_FIXTURE, "common": {**_STRINGS_FIXTURE["common"], key: text}}
    problems = _problems({"config_flow.py": _FLOW.format(call="pass")}, strings, {})
    assert any(expected in p for p in problems), problems


def test_matching_calls_pass() -> None:
    """Guard case: matching dicts, in any order, report nothing."""
    calls = (
        'self.async_show_form(step_id="model", description_placeholders={"manufacturer": m})\n        '
        'await async_notify(h, "done", notification_id=n, placeholders={"model": m})\n        '
        'raise HomeAssistantError(translation_domain=D, translation_key="failed", '
        'translation_placeholders={"error": e})'
    )
    assert _problems({"config_flow.py": _FLOW.format(call=calls)}, _STRINGS_FIXTURE, {}) == []
