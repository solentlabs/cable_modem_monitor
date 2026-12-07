# Modem Intake Pipeline

How new modems go from a HAR capture to a tested catalog entry.

> **Authoritative spec:** [ONBOARDING_SPEC.md](ONBOARDING_SPEC.md)
> covers tool contracts, decision trees, validation rules, worked examples,
> and error handling in full detail. This document is an overview.

---

## Who Does What

| Role | What they do |
| ------ | ------------- |
| **HA user filing a request** | Captures a HAR with [har-capture](https://github.com/solentlabs/har-capture) and submits it via [modem request issue](https://github.com/solentlabs/cable_modem_monitor/issues/new?template=modem_request.yml). |
| **Catalog contributor** | Runs the intake pipeline on their own HAR or on a submitted one, produces a draft catalog entry, opens a PR. AI assistance (e.g., [Claude Code](https://claude.com/claude-code)) is the expected helper for the judgment steps. See [MODEM_INTAKE_WORKFLOW.md](MODEM_INTAKE_WORKFLOW.md). |
| **Maintainer** | Reviews and merges PRs, develops Core when a CoreGap is reported, ships releases. |
| **MCP tools** | Orchestration accelerator for runs driven through an AI agent. Handle deterministic steps — HAR parsing, pattern matching, config generation, validation, test execution. |
| **LLM** | Handles judgment calls — ambiguous HTML formats, metadata web search, test failure diagnosis. |

The pipeline tooling is plain Python, but the judgment layer realistically benefits from AI assistance. This project itself was built with Claude Code; that's the assumed contributor path. Manual config creation also works — the specs are the authority — but expect it to take more iteration.

---

## Pipeline Overview

```text
HAR file
    │
    ▼
validate_har ─── structural + auth flow checks
    │
    │             catalog/modems/
    │                  │
    ▼                  ▼
    │             scan_fleet ─── build FleetPatterns from proven configs
    │                  │
    ▼                  │
analyze_har(fleet) ◄───┘ transport, auth, session, actions, format, fields
    │
    ├── hard_stops? → stop, report to user
    ├── core_gaps? → stop, report what Core needs (see below)
    ├── timing → slowest polled response and the timeout it supports
    ├── unread_resources → key skeletons of the endpoints nothing read
    │
    ▼
enrich_metadata ─ infer defaults, detect missing fields
    │
    ├── missing fields? → LLM web search (chipset, DOCSIS version, ISPs)
    │
    ▼
generate_config(fleet) ─ modem.yaml + parser.yaml (Pydantic-validated)
    │
    ├── validation errors? → LLM fixes, retries
    │
    ▼
generate_golden_file ─ parse HAR through generated config
    │
    ▼
write_modem_package ── place all files in catalog directory
    │
    ▼
run_tests ─────── HAR replay → orchestrator cycle → golden file diff
    │
    ├── failures? → LLM diagnoses, fixes config, re-runs
    │
    ▼
catalog entry ready for review
```

**Two outcomes:**

- **Known patterns:** Pipeline runs end-to-end, produces a tested catalog entry.
- **Unknown patterns:** Pipeline stops with a CoreGap report (see below).

---

## What's Deterministic vs. What's Judgment

The pipeline separates deterministic logic (repeatable, testable Python code) from LLM judgment (ambiguity resolution, web search, diagnosis).

| Step | Deterministic (Python function) | Judgment (LLM) |
| ------ | -------------------------- | ----------------- |
| HAR validation | Structural checks, auth flow detection — fail-fast gate | — |
| Fleet scan | `scan_fleet()` builds patterns from catalog parser.yaml files | — |
| Transport detection | HNAP marker scan, URL pattern matching | — |
| Auth detection | Pattern matching against `auth_patterns.json` | Intended: ambiguous cases presented for a decision. Today the detector returns one strategy and no alternatives — see [Detection Owes the LLM Evidence](#detection-owes-the-llm-evidence-not-a-verdict) |
| Format detection | HNAP: deterministic. HTTP: candidate list | HTTP: LLM reads response bodies, picks format |
| Field mapping | Column/field extraction from HAR content, service flow aggregate detection, fleet patterns augment direction and system_info label detection | — |
| Request timing | Slowest polled response in the HAR, rounded up for headroom over the default timeout | Judge whether the suggested `timeout` fits the modem |
| Unread resources | Subtract every endpoint the config reads from the HAR's 2xx JSON endpoints; reduce each remainder to its key skeleton | Read the skeletons and decide whether anything there is worth mapping |
| Metadata enrichment | Inference from analysis + defaults | Web search for missing fields (chipset, ISPs) |
| Config generation | Pydantic validation, constraint checking | Fix validation errors and retry |
| Golden file generation | Parse HAR through config | Sanity-check channel counts |
| Testing | HAR replay, golden file diff | Diagnose failures, fix config |

See [ONBOARDING_SPEC.md § Tool boundaries](ONBOARDING_SPEC.md#tool-boundaries) for the full responsibility matrix.

---

## Detection Owes the LLM Evidence, Not a Verdict

Intake never aimed to detect every config deterministically. The goal is a
near-perfect config with the remaining gaps named, and the LLM is the layer
that gets there. A tool returning one answer with no alternatives does not
serve that judgment step, it removes it.

Two steps already work the intended way. HTTP format detection emits a
candidate list and the LLM picks by reading response bodies. Unread
resources emit key skeletons and the LLM decides what is worth mapping.
Neither gates, and both hand over evidence rather than a conclusion.

HTTP auth detection mostly does not. Outside JSON logins it returns a
single answer, and a failure is a hard stop rather than a shortlist. The
cost is not missed capability, it is **a wrong answer with only generic doubt**:
a login read as the first strategy that matched, with nothing reporting
the evidence that makes it another (a response's `created.token`, the
one fact that makes a login `bearer`).

**The rule.** Where a detection is ambiguous, report the alternatives and
the wire evidence for each, not the winner alone. Where the capture cannot
settle it, say so and name what a better capture would show. Both are
successes: the first yields a config, the second yields a gap report, and
the mission counts them equally.

**The catalog is the strongest hint.** Committed configs already hold the
discriminating strings — `token_path: created.token`, `action_name:
SetArrisConfigurationInfo`, `todo: reboot`, `fun: 8`. Reporting "N committed
modems declare this shape, here they are" alongside the wire evidence gives
the LLM precedent it can read.

The scan is a hint source, not a detection source. Deriving *detection
itself* from committed configs would require deciding which `modem.yaml`
fields are recognition signal and which are runtime behaviour —
`action_name` is the former, `cookie_name` the latter — a judgment no scan
can make and the LLM makes for free. As a hint source the distinction stops
mattering. Note that
`scan_fleet()` reads only `parser.yaml`; auth and actions live in
`modem.yaml`, which pattern extraction never opens.

**What this measures.** Exact-match grading answers a question the mission
never asked. The fitting measure is whether the correct answer was among the
candidates offered, and whether un-inferable cases were flagged as gaps.
[Ambiguities](ONBOARDING_SPEC.md#ambiguities-resolve-then-proceed) are the
first detection that emits candidates, and the regression scores them that
way ([Ambiguity resolution](#intake-pipeline-regression)). They cover a
JSON login's strategy ([ONBOARDING_SPEC.md § JSON login](ONBOARDING_SPEC.md#json-login)),
an HNAP `hmac_algorithm` the capture cannot show
([ONBOARDING_SPEC.md § HNAP transport](ONBOARDING_SPEC.md#hnap-transport)),
JSON-RPC error codes and restarts, CBN action codes, and HTTP action
endpoints no pattern knows. Detection that returns one answer keeps its
exact-match grade as the interim proxy.

---

## CoreGap: When the Pipeline Stops

A **CoreGap** means the modem uses a pattern that Core doesn't support yet. The pipeline detects it, reports it, and stops. No guessing, no workarounds.

| Gap Category | What It Means | What Core Needs |
| ------------- | --------------- | ----------------- |
| `unmatched_login` | Login POST to an endpoint not in known patterns | New URL pattern in `auth_patterns.json`, or a new auth strategy |
| `auth_unknown` | Auth mechanism doesn't match any known strategy | New auth strategy implementation |

Well-known modems with standard patterns produce zero gaps. Novel modems produce gaps that require a development effort before onboarding can proceed.

**Gap categories are endpoint-level, and cover auth only.** A
data endpoint the generator does not read produces no gap: intake writes a
`parser.yaml` that simply omits it, and the pipeline reports success. That
is how the service flow resource behind issue #185 was captured in the HAR,
fetched successfully, and left unread without anything flagging it. Detection
coverage for data endpoints is measured by intake accuracy, not gated by a
gap category, so a field the pipeline cannot generate shows up as a lower
percentage rather than a stop. The unread-resource report below is what makes
such an endpoint visible; it does not make it a gap.

When the pipeline stops on a gap, the report contains enough detail (phase, category, summary, wire evidence) to file a GitHub issue for the development work.

---

## Unread Resources: What Nothing Looked At

`analyze_har` also reports `unread_resources` — every 2xx JSON endpoint in
the HAR that no part of the generated config consumes. Endpoints reached as
a parser resource, as the auth login endpoint, or as an action are
subtracted; what remains is what nothing asked about.

Each entry carries the path, status, content type, and the response body's
**key skeleton with value types** — never values. Keys are what make the
judgment possible: an LLM recognizes `maxTrafficRate` as a provisioned rate
where `856000000` on its own says nothing. Values are where MAC addresses,
serial numbers, and boot filenames live, and this report flows into an LLM
context and often into a GitHub issue.

**This is not a gate.** Every HAR has unread endpoints — UI preferences,
language lists, LED settings — so a gate here would fail every intake. It
rides alongside `warnings`: always present, informational, never failing.
The pipeline does not classify what the endpoints contain or suggest
mappings; producing the shape is the whole job, and the judgment belongs to
the LLM reading it.

---

## Fleet Patterns (Layer 2)

The pipeline uses a three-layer detection model:

1. **Core baseline** — deterministic heuristics built into `analyze_har`
2. **Fleet patterns** — proven patterns extracted from existing catalog entries
3. **LLM gap-fill** — judgment calls for ambiguous cases

`scan_fleet()` reads all `parser.yaml` files in the catalog and builds a `FleetPatterns` instance containing selector-to-direction mappings, system_info label/ID/JSON-key mappings, delimiters, channel type values, aggregate field patterns, and uptime formats. This is passed to both `analyze_har(fleet=...)` and `generate_config(fleet=...)`.

Fleet patterns grow automatically as new modems are onboarded — each new parser.yaml enriches detection for future modems that share similar patterns.

`scan_fleet(catalog, exclude=modem_dir)` builds the fleet without one modem's directory: its parser patterns, its `password_field` names and its confirmed `modem.yaml` values all teach nothing. The intake regression uses this for every HAR (below).

---

## Data-Driven Extension Points

Three JSON pattern files control what the pipeline recognizes. Adding support for a new login URL, action endpoint, or service flow spelling is a data change, not a code change:

- **`auth_patterns.json`** — known login URL patterns and credential field names. When `analyze_har` sees a POST to a URL matching a pattern here, it classifies the auth strategy.

- **`action_patterns.json`** — known action URLs (logout, restart, reboot). When `analyze_har` sees POST requests matching patterns here, it maps them to modem actions. **URLs only**, which is the limit of this extension point rather than a gap in its data: a firmware that names the action anywhere else is invisible to it no matter what is added to the file. Three families do exactly that — HNAP in the `SOAPAction` header, CBN in the setter's `fun=` code, and form modems in a body parameter such as `todo=reboot`, all of them POSTing to one endpoint that serves every action. HNAP is the one with a code-side substitute: `detect_hnap_actions()` matches action names containing `logout`, `reboot`, `restart` or `reset`, so a vendor spelling like `SetArrisConfigurationInfo` is missed and no data change can reach it. Reading these is a detector capability question, not a pattern-file entry — and the cheaper answer is to report the `SOAPAction` names, `fun=` codes and body parameters a capture contains, with the committed configs that declare the same strings, rather than to encode every vendor spelling. See [Detection Owes the LLM Evidence](#detection-owes-the-llm-evidence-not-a-verdict).

- **`service_flow_patterns.json`** — the wire vocabulary of a service flow resource: which item keys name a direction, which name a provisioned maximum, and which direction spellings are not the canonical words. All are matched case-insensitively.

The files live in Catalog Tools (`solentlabs/cable_modem_monitor_catalog_tools/analysis/`). Extending them is the first step when a CoreGap is reported for an unmatched endpoint.

What stays in code is the output contract, not the wire vocabulary: the canonical direction words and the field names they produce (`provisioned_speed_down` and siblings) define registered fields, so they are not an extension point.

Two more vocabularies are not files at all. Uptime `format` strings and the `docsis_status` spellings meaning "Operational" are harvested from the fleet's committed configs by `scan_fleet()`, so onboarding a modem with a new uptime shape or a new vendor status word extends the candidate list for every modem after it.

---

## Where Things Live

| Artifact | Location |
| ---------- | ---------- |
| Pipeline tools (validate, analyze, enrich, generate, test) | `packages/cable_modem_monitor_catalog_tools/solentlabs/cable_modem_monitor_catalog_tools/` |
| Pattern files (auth, actions) | `.../catalog_tools/analysis/auth/` and `.../catalog_tools/analysis/actions/` |
| Pattern file (service flows) | `.../catalog_tools/analysis/mapping/service_flow_patterns.json` |
| Fleet scanner | `packages/cable_modem_monitor_catalog_tools/solentlabs/cable_modem_monitor_catalog_tools/fleet_scanner.py` |
| Intake pipeline regression (accuracy tracking + auth audit) | `packages/cable_modem_monitor_catalog_tools/scripts/intake_pipeline_regression.py` |
| Test harness (HAR replay, golden file comparison) | `packages/cable_modem_monitor_core/solentlabs/cable_modem_monitor_core/test_harness/` |
| Modem catalog entries (output) | `packages/cable_modem_monitor_catalog/solentlabs/cable_modem_monitor_catalog/modems/{manufacturer}/{model}/` |
| Authoritative spec | `packages/cable_modem_monitor_catalog_tools/docs/ONBOARDING_SPEC.md` |
| Runnable workflow | [MODEM_INTAKE_WORKFLOW.md](MODEM_INTAKE_WORKFLOW.md) |

---

---

## Intake Pipeline Regression

`scripts/intake_pipeline_regression.py` measures how well the pipeline
reproduces committed catalog configs when run against the same HAR as a
fresh submission. It is a **report, not a gate**: `make
intake-regression` (run by `validate-ci` and mirrored in CI) computes
fleet onboarding accuracy fresh from the catalog every run and never
fails the build on accuracy. The durable trend lives in the timestamped
scorecard artifact (`--scorecard`), and per-modem parse correctness is
gated independently by the golden replay tests. Findings indicate where
the intake pipeline — or the capture, to be resolved in har-capture —
can improve, not regressions in Core.

```bash
python packages/cable_modem_monitor_catalog_tools/scripts/intake_pipeline_regression.py
python packages/cable_modem_monitor_catalog_tools/scripts/intake_pipeline_regression.py --modem arris/sb8200 -v
python packages/cable_modem_monitor_catalog_tools/scripts/intake_pipeline_regression.py --scorecard scorecard.json
```

**What it reports:**

| Status | Meaning |
|--------|---------|
| `CLEAN` | Generated golden file matches committed golden file exactly |
| `DRIFT` | Pipeline ran but generated output differs from committed golden file |
| `FAILURE` | Pipeline stage failed (validate_har, analyze_har, resolve_ambiguities, generate_config) |

Fleet-wide **field accuracy** is reported as a percentage of committed
golden file fields correctly reproduced by the pipeline. This tracks
improvement over time as the pipeline gains new pattern recognition.

**Channels pair by identity, then by order**
(`regression/golden_compare.py`). A committed channel is graded against
the generated channel with the same `channel_type` and `channel_id`, so a
dropped or extra row costs that one channel rather than misaligning every
channel after it. Channels left unpaired, such as generated channels whose
id is missing or wrong, are compared in order, so a wrong id costs that
field and not the channel's correct values. A section whose committed
channels have no unique identity is compared by position.

**Each HAR is graded as a new modem.** The fleet patterns its intake
runs with are scanned without its own modem directory, so its committed
config is the answer key and never a source of learning. A pattern only
that modem declares cannot raise its own score; the score rises when
something learned from other modems transfers.

This is a report. The regression gate is the golden replay
(`test_modem_har_replay`), which replays each saved HAR through its
committed config and uses no fleet.

A HAR the pipeline cannot process scores **zero against its full field
count**, never dropping out of the denominator: a modem the pipeline
fails outright is its worst result, not an absent one, and excluding it
would raise the percentage. Only the `INCOMPLETE HARS` list is excluded,
because a capture that never recorded the flow measures the capture
rather than the pipeline.

A HAR joins that list by carrying `log._solentlabs.intake_status`; any
non-empty value skips it, and `intake_reason` is printed beside it.
Values in use:

| `intake_status` | Meaning |
|-----------------|---------|
| `synthetic` | Built by a script or by hand, not recorded from a browser session ([MODEM_INTAKE_WORKFLOW.md § Assembled fixtures](MODEM_INTAKE_WORKFLOW.md#assembled-fixtures)). It records no firmware, so its score would measure the fixture, not the pipeline |
| `needs-recapture` | A real capture missing part of the flow, such as a session already open when recording began |

The marker is metadata beside `entries` and changes no recorded entry.
The golden replay still runs every marked HAR.

**Which config a HAR is graded against.** A modem directory may hold
several HARs, each capturing a different auth variant alongside its own
`modem-<variant>.yaml`. Both grades resolve the committed config from
the HAR stem via Core's `resolve_modem_config()` — exact match, then
stem walk, then `modem.yaml` — the same rule the golden replay tests
use. Grading every HAR against the base `modem.yaml` instead compares a
capture to a config that does not describe it, and reports the
disagreement as a pipeline defect: before this was fixed, the four
SB8200 variants and the SB6190 nonce capture produced five auth
`mismatch` lines in which the detector and the catalog in fact agreed.

**Timeout grading** compares the pipeline's `suggested_timeout` (the default when no hint)
against the committed `timeout` per HAR: `match` or `mismatch`. It is the measurement behind
the timing hint's 1.45 ratio ([ONBOARDING_SPEC.md § Request Timing](ONBOARDING_SPEC.md#post-analysis-request-timing)).

**Actions grading** compares pipeline-detected logout/restart actions
against the committed config per HAR
(`analysis/actions/grading.py`):

| Grade | Meaning |
|-------|---------|
| `match` | Type, identity (method + endpoint, hnap action_name, or json_rpc method), and params all reproduced |
| `partial` | Identity matches; params or json_body differ, are missing, or are extra. A missing json_body reads `json_body unobserved` when the capture holds no request, and `json_body encoded` when the observed body held sanitized or encrypted values ([ONBOARDING_SPEC.md § Restart](ONBOARDING_SPEC.md#restart)) |
| `pipeline_only` | Pipeline detected an action the catalog never adopted — candidate enrichment, or a false positive |
| `committed_only` | Committed action the pipeline cannot produce from the HAR (human-authored config, or action never fired during capture) |
| `mismatch` | Type, endpoint, method, or action_name disagree — investigate which side is wrong |

Human-authored fields a HAR cannot show (`pre_fetch_action`,
`action_auth`, `requires_session`, response keys) are out of grading
scope.

**A detected action is a candidate, not a finding.** `pipeline_only` is
the expected grade for most of them, and adopting one is a runtime
decision the capture cannot make. `actions.logout` is the clear case:
declaring it makes logout fire after every successful poll and before a
same-poll auth retry ([MODEM_YAML_SPEC.md § Single-session
modems](../../cable_modem_monitor_core/docs/MODEM_YAML_SPEC.md)). It is
the remedy for single-session firmware, evidenced by a second login
failing while one is active — which a capture of one session cannot
show. Seeing `GET /Logout.htm` means the user clicked logout while
capturing; that the endpoint exists is not a reason to call it every
poll. Restart is likewise gated by hardware confirmation, since the
catalog does not ship a reboot button nobody has pressed. Read the
`pipeline_only` list as a shortlist for a human, never as a diff to
apply.

**`committed_only` separates into two causes**, and which one applies is
decided by checking the HAR for the committed action rather than
assumed. Either the action never fired while capturing — the common
case, and nothing to fix in the pipeline — or it fired and was still not
produced, which means its intent was expressed outside the URL and
`action_patterns.json` could not see it (see [Data-Driven Extension
Points](#data-driven-extension-points)). A third, narrower case is a
committed endpoint no capture can yield: `sagemcom/f3896lg-zg` declares
its logout as `/rest/v1/user/{auth:user_id}/token/{auth:token}`, and the
generator has no template vocabulary to produce placeholders with.

**Ambiguity resolution.** The regression has no LLM, so it plays that
part from the committed config (`regression/ambiguities.py`): before
`generate_config`, each ambiguity resolves to the committed value at its
path, taken only from among the tool's candidates. A committed value the
tool never offered fails the HAR at `resolve_ambiguities`, because intake
would have handed the LLM evidence that cannot reach the answer. A path
the committed config leaves unset resolves to an explicit none. A
`parser.<section>.<key>` path reads the committed `parser.yaml`, and its
unoffered value is still applied: key candidates come from other modems,
so a meaning none of them declares is a legitimate new one, not a
failure to surface evidence
([ONBOARDING_SPEC.md § Ambiguities](ONBOARDING_SPEC.md#ambiguities-resolve-then-proceed)).
An `actions.` path's unoffered value is applied too: a capture without
the action is normal (ONBOARDING_SPEC Phase 4). An HTTP action's
`actions.<kind>.endpoint` is the exception: an endpoint carries no body,
so it resolves only to a candidate with a stored request, and otherwise
to an explicit none. Either way the gap is graded and the run continues.
Each ambiguity is graded:

| Grade | Meaning |
|-------|---------|
| `match` | The committed value was the only candidate, or none was declared and none offered |
| `partial` | The committed value was surfaced among several candidates |
| `pipeline_only` | The committed config declares none; the tool offered candidates |
| `committed_only` | The committed value was not among the candidates (the HAR fails, except on a `parser.` or `actions.` path) |

A resolved action is graded with the detected ones, built by
`generate_config`'s own resolution steps, so a JSON-RPC restart or an
HTTP endpoint candidate the resolution picked is graded like an observed
one.

**Auth grading** compares the pipeline-generated auth block against the
committed config (`analysis/auth/grading.py`), using the same grade
taxonomy on two items: `strategy` (the detected auth strategy — the
headline capability) and `fields` (everything else in the block —
endpoints, field names, cookie names, nested success criteria). Fields
are only graded when the strategy matches; comparing field layouts of
two different strategies is meaningless. Unlike actions (graded from
analysis output), auth is graded from the generated config, so it
requires generation to succeed.

**Auth strategy mismatches that are correct by design.** A `strategy:
mismatch` normally means one side is wrong, but three standing lines are
none of them a catalog error. They are reported, never suppressed — the
report states what the pipeline can do, and hiding a known limit would
make it read as capability. Two causes:

| Cause | Modems |
|-------|--------|
| **Capture carries no evidence.** The committed strategy is right about the hardware; the HAR cannot show it | `netgear/c7000v2`, `technicolor/tc4400` — committed `basic`, but zero 401 challenges and zero `Authorization` headers |
| **Credential shape the detector cannot name.** The login posts `arguments=<base64 of user:pass>`; the credential test is field-name based, so a generic `arguments` parameter reads as carrying no credentials | `arris/sb6190` (b64 variant) |

None of these is a catalog defect, and no entry above should be changed to
make a line turn green. The two `basic` lines have no evidence in the
capture at all, and their correct outcome is a gap report asking for a
clean recapture.

**Auth fixture audit** runs at the end of every sweep. For each form-auth
modem with `login_page` configured, it verifies that the committed HAR
fixture contains a usable login page response. Issues are printed as
advisory — they indicate catalog gaps to investigate, not CI failures.
Hardware is required to confirm whether a fixture gap actually causes a
runtime problem.

**Trend tracking** is the scorecard (`--scorecard`), a timestamped,
commit-stamped JSON snapshot of fleet accuracy and per-modem grades.
CI uploads it as an artifact every run, so accuracy over time is read
from the scorecard history rather than a committed baseline. Adding a
modem needs no index or baseline update — discovery walks the catalog
tree and the new HAR is included automatically on the next run.

**Comparing two runs.** `--compare <card>` prints which captures moved
since an earlier scorecard (`regression/compare.py`): accuracy, status,
and every grade dimension the card holds, worst regression first, then
captures that entered or left. Captures are keyed by `modem:har_file`, so
a renamed capture shows as one `LEFT` plus one `ENTERED`. It is report
only and never changes the exit code; it prints to the console and, in
CI, to the job summary. Save a card, change the
pipeline, and compare (CI's card is the `intake-pipeline-scorecard`
artifact, written as `intake-pipeline-scorecard.json`):

```bash
python packages/cable_modem_monitor_catalog_tools/scripts/intake_pipeline_regression.py --scorecard intake-pipeline-scorecard.json
python packages/cable_modem_monitor_catalog_tools/scripts/intake_pipeline_regression.py --compare intake-pipeline-scorecard.json
```

**In CI**, the accuracy step compares against the card of the previous
successful `tests.yml` run on the same branch (else on `main`) and shows
the movement in the run's job summary. With no such card (a first run,
or an artifact past its 90-day retention) it skips the comparison, and a
failed download never fails the job.

The card records its commit and timestamp but not the scoring
definition. A comparison across a change to how the score is computed
reports that change as per-capture movement; check `git log` between
the two commits before reading it as intake progress.

The reusable machinery (scorecard building and comparison, result
classification) lives in the unit-tested
`solentlabs/cable_modem_monitor_catalog_tools/regression/` package and
is generic over grade dimensions; the script supplies discovery,
pipeline stages, and printing. The shared grade taxonomy is
`solentlabs/cable_modem_monitor_catalog_tools/grading.py`.

---

## Detection Headers

The pipeline writes each entry's `detection.http_headers`
([MODEM_YAML_SPEC.md § Detection](../../cable_modem_monitor_core/docs/MODEM_YAML_SPEC.md#detection))
from the entry's own HARs: the `Server` products of the landing replies
(§ Detection Accuracy) across all its directories and variants. The
regression recomputes every entry and fails when a committed value
differs, the same way the catalog README fails when stale.
`scripts/update_detection_headers.py` writes the blocks, and `--check`
lists the stale ones.

## Detection Accuracy

`intake_pipeline_regression.py` scores auto-detect
([DETECTION_SPEC.md](../../cable_modem_monitor_core/docs/DETECTION_SPEC.md))
against the committed HARs. Each HAR's landing reply, the recorded
`GET /` followed through recorded redirects, goes through
`detection.match_page()` and `detection.read_reply()`, and
`detection.narrow()` runs on both with the summaries `list_modems()`
returns. The result is graded against the entry the HAR belongs to. The
names, signals and servers come from catalog configuration, so no HAR
teaches the matcher about itself, except `detection.http_headers`, which the
pipeline derives from the entry's other HARs. Redirects are followed up
to five hops, pairing each target with a recorded `GET` of that exact
URL; a target the HAR never requested ends the chain at the redirect
response.

When `detection.info_path()` returns a path
([DETECTION_SPEC.md § Info page](../../cable_modem_monitor_core/docs/DETECTION_SPEC.md#info-page)),
the info page is the HAR's recorded `GET` of that path on the scheme and
host of the final landing response, sent without a `Cookie` header, since a request made after login
does not show what a credential-free one returns. A HAR with no such
request is graded on the landing reply alone. The report prints how many
HARs called for an info page, how many recorded it credential-free, and
how many of those named their own entry, then one line per HAR with the
path and the entries the page named.

### Entry outcomes

Graded per HAR, for the entry the HAR belongs to:

| Outcome | Meaning |
|---------|---------|
| `MATCHED` | The entry is tier 1: the page names it or one of its signals is found |
| `RANKED` | The entry is tier 2 |
| `UNRANKED` | The entry is tier 3; nothing in the reply matched what its config declares |
| `LOST` | The contradiction rule removed the entry |
| `NOT_TESTABLE` | The HAR holds no `GET /` |

`LOST` breaks the invariant and fails the regression. Each `UNRANKED` is
listed with the signals its config declares beside what the reply
carried, so a missing signal can be told from a page that holds none. An
`UNRANKED` entry is still a candidate. The report prints the mean
candidate count per HAR, the tier-1 count, and how many HARs were
captured on a `default_host` address, which is how many the sweep would
have reached.

A HAR with no `GET /` has no landing reply, so its entry is graded
`NOT_TESTABLE`; its config still supplies signals at runtime.

### Standing

Graded per HAR: where Core's ranking puts the HAR's own entry among the
candidates, which is what any front end presents. Evidence groups follow
[DETECTION_SPEC.md § Narrowing](../../cable_modem_monitor_core/docs/DETECTION_SPEC.md#narrowing):
tier 1 named, tier 1 by signal, tier 2, tier 3. Order within a group is
catalog order, not evidence, so entries in one group are tied.

| Standing | Meaning |
|----------|---------|
| `SINGLED_OUT` | The entry is in tier 1, and no other entry is in its group or a stronger one |
| `TIED` | The entry is in tier 1, no entry is in a stronger group, and others share its group |
| `OUTRANKED` | Another entry is in a stronger group: the evidence points past the real modem |
| `NO_TIER_1` | No entry is in tier 1: the reply holds no evidence strong enough to suggest a modem |
| `LOST` | The contradiction rule removed the entry |
| `NOT_TESTABLE` | The HAR holds no `GET /` |

The report prints the count of each standing, then one line per HAR: the
standing, the entry's group, the entries tied with it and the entries
ahead of it. Like intake accuracy, standing is measured for progress and
never fails the regression: in CI the job summary heads with each
standing's count and lists every HAR not `SINGLED_OUT`, and `--compare`
(see **Comparing two runs** above) prints each standing's count in both
cards and each HAR whose standing changed. A card written before
standings existed skips that part of the comparison.

### Name outcomes

Graded per HAR, as evidence of what a landing page carries:

| Outcome | Meaning |
|---------|---------|
| `EXACT` | The entry is among the page's `models` |
| `MAKER_ONLY` | The entry is not in `models`, and a `buckets` name is its manufacturer or one of its brands |
| `NO_HIT` | The page names nothing in the catalog, including a landing response with no page text |
| `WRONG` | The page names something and none of it is the entry's |
| `NOT_TESTABLE` | The HAR holds no `GET /` |

Names order candidates and never remove one, so `WRONG` and `NO_HIT`
do not threaten the invariant. Each `WRONG` is still listed by modem with
the names it matched, and each `NO_HIT` with its observation.

### Marker accuracy

Beyond page text, a device's landing response shows markers the matcher
does not read ([DETECTION_SPEC.md § Observation](../../cable_modem_monitor_core/docs/DETECTION_SPEC.md#observation)):
scheme, `Server` product (the text before `/`), whether `WWW-Authenticate`
is sent, and whether the page has a password field. A marker may remove an
entry only when the catalog shows that entry cannot present the observed
value, so the report scores each marker on its own, per HAR:

- **Known values.** The values the marker takes across every other
  landing response of the HAR's entry, in all its directories and
  variants. An entry with no landing capture has none.
- **Narrowing.** The entries whose known values include the HAR's
  value, plus every entry with no known values. A modem with no capture
  is never removed.
- **Wrongly removed.** The HAR's own entry has known values from other
  captures and the HAR's value is not among them. An entry with a single
  landing capture is not scored.

The report prints, for each marker, the HARs scored, the count wrongly
removed with each one listed, and the narrowing per HAR. The scorecard
records both numbers per HAR and marker, so the trend shows movement as
captures are added or restored.

A marker may remove entries at runtime only while the report shows none
wrongly removed across the fleet. Every other marker may order the
candidates and removes none. No marker is used at runtime today.

## Catalog Field Sweep

`scripts/catalog_field_sweep.py` reads every committed entry's HAR for
keys that resolve to a registry field, and reports the ones that
entry's own `parser.yaml` and golden file never populate. Like the
regression above it is a **report, not a gate**, and nothing it finds
is wired automatically — each hit is a candidate a human decides on.

```bash
python packages/cable_modem_monitor_catalog_tools/scripts/catalog_field_sweep.py
python packages/cable_modem_monitor_catalog_tools/scripts/catalog_field_sweep.py --modem arris/sb8200
python packages/cable_modem_monitor_catalog_tools/scripts/catalog_field_sweep.py --json
```

**System info coverage.** The text report ends with each system_info
field and the number of entries whose golden populates it, most first.
It is the count
[SYSTEM_INFO_SPEC.md § System Info Field Tiers](../../cable_modem_monitor_core/docs/SYSTEM_INFO_SPEC.md#system-info-field-tiers)
weighs when a field may earn a dedicated sensor ("multiple modems
expose it"). The golden is what the entry emits, so a computed,
aggregated or post-processor field counts.

**Against unread resources.** That report is endpoint-granular, has no
registry knowledge, and runs at intake on a HAR with no committed
config yet. It cannot see an endpoint that is read but read
incompletely: the SB8200's `/cmconnectionstatus.html` is a parser
resource, so it is never unread, and its `Boot State` row goes unmapped
in silence. This sweep is field-granular, registry-aware, and runs over
the already-committed catalog.

**Against the intake regression.** That compares a *generated* config
against the committed one — pipeline capability. This compares a
*capture* against the committed config — catalog coverage. A field the
generator misses but the committed config already has belongs to the
regression, not here.

**What counts as extracted** is the committed `parser.yaml` plus the
committed golden. A field reaches the output without a `field:` line
through `channel_type: {fixed: …}`, `fixed_fields`, the XML
`lock_status: {all_of: […]}` derivation, an `aggregate:` total, or a
`parser.py` post-processor. Reading the golden alongside the config
covers the last of those, which no static read of the YAML can see.

**Scope.** Only fields with a canonical home surface, and the
vocabulary is the shipped alias maps (`field_registry.json`,
`mapping.system_info`, `mapping.service_flows`). Serial numbers, MAC
addresses, boot filenames, event logs and MTA lines have no registry
field — they are new-schema questions gated by
[ARCHITECTURE_DECISIONS.md § Core Schema Model](../../cable_modem_monitor_core/docs/ARCHITECTURE_DECISIONS.md),
and several are PII-adjacent. Byte counters resolve in the alias maps
but are never mapped
([ARCHITECTURE_DECISIONS.md § Byte counters are expressible, not mapped](../../cable_modem_monitor_core/docs/ARCHITECTURE_DECISIONS.md#byte-counters-are-expressible-not-mapped)),
so they are not reported. Keys are printed, never values, for the
same reason as unread resources.

**Known blind spots**, all consequences of reading names off the wire:

| Blind spot | Why |
|------------|-----|
| HNAP and JS-embedded modems | Channel fields arrive positionally inside a delimited string; there are no keys to read |
| Direction | A channel key carries no direction, so a field counts as extracted when *either* downstream or upstream populates it |
| Unregistered spellings | A firmware key no alias map lists resolves to nothing, so the field it carries cannot be named |

The reusable logic lives in the unit-tested
`solentlabs/cable_modem_monitor_catalog_tools/analysis/field_sweep.py`;
the script supplies discovery and printing.

---

## Further Reading

- [ONBOARDING_SPEC.md](ONBOARDING_SPEC.md) — full tool contracts, decision tree (7 phases), validation rules, worked examples, error handling
- [MODEM_REQUEST.md](../../../docs/MODEM_REQUEST.md) — contributor guide for submitting HAR captures
- [MODEM_YAML_SPEC.md](../../cable_modem_monitor_core/docs/MODEM_YAML_SPEC.md) — modem config schema and transport constraints
- [PARSING_SPEC.md](../../cable_modem_monitor_core/docs/PARSING_SPEC.md) — parser config schema
