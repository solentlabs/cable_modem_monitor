---
name: ha-safe-deps-bump
description: Bump drifted dependencies to latest while holding HA-constrained runtime deps within Home Assistant's package_constraints. Use when check_owned_deps or the validate-ci footer reports outdated declared dependencies.
---

# HA-Safe Dependency Bump Skill

Update declared dependencies that have drifted behind their latest
releases, **without** raising a floor past what Home Assistant allows.
Version drift is an expected part of the lifecycle and we do update it,
but the runtime deps HA also installs are pegged: pushing a floor past
HA's `package_constraints.txt` fails `ha-compat-check` in CI and breaks
the HACS/HA install on deploy (the beta.4 incident: `requests` and
`pyyaml` exceeded HA's pins).

## When to Use

- The `make validate-ci` footer (`scripts/check_owned_deps.py`) lists a
  declared version behind its latest release, or a known vulnerability in
  one of our `==` pins. It runs before every push and is the project's only
  update and CVE check: Dependabot is off, with no version-update PRs and
  no alerts, because both cluttered the project.
- A periodic lifecycle dependency refresh.

## Key Rule — what may move and what may not

Categorize each drifted package by **where it is declared**:

- **HA-constrained → HOLD by default.** Third-party runtime deps in the
  *published* packages' `[project].dependencies`:
  - `packages/cable_modem_monitor_core/pyproject.toml`
  - `packages/cable_modem_monitor_catalog/pyproject.toml`

  These ship to PyPI and HA installs them. Their floors are deliberately
  conservative for compatibility breadth. Do not raise a floor just
  because a newer release exists — only on a deliberate need, and only
  within HA's ceiling (proven by `ha-compat-check`).
- **Free → BUMP.** Everything HA never installs:
  - root `pyproject.toml` `[dependency-groups]` (scripts, test, ha-floor,
    lint, capture, dev)
  - the root `ha-latest` group: the current Home Assistant pin.
    `homeassistant` and `pytest-homeassistant` move together to the same
    stable release, never a beta; `make ha-latest-test` is its gate
    (ARCHITECTURE_DECISIONS.md § Adapter tests run on the floor and on a
    pinned current Home Assistant)
  - `packages/cable_modem_monitor_catalog_tools/pyproject.toml` (never installed by HA)
  - the `dev` group in each package's `pyproject.toml` (test-only, not shipped)
  - `pip install` pins and `uses: owner/repo@vN` refs in `.github/workflows/*.yml`
  - `rev:` lines in `.pre-commit-config.yaml`
  - the hooks' Node, `default_language_version.node` in
    `.pre-commit-config.yaml`. The survey compares it within its own major;
    a new major is a deliberate move, made together with `node-version` in
    `.github/workflows/commit-lint.yml`
  - feature pins (`ghcr.io/devcontainers/features/<name>:<major>`) in
    `.devcontainer/devcontainer.json`. This skill covers them instead of
    a Dependabot `devcontainers` entry: one update process, not two, and
    Dependabot's PRs would target `main` rather than the open beta branch.

**Lint, format and type tools move as one.** `ruff`, `black` and `mypy`
are exact pins in two places: the root `lint` group and the pre-commit
hook revs, whose isolated environments cannot read dependency groups.
Bumping one and not the other lets a rule pass locally and fail in CI.
Change both in the same commit:

```bash
grep -nE '(ruff|black|mypy)(==|>=)|rev: v?[0-9]' .pre-commit-config.yaml pyproject.toml
```

## Workflow

### 1. Survey the drift

```bash
.venv/bin/python scripts/check_owned_deps.py
```

Each row is a declared version that needs a commit: a Python pin or cap
that excludes the latest release, a pre-commit `rev:`, Actions ref or
dev container feature behind its latest tag (compared at the pin's
precision, so `@v6` is behind only when v7 exists), or the hooks' Node
behind its major's latest release. It reads declared
versions, not the venv, so a floor that already admits the latest is not
listed. A latest release HA cannot install is not listed either: its own
HA constraint excludes it, or it requires a version of an HA-constrained
package that the HA test environment does not have (types-requests 2.33
needs urllib3 2; HA 2025.1 holds urllib3 below 2).

A dev container feature bump is gated by the Devcontainer CI job, which
runs on a push touching `.devcontainer/**` and has no local mirror.
Feature majors can track the runner OS: beta.7's Devcontainer CI broke
when `ubuntu-latest` moved to 26.04 with docker-in-docker still on `:2`.

### 2. Split into free vs HA-constrained

Grep each drifted package name to find its declaration file and bucket it
per the Key Rule. If a package is declared in both a published
`pyproject.toml` runtime list and a dev file, treat it as HA-constrained.

### 3. Confirm each listed cap is not deliberate

Every listed row is a file edit, but caps are sometimes deliberate
(`har-capture~=`). Read the reason in the nearby comment before moving
one. A floor that admits the latest is never listed: CI and users
install fresh and already get it; only the local `.venv` lags, and
`pip install -U <pkg>` syncs it with no tracked change.

The build is the gate: notify when old, update only if it stays green.
Floored deps already track latest in CI, so they are effectively updated
on every run; the local action is `pip install -U` to match. For held
caps and pins, periodically try moving the spec forward and adopt the
new value only if `validate-ci` (and `ha-compat-check` for runtime deps)
stays green. Take major-version jumps one at a time (e.g. `pytest` 8→9);
several pins are governed by `pytest-homeassistant-custom-component`,
not us, and stay where the harness puts them.

### 4. Verify, and back off breakage

```bash
make validate-ci
```

- Green → keep the batch.
- Red → the bump itself broke the build (new `black`/`ruff` reformat or
  rule, a `pytest` major, a changed lint default). Isolate the offender:
  revert that one package, re-run, and record it as **HELD** with the
  reason. Never force a broken bump through.

### 5. HA-constrained set (report by default)

List the held HA-constrained deps with their current floor. If a bump is
genuinely wanted, raise the floor and prove it stays inside HA's ceiling:

```bash
make ha-compat-check
```

Keep only if green; revert if red. Default outcome is "held, newer
available, floor intentionally conservative."

### 5a. Re-grade the HA quality scale

Follow the re-grading procedure in the docstring of
`scripts/generate_quality_scale_table.py`. A rule or grade change goes in
its own `docs` commit, not the `chore(deps)` one.

### 6. Commit

A standalone `chore(deps)` commit, never folded into feature work. Body
carries a summary table:

```text
| Package | Old | New | Action | Reason |
|---------|-----|-----|--------|--------|
| pytest-mock | 3.14.0 | 3.15.1 | bumped | dev tooling |
| requests| 2.32.3 | (2.34.2) | held | HA-constrained floor |
```

Then the normal flow: show changed files, let the developer stage,
commit, and `make validate-ci` before push.

## Notes

- The HA-compat policy is `.claude/rules/ci-and-dependencies.md` § HA
  compatibility gate; `scripts/check_ha_compat.py` / `make ha-compat-check` enforce that every
  declared floor is satisfiable under HA's `package_constraints.txt`.
- `scripts/check_owned_deps.py` reports only packages we declare directly,
  not the transitive HA / test-harness tree.
- The riskiest bumps are the formatters and test runners (`black`, `ruff`,
  `pytest*`), because a new version changes what passes `validate-ci`, not
  what HA allows. Those are exactly where step 4's back-off matters.
