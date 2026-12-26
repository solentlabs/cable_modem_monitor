# Release Process

This document describes how to create a new release of Cable Modem Monitor.

## Overview

Releases follow a PR-based workflow:

1. **Develop on release branch** → Run release script (prepares version bump)
2. **Create/update PR** → CI validates, review changes
3. **Merge to main** → Creates clean history
4. **Tag main** → Triggers GitHub release workflow

## Key Rules

- **CI runs on push. Publishing runs on tag push.** Don't skip the tag.
- **Never manually edit version numbers.** Use `scripts/release.py`.
- **The working tree carries the last tag's version until a bump.**
  `release.py` updates the version files only at release-prep time, so
  during development the manifest, startup banner, and downloaded
  diagnostics all report the previous tag's number (e.g. `beta.14`
  while `beta.15` work is in flight, untagged). This is expected. The
  startup banner is still the tell: it appends `(local dev)` whenever
  the `CMM_LOCAL_DEV` env var is set (`docker-compose.test.yml` sets
  it for the local harness), so a dev-tree install self-identifies in
  the log regardless of the version it reports. The same variable lets
  the config flow add several entries at one host
  (CONFIG_FLOW_SPEC § Config Entry Uniqueness). Whether a *specific*
  change is live is confirmed by behavior, not the number.
- **Never run `gh release create` manually.** Let CI handle it.
- **Dogfood on local HA** before stable releases (maintainer launches,
  not automated).

## Step-by-Step Release

### 1. Prepare the Release (on the release branch)

`make validate-ci` ends with `scripts/check_owned_deps.py`. It is
informational and always exits 0. It lists only declared versions that
need a commit and known CVEs in our `==` pins; bump them with the
`ha-safe-deps-bump` skill in a separate deps commit. It does not gate a
release.

```bash
# Ensure you're on the release branch with all changes committed
git checkout release/vX.Y.Z-beta.N
git status  # Should be clean

# Run the release script
.venv/bin/python scripts/release.py 3.14.0
```

The release script will:

- Validate version format and clean working directory
- Stop on open code-scanning alerts, any severity, on the release
  branch or on `main` (see below)
- Run tests and code quality checks (pytest, ruff, black, mypy)
- Verify translations are in sync
- Update version in manifest.json, const.py, pyproject.toml files, and test assertions
- Move `[Unreleased]` to `[X.Y.Z] - YYYY-MM-DD` in CHANGELOG.md
- Print changed files and suggested next steps

The script does **not** stage, commit, tag, push, or create releases —
the developer handles all git operations.

**Code-scanning check.** CodeQL runs only in CI, and its job passes even
when it uploads new alerts, so `release.py` asks GitHub with `gh api`
before `make validate-ci` and the version bump. It names each ref (`refs/heads/main` and
`refs/heads/<current branch>`): the alerts endpoint otherwise answers
for the default branch, which is how alert 132 went unseen on its
branch. The release stops on:

- any open alert on the release branch;
- an open alert on `main`, unless that alert's instance on the release
  branch is `fixed` (no instance there still blocks), so a release can
  ship the fix for an alert on `main`;
- no CodeQL analysis of `main`, or a release branch whose newest
  analysis is not of local `HEAD`, since an unanalysed ref lists no
  alerts. Push `HEAD` and let CodeQL finish first.

Needs an authenticated `gh`.

### 2. Stage, Commit, and Push

```bash
# Review changed files, stage, and commit
git diff
git add <changed-files>
git commit -m "chore: bump version to 3.14.0"

# Push the release branch
git push origin release/vX.Y.Z-beta.N

# Create PR if it doesn't exist, or it will update the existing one
gh pr create --title "feat: v3.14.0 - Your Release Title" --body "..."
# Or update existing PR via GitHub UI
```

### 3. Review and Merge

