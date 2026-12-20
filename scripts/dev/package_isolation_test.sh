#!/bin/bash
# Run each package's tests in a fresh venv holding only what that package
# declares: its own pyproject dependencies and its `dev` group, plus the
# upstream packages it depends on. A test that imports anything undeclared
# fails here, as it would for a downstream packager (nixpkgs#602148).
# ARCHITECTURE_DECISIONS.md § Dependencies are declared once, in pyproject.toml.
#
# CI's test-packages job and `make test` both run this script, so the two
# cannot drift. The venvs are rebuilt on every run, since one left over from
# an earlier run could hold a dependency since dropped; uv builds each in
# about two seconds. Every package runs even after one fails, and the exit
# status is non-zero if any did.
#
# Usage: package_isolation_test.sh [venv-base-dir]   (default .venv/iso)
# The catalog_tools venv is left in place for CI's later steps.

set -uo pipefail

BASE="${1:-.venv/iso}"
[[ "$BASE" = /* ]] || BASE="$(pwd)/$BASE"
CORE=packages/cable_modem_monitor_core
CATALOG=packages/cable_modem_monitor_catalog
TOOLS=packages/cable_modem_monitor_catalog_tools

# A private uv, as `make ha-latest-test` uses; the main venv's uv is pinned by
# Home Assistant. Inside .venv, so linters and pytest skip it.
UV=.venv/uv-tool/bin/uv
if [ ! -x "$UV" ]; then
    python3 -m venv .venv/uv-tool && .venv/uv-tool/bin/pip install --quiet uv || exit 1
fi

FAILED=()

# run_package <name> <coverage floor> <install args...>
run_package() {
    local name="$1" floor="$2"
    shift 2
    local venv="$BASE/$name"
    echo "=== $name: isolated venv at $venv"
    rm -rf "$venv"
    if ! "$UV" venv --quiet --python 3.12 "$venv" || ! "$UV" pip install --quiet --python "$venv/bin/python" "$@"; then
        FAILED+=("$name (install)")
        return
    fi
    if ! (
        cd "packages/cable_modem_monitor_$name" &&
            "$venv/bin/python" -m pytest tests/ -v --tb=short -p no:cacheprovider \
                --cov="solentlabs/cable_modem_monitor_$name" --cov-report=term-missing \
                --cov-fail-under="$floor"
    ); then
        FAILED+=("$name")
    fi
}

run_package core 95 -e "$CORE" --group "$CORE/pyproject.toml:dev"
run_package catalog 95 -e "$CORE" -e "$CATALOG" --group "$CATALOG/pyproject.toml:dev"
run_package catalog_tools 90 -e "$CORE" -e "$CATALOG" -e "$TOOLS" --group "$TOOLS/pyproject.toml:dev"

if [ ${#FAILED[@]} -gt 0 ]; then
    echo "✗ Isolated package tests failed: ${FAILED[*]}"
    exit 1
fi
echo "✓ Isolated package tests passed"
