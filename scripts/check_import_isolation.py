#!/usr/bin/env python3
"""Fail on an import cycle or an import against the package dependency direction.

Direction: each unit may import only upstream of itself
(ARCHITECTURE_DECISIONS.md § Three runtime packages with strict dependency
direction). A split install would raise a missing-module error; in this
monorepo every package is installed together, so the check reads each
file's imports statically. It sees imports, not code that exists only to
serve a downstream unit, and not filesystem paths into another unit.

Cycles: fail when a shipping module cannot be imported on its own.

Catches import cycles that only surface on a leaf-first import. A cycle
between two packages is invisible when something always imports the
"safe" side first, so the suite stays green while any consumer importing
the leaf directly gets ImportError. Both cycles this repo has had
(analysis.actions/auth, analysis.format/mapping) had that shape.

Each module is imported into a fresh interpreter state: the package tree
is purged from sys.modules first, so import order is the module's own,
not whatever a previous import left cached.

With no arguments, sweeps every file (~30s, for validate-ci). Given paths,
checks only those (fast enough for pre-commit). Scoping to staged files
is sound for both checks: introducing a cycle means editing a module
inside it, and a wrong-direction import lives in the file that adds it.
"""

from __future__ import annotations

import ast
import importlib
import sys
import traceback
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

CORE = "solentlabs.cable_modem_monitor_core"
CATALOG = "solentlabs.cable_modem_monitor_catalog"
TOOLS = "solentlabs.cable_modem_monitor_catalog_tools"

# Each unit directory and the modules nothing in it may import. Whole
# directories, tests and scripts included: CI runs them with only the
# upstream packages installed.
DIRECTION_RULES: dict[str, tuple[str, ...]] = {
    "packages/cable_modem_monitor_core": (CATALOG, TOOLS, "custom_components", "homeassistant"),
    "packages/cable_modem_monitor_catalog": (TOOLS, "custom_components", "homeassistant"),
    "custom_components/cable_modem_monitor": (TOOLS, f"{CORE}.test_harness"),
}

# Cycle check: the pip-installable library trees, which third parties
# import directly, so leaf-first import is a real access pattern.
NAMESPACE = "solentlabs"
PACKAGE_ROOTS = (
    REPO_ROOT / "packages" / "cable_modem_monitor_core" / NAMESPACE,
    REPO_ROOT / "packages" / "cable_modem_monitor_catalog_tools" / NAMESPACE,
)


def _module_name(path: Path, root: Path) -> str:
    """Dotted module name for a source path under a package root."""
    parts = list(path.relative_to(root.parent).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _all_modules() -> list[str]:
    """Every importable module under the published package roots."""
    return [_module_name(p, root) for root in PACKAGE_ROOTS for p in sorted(root.rglob("*.py"))]


def _modules_for(paths: list[str]) -> list[str]:
    """Module names for the given paths, skipping anything outside the roots."""
    names: list[str] = []
    for raw in paths:
        path = Path(raw).resolve()
        for root in PACKAGE_ROOTS:
            if path.is_relative_to(root) and path.suffix == ".py":
                names.append(_module_name(path, root))
                break
    return sorted(set(names))


def _imported(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Every absolute module an AST imports, with its line; nested imports included."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.lineno, node.module
            for alias in node.names:
                yield node.lineno, f"{node.module}.{alias.name}"


def _is_banned(name: str, banned: tuple[str, ...]) -> bool:
    """Whether a module is one of the banned ones or inside one (module boundaries, not prefixes)."""
    return any(name == b or name.startswith(b + ".") for b in banned)


def _direction_violations(repo_root: Path, paths: list[Path] | None = None) -> list[str]:
    """``file:line: imports X`` for every import against DIRECTION_RULES."""
    violations: list[str] = []
    for unit, banned in DIRECTION_RULES.items():
        root = repo_root / unit
        if paths is None:
            files = sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
        else:
            files = sorted({p for p in paths if p.suffix == ".py" and p.is_relative_to(root)})
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            hits: dict[int, str] = {}
            for line, name in _imported(tree):
                # First hit per line: the module itself, before its imported names.
                if line not in hits and _is_banned(name, banned):
                    hits[line] = name
            violations += [f"{path.relative_to(repo_root)}:{line}: imports {name}" for line, name in hits.items()]
    return sorted(set(violations))


def _purge() -> None:
    """Drop the namespace from sys.modules so the next import runs cold."""
    for name in [n for n in sys.modules if n.split(".")[0] == NAMESPACE]:
        del sys.modules[name]


def main() -> int:
    args = sys.argv[1:]
    direction = _direction_violations(REPO_ROOT, [Path(a).resolve() for a in args] if args else None)
    if direction:
        print(f"❌ {len(direction)} import(s) against the package dependency direction:\n")
        for line in direction:
            print(f"  {line}")
        print("\nSee ARCHITECTURE_DECISIONS.md § Three runtime packages with strict dependency direction.\n")

    modules = _modules_for(args) if args else _all_modules()
    if not modules:
        return 1 if direction else 0

    scope = f"{len(modules)} changed" if args else f"all {len(modules)} shipping"
    print(f"🔍 Checking {scope} module(s) import standalone...")
    failures: list[tuple[str, str]] = []

    for name in modules:
        _purge()
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - any import-time failure is a defect
            # Last frame is where it actually broke; the rest is the
            # import chain, which is the useful part for a cycle.
            failures.append((name, traceback.format_exc(limit=-1).strip()))

    if failures:
        print(f"\n❌ {len(failures)} module(s) cannot be imported on their own:\n")
        for name, tb in failures:
            print(f"  {name}")
            for line in tb.splitlines():
                print(f"      {line}")
            print()
        print("An import cycle is the usual cause. Defer the from-package")
        print("import into the function that uses it, or move the shared")
        print("symbol to a module both sides can import.")
        return 1

    print(f"✅ {len(modules)} module(s) import standalone")
    return 1 if direction else 0


if __name__ == "__main__":
    sys.exit(main())