- Every merge into `main` is a tagged release, beta or stable. Retarget
  a contributor PR to the open beta branch first
  ([Contributor PRs target the open beta branch](#contributor-prs-target-the-open-beta-branch))
- Wait for CI to pass
- Review the changes, including the PR **description**: `make
  autoclose-check` scans commit bodies only, so a `Fixes #N` in the body
  is the one auto-close vector nothing catches
- Merge with a **merge commit, never a squash**. **Where tags live**
  tags the merge commit, and a squash produces none; a squash also
  rewrites the head SHAs GitHub uses to mark a PR merged, which costs a
  fork contributor their merged badge and authorship
- `require-pr-approval` cannot be satisfied by the author, so this is a
  `gh pr merge --merge --admin` in practice. Confirm every check is
  green first: the admin flag overrides required status checks too, not
  just the review requirement

### 4. Tag Main and Push

After the PR is merged:

Tag the merge commit by SHA. Don't `git checkout main` first: local
`main` never moves in this workflow (see **Where tags live**), so a
checkout-then-tag risks tagging a stale commit, and it disturbs the
working tree for no gain.

```bash
git fetch origin

# The merge commit the PR produced, straight from GitHub
MERGE_SHA=$(gh api repos/solentlabs/cable_modem_monitor/pulls/204 -q .merge_commit_sha)

# Confirm it is what main points at before tagging it
git rev-parse origin/main

git tag -a v3.14.0 "$MERGE_SHA" -m "Cable Modem Monitor v3.14.0

- Highlight 1
- Highlight 2
- See CHANGELOG.md for details"

# Push the tag (triggers release workflow)
git push origin v3.14.0
```

### 5. Verify Release

The tag push triggers `.github/workflows/release.yml` which:

- Creates a GitHub Release, `prerelease` for a beta tag
- Builds the release body from the matching `## [X.Y.Z]` section of
  `CHANGELOG.md`, **not** from the tag message. The tag message is for
  readers of `git`; what users see is the changelog section, so that
  section has to be right before the tag is pushed.
- Attaches the `cable_modem_monitor.zip` asset the Marketplace and HACS install from

Verify at: <https://github.com/solentlabs/cable_modem_monitor/releases>

## Release Tiers

Two tiers ship: beta and stable. Both publish to PyPI and create
GitHub Releases with a zip asset. Beta tags carry the GitHub
`prerelease` flag; stable tags don't.

| Tier   | Tag pattern       | PyPI      | GitHub Release          | Marketplace visibility            |
|--------|-------------------|-----------|-------------------------|-----------------------------------|
| Beta   | `v*.*.*-beta.*`   | Published | Pre-release + zip asset | Opt-in: Include pre-releases      |
| Stable | `v*.*.*` (no `-`) | Published | Release + zip asset     | Default (auto-update offer)       |

Betas install manually: Settings → Marketplace → Cable Modem Monitor →
⋮ menu → Include pre-releases, then Install another version. On Home
Assistant before 2026.11, HACS → integration → Redownload → "Need a
different version?" → Release. Betas are opt-in: with Include
pre-releases on, the Marketplace offers each new beta as an update, and
nothing installs until the user chooses it.

**Where tags live:**

All tags live on `main`, beta and stable alike. A release is cut on a
short-lived branch off current `main` (`release/vX.Y.Z-beta.N` for a
beta), opened as a PR, gated by required-status-checks + commitlint,
then merged and tagged on the merge commit. Delete the branch after.

Patch releases may carry a beta when the fix is behavior-changing
enough to want field testing first. Earlier patch lines (3.8.1 through
3.8.6, 3.9.1, 3.9.2, 3.10.2, 3.12.1, 3.13.1) shipped straight to
stable; that is precedent, not a rule.

- `require-pr-approval` can't be self-satisfied (GitHub never counts the
  author's own approval), so the maintainer merges with admin bypass.
- A branch off current `main` can't fall behind. If one drifts, rebase
  it onto `main`, don't cherry-pick.
- **"Current `main`" means `origin/main`, not the local branch.** PRs
  merge on GitHub, and `git fetch` advances only the remote-tracking
  ref, so local `main` never moves unless it is checked out and pulled.
  In this workflow it never is. Cut from the fetched ref:

  ```bash
  git fetch origin
  git checkout -b release/vX.Y.Z-beta.N origin/main
  ```

  To bring local `main` current without checking it out, run
  `git fetch origin main:main`. It fast-forwards, and refuses rather
  than rewrites if the branch has diverged.

This replaced a long-lived beta-line branch that fell behind `main` and
let commits dodge the PR gates until they surfaced all at once (the
cause of the beta.11 commitlint rewrite and force-push).

### `hacs.json` configuration

```json
{
  "name": "Cable Modem Monitor",
  "render_readme": true,
  "homeassistant": "2025.1.0",
  "hacs": "2.0.0",
  "zip_release": true,
  "filename": "cable_modem_monitor.zip",
  "hide_default_branch": true
}
```

`zip_release: true` and `hide_default_branch: true` are paired. With
both set, HACS distributes only the zip assets attached to GitHub
Releases and hides the default-branch option from the version
selector entirely. Users can't accidentally try to install from a
branch ref, which would 404 (see "Why branch tracking is unsupported"
below).

The Marketplace reads the same `hacs.json`. `render_readme` applies to
HACS only; the Marketplace always renders the root `README.md`.

### Why branch tracking is unsupported

HACS reads `hacs.json` from the **default branch**, not from the
branch a user is tracking. When `zip_release: true` is set on the
default branch, HACS expects a zip asset on every install path
including branch refs. Branch refs have no GitHub Release object, so
HACS constructs a zip URL that returns 404 — by design, not a bug.

Confirmed by HACS maintainer in
[hacs/integration#3513](https://github.com/hacs/integration/issues/3513)
(closed 2024-02-16):

> *"This is correct. It should not be possible. When a repository
> uses release assets (`zip_release`), only those assets are valid."*
> — ludeeus, HACS maintainer
>
> *"Ask the author if you need a development version. If that was
> possible before, that was a bug."*

`hide_default_branch: true` is the maintainer-recommended companion:
HACS hides the branch dropdown from the version selector entirely so
users don't see the broken path.

For developers who do need to run from a branch (rare — typically
only the maintainer testing an unreleased commit), install outside
HACS: clone the repo, symlink `custom_components/cable_modem_monitor`
into the HA config dir, and `pip install -e` the Core and Catalog
packages.

References:

- [HACS docs — Publish: Integration](https://hacs.xyz/docs/publish/integration/) — overall integration publishing requirements
- [HACS docs — Publish: General](https://hacs.xyz/docs/publish/start/) — `zip_release` field documented as "only supported for integrations"
- [hacs/integration#3513](https://github.com/hacs/integration/issues/3513) — definitive answer on `zip_release` + branch tracking incompatibility

### Rollback safety

`zip_release: true` means HACS and the Marketplace expect a `cable_modem_monitor.zip`
asset on every release a user might roll back to. Older stable
releases (v3.13.x and earlier) lack this asset because the zip
wasn't built before the beta cut. Without a backfill of those older
releases, rollback to a pre-beta release fails with an
asset-not-found error. Forward-only updates work fine.

## Version Numbering

Releases use calendar versions, **YYYY.M.N**, the shape Home Assistant
uses:

- **No zero-padding:** `2027.1.0`, not `2027.01.0`. PEP 440 drops the
  zero, so PyPI would disagree with the tag and manifest.
- **Betas carry the target month** for the whole line and are never
  renamed: `2027.1.0-beta.1` … `beta.N`, on branches
  `release/v2027.1.0-beta.N`.
- **The stable takes the month it ships.** A line whose betas are
  `2027.1.0-beta.N` and which ships in March is `2027.3.0`, which still
  sorts after its betas.
- **Name a line's betas for a month after the last stable's month**, so
  shipping early can never number a stable below its own betas.
- **N is the patch slot:** an emergency patch, or a second stable in
  the same month, is `2027.3.1`. Emergency patches ship when needed.

Plan each line to a quarterly stable target. A low-risk change, such as
a config-only new modem, can ship as a stable sooner; check Auto-detect
first, since a new catalog entry can change what it offers for other
modems.

The number carries no compatibility signal, so a deprecation, removal
or breaking change is announced in CHANGELOG.md.

### Version pinning in manifest.json

`manifest.json` pins both PyPI packages with exact `==` specifiers.
This is deliberate — HA only checks whether the installed version
satisfies the specifier; it never queries PyPI for newer versions
within a range. A `>=` pin would leave users permanently on the
version installed at first setup. The `==` pin forces HA to upgrade
when the manifest changes.

All three packages are released in lock-step. `scripts/release.py`
bumps all version files atomically. Independent versioning is not
supported — even a catalog-only change (new modem config) triggers a
full release, because the user needs an integration update (new manifest pin)
to receive the new catalog version.

## Package Architecture

### What ships where

| Package | Delivery | Contents |
|---------|----------|----------|
| Integration zip (`cable_modem_monitor.zip`) | GitHub release asset | HA adapter: config flow, coordinator, sensors, buttons, services, translations, icons |
| Core (`solentlabs-cable-modem-monitor-core`) | PyPI wheel | Auth, parsers, orchestration, loaders, protocol, MCP tools |
| Catalog (`solentlabs-cable-modem-monitor-catalog`) | PyPI wheel | modem.yaml, parser.yaml for each supported modem |

The integration zip contains only runtime files — `docs/` is excluded from
the zip build. Spec files stay in the repo for contributors but don't
ship to users.

Every artifact carries the MIT notice, the license's one condition:
`release.yml` adds the root `LICENSE` to the zip, and each package keeps
a copy beside its `pyproject.toml` that hatchling puts in the wheel and
the source distribution. `tests/lib/test_license.py` fails when a copy
drifts from the root file.

### Install flow

1. The Marketplace (or HACS) downloads `cable_modem_monitor.zip` from the GitHub release
2. It extracts the zip into `custom_components/cable_modem_monitor/`
3. HA reads `manifest.json` → sees `requirements` pins
4. HA pip-installs Core and Catalog from PyPI (exact `==` pins)
5. Integration loads

### Manifest loggers

`manifest.json` declares `loggers` for both PyPI packages:

```json
"loggers": [
    "solentlabs.cable_modem_monitor_core",
    "solentlabs.cable_modem_monitor_catalog"
]
```

This tells HA to include Core and Catalog log output when a user
enables debug logging for the integration. Without this field, only
the `custom_components.cable_modem_monitor` logger is captured.

## Branching and Merging

### Applying a fix to multiple release branches: rebase, don't cherry-pick

When the same fix needs to land on multiple in-flight release branches
(e.g., v3.11.0 and v3.12.0):

1. Commit the fix to the base branch first (e.g., v3.11.0).
2. Rebase the child branch onto the updated parent:
   `git checkout release/v3.12.0 && git rebase release/v3.11.0`
3. Force push the rebased branch: `git push --force-with-lease`

Cherry-picking creates duplicate commits with different SHAs; when the
branches eventually merge to main, you get duplicate history or merge
conflicts. The exception is backporting to *unrelated* branches (e.g.,
an older release line) — cherry-pick is fine there.

### Release branches → main: merge commits, not squash

- Preserves release branch history.
- Child branches rebase cleanly without "skipped commit" noise.
- Shows clear release boundaries in `git log`.

`main` carrying a beta version string is fine: Marketplace and HACS
users who haven't opted into pre-releases install the latest *stable
tag*, not the default branch.

### Contributor PRs target the open beta branch

Contributors open PRs against `main` (GitHub's default); the maintainer
retargets each to the open `release/vX.Y.Z-beta.N` branch with
`gh api repos/solentlabs/cable_modem_monitor/pulls/<n> -X PATCH -f base=<branch>`
(`gh pr edit --base` fails on a GitHub GraphQL deprecation). The beta
branch is then the only PR into `main`, so a release arrives as one
reviewed range. Tests and hassfest run on PRs into `release/*` as
well as `main`, including the `edited` event a base change sends, so
moving a PR re-runs them. A fork's runs then wait for maintainer
approval, as #239's did. CodeQL scans the beta branch on push, after
the merge.

The required `Changelog Check` fails a PR into `main` unless its head is
a `release/vX.Y.Z[-beta.N]` branch of this repo, so a PR left on `main`
shows red before an `--admin` merge.

### CHANGELOG ownership

Contributors don't write CHANGELOG entries. The maintainer reconciles
`[Unreleased]` against `git log <last-tag>..HEAD` before running
`release.py`, which promotes the section verbatim (see
[Release Checklist](#release-checklist)).

`changelog-check.yml` (required on `main`) enforces two things:

- `scripts/check_changelog.py` validates structure on every PR:
  `[Unreleased]` first, version headings well-formed and descending,
  Keep a Changelog sections plus the release-narrative ones (`Overview`,
  `Upgrade Notes`, `Highlights...`) only, no roadmap P-numbers or
  placeholders. Prose always sits under a `###` heading.
  It reports only on lines the branch touches, so entries published
  before these rules existed are read for context (version order,
  duplicate detection) but never flagged; `--all` covers the whole file.
  Local mirror: `make changelog-check`, part of `make validate-ci`.
- A PR into `main` that changes code under `custom_components/` or
  `packages/` must also change `CHANGELOG.md`. PRs into a beta branch
  are exempt; that is where contributor work lands.

### What earns an entry

Keep a Changelog's test: changelogs are for humans, and an entry is a
*notable* change. This file has two kinds of human — someone deciding
whether to update, who sees only the release body (see
[Verify Release](#5-verify-release)), and a contributor reading the
per-version detail.

Write an entry when a reader would act differently: change an automation,
regenerate a dashboard, expect a new sensor, follow a new contribution
rule. Internal and process changes pass that test too, which is why the
commit-lint and catalog-gate work is logged.

Always write one for a **deprecation, a removal, or a security fix**, even
when nothing else in the release is notable: the version number doesn't
signal them ([Version Numbering](#version-numbering)).

Skip behaviour-identical refactors, test-only changes and comment edits.
Describe the change, not the commit — a section that reads like `git log`
has failed its reader.

`Highlights` and `Upgrade Notes` carry a higher bar: those are read
mid-update. A change can be real, logged, and still not belong there.

### How an entry reads

- `Highlights` and `Upgrade Notes` say what a user sees or must do.
  Implementation (a library, a protocol name) stays in the detailed
  sections.
- Link everything an entry names, with full URLs, since the release
  body is also read in HACS, which resolves no repo-relative paths: a
  modem to its `modem.yaml` on `main`, an issue to `/issues/N`, a pull
  request to `/pull/N`, a person to their GitHub profile.
- Modem and configuration counts use the catalog README's basis, the
  numbers a reader can check.

## Release Checklist

- [ ] All tests passing (`pytest tests/ -v`)
- [ ] Code quality checks passing (`ruff check`, `black --check`, `mypy`)
- [ ] CHANGELOG.md `[Unreleased]` reconciled against `git log <last-tag>..HEAD --oneline` — every user-facing commit has an entry (`release.py` promotes `[Unreleased]` verbatim; it does not generate entries)
- [ ] Version numbers consistent (manifest.json, const.py)
- [ ] PR reviewed and merged to main
- [ ] Tag created on main (not the release branch)
- [ ] GitHub Release created automatically
- [ ] Stable only: the line's `release:` label matches the stable's number ([CONTRIBUTING.md § Issue Labels](../../CONTRIBUTING.md#issue-labels))
- [ ] Verify the Marketplace picks up the new version

## Troubleshooting

### A CI job failed

1. Read the failed job's log.
2. If the change could have caused it, fix the change. Don't rerun.
3. If an outside service failed (HACS, GitHub, a download), rerun the
   failed job once: `gh run rerun <run-id> --failed`.
4. If it fails again, treat it as real and investigate.

The HACS check retries once on its own, on a new runner, so when it is
red, skip step 3.

### "Tag already exists"

If you accidentally pushed a tag to the wrong branch:

```bash
# Delete remote tag
git push origin --delete v3.14.0

# Delete local tag
git tag -d v3.14.0

# Start fresh from the tagging step
```

### PR shows "Expected — Waiting for status to be reported" on required checks

The `require-status-checks` repository ruleset matches check names as
plain strings. If a workflow job is renamed, the ruleset doesn't know —
it just never sees the old name reported and the check hangs as
"Expected" forever.

Fix: update the ruleset to use the new job name. The current required
checks live in ruleset ID `10547747`. Update via:

```bash
gh api repos/solentlabs/cable_modem_monitor/rulesets/10547747 --method PUT --input <payload>
```

where `<payload>` is the full ruleset JSON with the corrected `context`
strings. See `.claude/rules/ci-and-dependencies.md` § "Adding a new CI
job" for the rule that prevents this drift.

### Release workflow didn't trigger

Ensure the tag follows the pattern `v*` (e.g., `v3.14.0`). Check `.github/workflows/release.yml` for the trigger configuration.

---

Last updated: 2026-12-14
