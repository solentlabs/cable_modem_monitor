"""Setup dropdowns take their labels from translations, not English in code.

#239 found fixed dropdown choices with English labels typed into
config_flow.py, where no translation file and no check could reach them.
A fixed-choice selector needs a ``translation_key`` with a matching
``selector`` section in strings.json. Only dropdowns filled from catalog
data are exempt, each named in ``_DATA_DRIVEN`` with its reason
(docs/TRANSLATION_GUIDE.md § Translating Selector Options).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from custom_components.cable_modem_monitor import config_flow

_COMPONENT_DIR = Path(__file__).resolve().parents[2] / "custom_components" / "cable_modem_monitor"
_SOURCE = _COMPONENT_DIR / "config_flow.py"
_SELECTORS = json.loads((_COMPONENT_DIR / "strings.json").read_text(encoding="utf-8"))["selector"]

# Dropdowns whose choices come from catalog data, by the function that builds them.
_DATA_DRIVEN = {
    "async_step_model": "modem models from the catalog",
    "async_step_detect_pick": "modems that detection found on the network",
    "async_step_variant": "catalog variant labels",
    "_build_connection_schema": "catalog variant labels",
}


def _enclosing_functions(tree: ast.AST) -> dict[ast.AST, str]:
    """Map every node to the name of the nearest function that contains it."""
    owner: dict[ast.AST, str] = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(fn):
                owner[node] = fn.name  # inner functions are walked later and overwrite
    return owner


def _calls(tree: ast.AST, name: str) -> list[ast.Call]:
    """Every call to ``<anything>.name(...)`` or ``name(...)``."""
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and name in (getattr(node.func, "attr", None), getattr(node.func, "id", None))
    ]


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _resolve(node: ast.expr) -> str | None:
    """A translation key's value: a literal, or a constant config_flow imports."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        value = getattr(config_flow, node.id, None)
        return value if isinstance(value, str) else None
    return None


def _problems(tree: ast.AST, selectors: dict[str, object], data_driven: dict[str, str]) -> list[str]:
    """Every way the source breaks the selector rule, one line each."""
    owner = _enclosing_functions(tree)
    problems: list[str] = []
    keyless_owners: set[str] = set()

    for call in _calls(tree, "SelectSelectorConfig"):
        where = f"{owner.get(call, '<module>')}:{call.lineno}"
        key = _keyword(call, "translation_key")
        if key is None:
            keyless_owners.add(owner.get(call, ""))
            if owner.get(call) not in data_driven:
                problems.append(f"{where}: selector has no translation_key")
            continue
        resolved = _resolve(key)
        if resolved not in selectors:
            problems.append(f"{where}: translation_key {resolved!r} has no strings.json selector section")

    for call in _calls(tree, "SelectOptionDict"):
        label = _keyword(call, "label")
        if isinstance(label, ast.Constant) and isinstance(label.value, str):
            problems.append(f"{owner.get(call, '<module>')}:{call.lineno}: literal label {label.value!r}")

    problems.extend(
        f"{name}: on _DATA_DRIVEN but builds no keyless selector" for name in sorted(set(data_driven) - keyless_owners)
    )
    return problems


def test_config_flow_selectors_are_translated() -> None:
    """What #239 needed: no English option labels left in the config flow."""
    assert _problems(ast.parse(_SOURCE.read_text(encoding="utf-8")), _SELECTORS, _DATA_DRIVEN) == []


_WRAP = "def {fn}(self):\n    {body}\n"

# fmt: off
VIOLATIONS = [
    pytest.param("async_step_user", 'SelectSelectorConfig(options=o)', "no translation_key", id="no-key"),
    pytest.param("async_step_user", 'SelectSelectorConfig(options=o, translation_key="nope")',
                 "no strings.json", id="unknown-key"),
    pytest.param("async_step_user", 'SelectOptionDict(value="a", label="All")', "literal label", id="literal-label"),
    pytest.param("async_step_model", 'SelectSelectorConfig(options=o, translation_key="confirm")',
                 "builds no keyless", id="stale-exemption"),
]
# fmt: on


@pytest.mark.parametrize(("fn", "body", "expected"), VIOLATIONS)
def test_each_rule_fires(fn: str, body: str, expected: str) -> None:
    """Live counterparts: each rule reports a violation outside the guard."""
    tree = ast.parse(_WRAP.format(fn=fn, body=body))
    problems = _problems(tree, {"confirm": {}}, {"async_step_model": "catalog models"})
    assert any(expected in p for p in problems), problems


# fmt: off
ALLOWED = [
    pytest.param("async_step_model", 'SelectSelectorConfig(options=o)', id="data-driven-dropdown"),
    pytest.param("async_step_user", 'SelectSelectorConfig(options=o, translation_key="confirm")', id="known-key"),
    pytest.param("async_step_user", 'SelectOptionDict(value=v, label=v)', id="label-from-data"),
]
# fmt: on


@pytest.mark.parametrize(("fn", "body"), ALLOWED)
def test_guards_allow_their_cases(fn: str, body: str) -> None:
    """Guard cases: the exemption, a declared key and a data label pass."""
    tree = ast.parse(_WRAP.format(fn=fn, body=body))
    problems = _problems(tree, {"confirm": {}}, {"async_step_model": "catalog models"})
    assert [p for p in problems if "builds no keyless" not in p] == []
