# Modem Intake Workflow

Onboard a new cable modem from a HAR capture to a tested catalog entry.
If the modem uses patterns Core already knows, onboarding is fully
automated. If the modem uses something new, the pipeline stops with
a clear report of what Core needs to support.

> **The HAR capture is the only authoritative input.** Every config
> decision traces to wire evidence in the capture. Without a complete
> HAR — including the authentication flow — the pipeline cannot run
> and a parser cannot be built. Recapture is always the answer to a
> bad HAR; there is no workaround.

<!-- -->

> **Authoritative spec:** [ONBOARDING_SPEC.md](ONBOARDING_SPEC.md)
> covers tool contracts, decision trees, validation rules, worked examples,
> and error handling in full detail. This document is the runnable workflow.

## Audience

This walkthrough is for anyone with a HAR capture who wants to produce
a draft catalog entry — whether that's the modem owner working on their
own hardware, or a contributor helping triage someone else's submission.

The pipeline tooling is plain Python, but the judgment work — format
detection on ambiguous HTML, metadata enrichment, test failure
diagnosis, modem config shaping — realistically benefits from an AI
assistant. This project itself was built with [Claude Code](https://claude.com/claude-code).
If you have access to a similar AI tool, treat it as the expected
helper for the judgment steps; if not, expect those steps to take
more reading and iteration against the specs.

> Throughout this doc: when you're triaging someone else's HAR, anything
> that asks "you" to confirm a value routes back to the original filer.
> When you're working on your own modem, you confirm with yourself.

## Prerequisites

- Repo cloned and the dev environment working (`make validate` green).
  See [docs/setup/GETTING_STARTED.md](../../../docs/setup/GETTING_STARTED.md)
  for one-time setup. Standard setup installs Core, Catalog, and
  catalog_tools together in editable mode.
- A `.sanitized.har` file. Capture is done with
  [solentlabs/har-capture](https://github.com/solentlabs/har-capture),
  this project's own tool — which means it's editable when a modem
  needs special handling (pre-flight headers, custom URL filters,
  non-standard auth flows). PRs to extend `har-capture` itself are
  welcome. For the standard capture walkthrough, see
  [docs/MODEM_REQUEST.md](../../../docs/MODEM_REQUEST.md). If a HAR
  has cookies on the first request and no auth flow, recapture in
  incognito/private browsing — the pipeline will reject it.

## HAR Captures Are Immutable Evidence

A HAR represents actual hardware we do not own or control. Never
edit one — not to fix malformed HTML, normalize endpoints, or tidy
payloads. Broken markup in a capture is firmware behavior the parser
must handle, not noise to clean: correcting bad tags in a HAR once
caused a modem that really returns bad tags to be processed
incorrectly. The only sanctioned transformation is PII value
sanitization at intake, which replaces values and never structure,
with one declared exception below.

### Hand-applied sanitization

Scrub with har-capture, then check the result by hand. The fixture
gate fails when a JSON or script key, XML element, HTML table cell or
`name=value` pair labelled as a serial holds a value rather than a
placeholder, base64 bodies included; other serials are the hand
check's to find. When the check finds a value that must be sanitized
by hand:

- Substitute `[REDACTED]` for the value. Substitution only — never
  delete an entry, a header, or a field.
- Declare the substitution in the modem's `modem.yaml` `notes:`: what
  was replaced, and with what.

Precedent: the Sagemcom F3896LG-ZG session token in a logout URL
path, declared in that modem's notes.

The one exception is a whole entry whose private data is spread through
its body (a household's telephone numbers, a LAN client table) and that
no parser reads: leave it out of the fixture rather than substituting
through it. `log.comment` lists every omitted entry by index and path,
and the notes say why. Precedent: the Technicolor CGA6444VF #120
session, less 9 such entries.

#### When the value's shape is the evidence

`[REDACTED]` destroys shape. Where the fixture exists to document a
wire format — a bare-base64 credential, a fixed-width token — replacing
the value with a differently-shaped string erases the very thing the
capture was taken to prove, and any later analyzer re-run infers the
wrong auth strategy from it.

In that case substitute a **format-preserving placeholder** whose
decoded or literal content is an obvious non-secret:

- base64 basic-auth → `YWRtaW46c2FuaXRpemVk` (`admin:sanitized`)
- fixed-width hex token → same width, `sanitized`-derived digest
- HNAP login values (`Challenge`, `PublicKey`, each `HNAP_AUTH`
  hash) → same width, `sanitized`-derived digest. Left as captured,
  these values let anyone test password guesses against the login
  offline.

The placeholder must still be declared in `modem.yaml` `notes:` like any
other substitution. A placeholder that decodes to a credential pair
also needs its non-secret half in
`scripts/data/pii_safe_values.json` under `safe_credential_placeholders`
with provenance. The gate allowlists the *decoded* placeholder, not the
encoded blob, so a real credential for the same username is still
flagged.

Precedent: the Arris SB8200 `modem-cookie.har` login credential.

#### When the gate mistakes an endpoint name for a token

The fixture gate flags a URL path segment or query value of 16 or more
characters with a digit as a possible secret. A firmware endpoint name
or build stamp of that shape is not substituted, since that would
falsify the request. Add it to `scripts/data/pii_safe_values.json`
under `safe_url_segments`, with provenance naming the capture and what
the value is. Matching is exact, so a token containing the name is
still flagged.

Precedents: the Technicolor CGA6444VF Wi-Fi client lists
`AssociatedDevices24` and `AssociatedDevices5`; the CommScope G54 LuCI
build stamps (`?v=git-25.057.40490-f1ecbd1`).

### Assembled fixtures

Not every fixture is a wire capture. Before har-capture existed,
entries were routinely assembled from user-supplied HTML and
diagnostics (`creator` values like `fixtures_to_har (synthetic)`,
`synthetic`, and `composite (fixture + har-capture)` across the
fleet record this). The practice is legitimate; this section
codifies the rules it must follow.

An assembled fixture is not an edited capture — it is a new artifact
that must declare itself:

- `log.creator.name` identifies the fixture as assembled (the fleet
  convention: synthetic fixtures self-identify in `creator`). The
  audit's Capture label follows the weakest part: a composite reads
  `hybrid` only when `creator` says `hybrid`, `synthetic` when it says
  `synthetic` (a synthetic base or a hand-built entry), and
  `reconstructed` otherwise.
- `log.comment` in the HAR states how it was assembled, names the
  sources and the evidence issue, and lists everything not observed
  on the target unit.
- The `modem.yaml` `notes:` block repeats the provenance and says the
  fixture is replaced when a real full-session capture arrives.
- The assembly is only valid when it round-trips: run the parser over
  the assembled HAR and diff the output against the evidence — zero
  mismatches required.
- **Request bodies come from the evidence, never from what Core sends.**
  A body written to match the client turns the fixture into a mirror:
  the replay passes because Core agrees with itself, and the firmware
  is never consulted. The F3896LG-VMB login carried a `username` key
  copied from Core's own request, and the restart it certified could
  not work on hardware (#82). If the evidence does not show a body,
  leave the entry out rather than inventing one.

**Partial evidence.** Sometimes no full session exists: a contributor
can share diagnostics or page source but not run a capture, a sanitizer
destroyed the response bodies, or only some endpoints were recorded. A
fixture built from what exists is legitimate — it is what makes the
entry testable — but no capture tool produced it, so it has no
`log.creator`. The audit renders these as `generated`.

Declaration rules still apply: name the sources, list what was not
observed, round-trip the parser against the evidence. Never retro-label
by editing the HAR, since real captured bytes may be mixed in. A
full-session capture replaces the fixture whenever one arrives.

Six further forms are distinguished by evidence basis and status:

**Reconstruction (sibling template).** When no HAR exists but a
sibling model's live parse output proves structural compatibility (a
diagnostics capture showing the sibling's parser fully extracting
channels on the new hardware), the sibling's HAR is the structural
template and every parsed value is substituted with the real values
observed in the diagnostics. `log.comment` lists every unobserved
template-filler field (e.g. lock status, symbol rates); the
round-trip diffs against the diagnostics. Because the structure was
never observed on the target hardware, the entry ships as
`status: awaiting_verification`, never `confirmed`. First use:
Technicolor XB8 (CGM4981COM), issue #101, reconstructed from the XB7
fixture plus a v3.12.0 diagnostics capture.

When even that diagnostics evidence is missing — the target's own
capture proves auth and firmware family but its data pages were never
observed (an unprovisioned bench unit) — a sibling's data-page body
may be transplanted into the target's real session with no value
substitution, since no target values exist to substitute. The
round-trip diffs against the sibling's golden and must match except
for fields read from pages the target really served. The transplant
simulates a provisioned unit and certifies nothing about the target's
data pages; the entry ships `awaiting_verification` and a
post-provisioning capture replaces the transplanted body and the
golden. First use: Netgear CM2500, issue #189 — maintainer bench
session as base, CM3000 DocsisStatus.htm body as template.

**Hybrid (same device, maintainer-declared).** When the evidence for
one physical device is spread across multiple real captures — a later
capture covers an action the first never sent, or a sanitizer bug
destroyed one capture's data responses — one capture is the template
and the entries it lacks are transplanted whole from the others. Each
transplanted entry keeps its own `startedDateTime` and `pageref`, and
its source page is added to `log.pages`. `log.creator` names the
fixture a hybrid composite (`composite (hybrid of two same-device
captures)`). Every byte comes from a referenced capture;
nothing is fabricated, and no values are edited beyond the sanctioned
PII value redaction. `log.comment` lists every transplanted entry and
states the same-device and firmware continuity evidence (device
identity fields, byte-identical firmware-served pages and assets, the
evidence issue's history); the round-trip must reproduce the prior
golden exactly, adding only fields the newly covered pages enable.
Because every byte is a real observation of the specific unit, the
entry keeps its status — it continues to rest on its own verification
evidence. Uses: Sercomm DM1000, issue #92 (the 2026-07-21 session,
with the login, version and CM status pages from the 2026-01-05
capture); Ubee EVW32C-0N, issue #221 (the 2026-10-01 session, with the
reboot request from the 2026-10-02 capture); Compal CH7465MT, PR #129
(the normal-logout session, with the restart from the same day's reboot
capture); Arris SBG7400AC2 and Netgear C3700 (maintainer bench
captures).

**Synthetic base with an observed action.** When the existing fixture
is synthetic and a later real capture of the same model, but not
provably the same unit, supplies an action the base lacks (usually
restart), the captured entries are transplanted whole into the
synthetic fixture as in a hybrid. Each keeps its own `startedDateTime`
and `pageref`, its source page is added to `log.pages`, and nothing is
edited beyond the sanctioned PII redaction. `log.creator` names both
parts (`composite (synthetic + har-capture)`). The synthetic base sets
the label, so the audit reads `synthetic`, never `hybrid`. `log.comment`
lists every transplanted entry with its index in the source capture,
states the evidence linking the two (matching firmware version and
device flags) and says that physical-device continuity was not
established; the `modem.yaml` `notes:` block repeats this. The
transplanted entries certify the observed request only; the synthetic
entries certify nothing new. A full-session capture replaces the whole
fixture. First use: Arris TG3442DE, issue #86 (restart from PR #234).

**Sibling transplant (action the target's capture lacks).** When a
real full-session capture of the target never sent an action (usually
restart) and a same-family sibling's real capture did, the sibling's
request entries may be transplanted whole into the target's capture,
with no value edits beyond the sanctioned PII redaction. The target's
own captured page source must carry the same form (action path, field
names, default values); without that match, leave the action out.
`log.comment` lists every transplanted entry, names the sibling and
its evidence issue, states that the entries were not observed on the
target, and cites the matching form. The `modem.yaml` `notes:` block
repeats this and says a capture of the action on the target replaces
the transplant. `log.creator` names the fixture a composite without the
word `hybrid`, so the audit reads `reconstructed`. The entry stays
`awaiting_verification`: the transplant certifies the request shape,
not that the action works on the target.

**Real session with a hand-built login.** When a real full session
lacks its login request (the browser was already logged in, or the
capture tool missed it) and replay needs one, a hand-built login entry
may be carried in from the prior fixture. Its credential field names
must match the session's observed login page. The entry is not
evidence: it lets replay reach the session's pages and certifies
nothing about the login request. `log.creator` names the fixture a
composite with a `synthetic` login entry, so the audit reads
`synthetic`. `log.comment` gives the entry's index, says it was not
observed on this unit, and lists where it differs from the session
(host, path, fields); the `modem.yaml` `notes:` block repeats this. A
capture that includes the login replaces it. Uses: Arris CM3500B
(issue #73) and CommScope G54 (issue #72).

**Real session with another unit's data entry.** When a real full
session never sent the data call the parser reads, and a capture of the
same model from another unit did, that unit's data entry may be
transplanted whole into the session, with no edits beyond the
sanctioned PII redaction. It keeps its own `startedDateTime` and
`pageref`, and its source page is added to `log.pages`. `log.creator`
names the fixture a composite without `hybrid` or `synthetic`, so the
audit reads `reconstructed`. `log.comment` names both sources and lists
where the entry differs from the session (unit, date, headers); the
`modem.yaml` `notes:` block repeats this. A capture of the unit's own
data call replaces the entry. Use: Motorola MB8611 (issue #60 session,
issue #4 data entry).

## Inputs

You provide one of:

- A HAR file path (local) — most common when you're working on your own modem.
- A GitHub issue number with an attached HAR — when triaging a submission.
- A modem manufacturer + model name — looks up an existing HAR in the catalog (useful for re-running the pipeline on a known-good HAR, e.g. after a Core change).
- A follow-up capture for an entry already in the catalog, supplying what the first lacked (usually a restart). Analyze it alone, then fold the entries it adds into the existing fixture so the golden still round-trips. The existing fixture picks the [assembled form](#assembled-fixtures): a real capture of the same unit makes a hybrid; a synthetic fixture makes a synthetic base with an observed action.

## Pipeline Flow

```text
validate_har -> scan_fleet -> analyze_har(fleet) -> [check for gaps]
    -> enrich_metadata -> generate_config(fleet) -> generate_golden_file
    -> write_modem_package -> run_tests -> [fix failures] -> show changes
```

Two outcomes:

- **Clean pipeline (no gaps):** produces catalog files
- **Gaps detected:** reports what Core doesn't support and stops

## Step 1: Obtain HAR

If you have a local file (your own capture, or one downloaded from an
issue), use the path directly.

If you're triaging a submitted issue:

```bash
gh issue view <number> --json body,comments
```

Extract the HAR attachment URL from the body and download it to a temp
directory.

## Step 2: Validate HAR

```python
from solentlabs.cable_modem_monitor_catalog_tools.validate_har import validate_har
result = validate_har(har_path)
```

If `result.valid is False`: stop and address the issues before going
further. Validation catches structural problems and missing auth flows
early — there is no point scanning the fleet or running analysis on a
bad HAR. Common fix: HAR was captured against an existing session
(post-auth). Recapture with the login performed inside the capture —
har-capture's own chromium window starts with no session.

## Step 3: Scan Fleet Patterns

```python
from solentlabs.cable_modem_monitor_catalog import CATALOG_PATH
from solentlabs.cable_modem_monitor_catalog_tools.fleet_scanner import scan_fleet

fleet = scan_fleet(CATALOG_PATH)
```

Fleet patterns augment Core's baseline detection with proven patterns
from existing modems (selector directions, system_info labels, aggregate
fields). Pass `fleet` to both `analyze_har` and `generate_config`.

## Step 4: Analyze HAR

```python
from solentlabs.cable_modem_monitor_catalog_tools.analyze_har import analyze_har
result = analyze_har(har_path, fleet=fleet)
analysis = result.to_dict()
```

Check five outputs:

1. **`hard_stops`** — if non-empty, report and stop
2. **`warnings`** — note for later, don't stop
3. **`core_gaps`** — if present, report and stop (Step 5)
4. **`ambiguities`** — resolve each before Step 7
5. **`timing`** — when `suggested_timeout` exceeds `default_timeout`, the
   capture shows a polled response too slow for the default; `enrich_metadata`
   sets `timeout` from it. Confirm the value fits the modem before Step 7

**Stacked info cells.** Some pages list `Label: value` lines in one cell,
each ending in `<BR>`. Analysis reads each line as a pair, and a line
whose label the vocabulary does not know is dropped without a warning.
Open the info page, compare its lines with the generated `system_info`,
and add a missing field as `css: td` with a `pattern` like
`Hardware Version:\s*([^<\n]+)`; the SB6141, CM820B and TM1602A entries
are examples. Check what a label holds, not what it is called: the
SB6141 `Firmware Name` line carries the software version.

Resolve every unregistered-field warning before Step 7: keep the field
as modem-specific (the Tier 3 graduation path in FIELD_REGISTRY), or
map its source to a known field.

Each ambiguity is a judgment the capture supports and the tool does not
make: a dotted config path and candidates, each with the evidence that
shows it (ONBOARDING_SPEC § Ambiguities). Read the evidence and set
`resolution` to `{value}`, or to `{value: null, reason}` for an explicit
none, then show the user each resolution with its evidence to confirm.
A `blocking` one left unresolved makes `generate_config` refuse; a
non-blocking one left unresolved omits its field. A pre-filled
`{value, source: fleet}` came from confirmed catalog entries and is
still reviewed. A `parser.<section>.<key>` path asks which field a
channel key means, where catalog entries disagree; its value is a field
name ([ONBOARDING_SPEC § Ambiguities](ONBOARDING_SPEC.md#ambiguities-resolve-then-proceed)).

Report what was detected:

- Transport: `{analysis["transport"]}`
- Auth: `{analysis["auth"]["strategy"]}`;
  empty when `auth.strategy` is an ambiguity, with each candidate's fields
  in `analysis["auth"]["candidates"]`
- Actions: logout={observed/source_inferred/candidates/none}, restart={observed/source_inferred/candidates/none}
  - `observed` — request appeared in HAR traffic (highest confidence)
  - `candidates` — an action-like write went to an endpoint no pattern matches;
    resolve `actions.<kind>.endpoint` from its cited page and body like any
    ambiguity, and the resolution brings that request's action whole. An
    endpoint the capture sent several bodies, or an encoded one, stores no
    request: resolve it to none and ask the contributor for a capture of
    the action alone, never a body chosen from the evidence
  - `source_inferred` — endpoint referenced in captured page source or matches a
    working family-member modem in the catalog (add to config; flag for contributor
    confirmation that the endpoint works and, separately, whether a Cookie header
    appears in the logout request — `requires_session: true/false` is behavioral
    and cannot be inferred from the HAR alone)
  - `none` — not found by either method; request from the contributor before adding config
- Sections: list formats and channel counts

For source_inferred actions found at a `$.ajax({...})` call site, the
method and data params are extracted from the call site itself (see
ONBOARDING_SPEC § Source-Inferred Call-Site Extraction). Params that
resolve — `{cookie:<name>}` directives and string literals — need no
manual work. A warning naming an unresolved param (a value computed in
page script) marks the one remaining judgment step: read the quoted
expression in the page source and resolve the value by hand. Never
invent a value the page source doesn't support; if it can't be traced,
leave the param out and ask the contributor.

Two rules govern this layer:

- **Patterns come from confirmed modems only.** New URL regexes in
  `action_patterns.json` and new call-shape support in the extractor
  are authored from hardware-confirmed modems. Unconfirmed intakes
  consume patterns; they never contribute them. Credential field
  names need no authoring at all: every committed `modem.yaml`
  `password_field` feeds detection automatically (see ONBOARDING_SPEC
  § Phase 2).
- **Every extraction rule must fire on at least one committed fleet
  HAR.** A proposed rule with zero fleet matches is dead weight built
  for a hypothesis — reject it. `make intake-regression` grades
  detected actions against committed modem.yaml files and ratchets
  them against the fleet baseline (see INTAKE_PIPELINE.md § Intake
  Pipeline Regression) — an extractor change must improve grades or
  leave them unchanged.

If any auth warning fired (`form_pbkdf2` always warns, since it rests
on the salt exchange's shape alone), verify the strategy against the
HAR before proceeding. Pull
`analysis["auth"]["fields"]` and cross-check:

| Strategy | Key signal in the HAR |
|----------|-----------------------|
| `form` | Login is a POST with plain form fields. If `login_page` is set, a pre-fetch GET precedes the POST and hidden fields appear in the POST body. Check `encoding` — `base64` if the password is base64-encoded in the POST body, `plain` if it appears verbatim, `packed_base64` when the POST carries one hidden field (`credential_field`) that the login page's script fills with both credentials. |
| `form_nonce` | Auth response body starts with `Url:` (success) or `Error:` (failure) — no HTTP redirect. The POST body contains a short random numeric value alongside credentials; `nonce_field` should match its field name. |
| `form_pbkdf2` | A preliminary request fires before credentials are submitted and the response contains a salt value. `pbkdf2_iterations` and `pbkdf2_key_length` should match values visible in that exchange. |
| `form_sjcl` | The credential POST body is an encrypted SJCL JSON blob, not plain form fields. `encrypt_aad` and `decrypt_aad` should match the AAD strings in the login JS. |
| `bearer` | The JSON login body has a password key whose value is not ciphertext, and a value its response issued (a header such as `X-CSRF-Token`, or a JSON field) comes back on later requests. |
| `json_sjcl` | The JSON login body is ciphertext plus the username, with no password key, built by the login page's SJCL script. The tool reads `pbkdf2_iterations`, `pbkdf2_key_length` and `aad` from the captured scripts; set any it warns are missing from that script. |

When triaging an issue, compare its "Does your modem require login?"
answer with `analysis["auth"]["strategy"]`. The capture is the evidence;
the answer is a hint. If the answer says login is required and the
strategy is `none`, or it says no login and the strategy is anything
else, ask the contributor in the issue before Step 7, stating what each
side shows. Skip the comparison for "Not sure", and do not ask about
"password only" against "username and password".

If the detected strategy or any extracted field looks wrong, correct
`analysis["auth"]` before calling `generate_config` — don't patch the
generated YAML after the fact.

## Step 5: Check for Core Gaps

If `analysis["core_gaps"]` is present, the modem uses a pattern Core
doesn't support yet. **Stop config generation.** Report:

1. What was successfully detected (transport, session, etc.)
2. For each gap:
   - **Category**: what kind of pattern is missing
   - **Summary**: human-readable description
   - **Evidence**: wire data from the HAR
3. Suggest next steps:
   - `unmatched_login`: new login URL pattern needed in `auth_patterns.json`,
     or a new auth strategy needed in Core
   - `auth_unknown`: new auth strategy needed in Core

Format the report so it can be pasted into a GitHub issue for a
development effort. Do NOT try to resolve gaps by patching the
analysis dict.

If no gaps: proceed to Step 6.

## Step 6: Enrich Metadata

```python
from solentlabs.cable_modem_monitor_catalog_tools.enrich_metadata import enrich_metadata
enrich_result = enrich_metadata(analysis, existing_config=None, user_input=user_metadata)
metadata = enrich_result.metadata
```

For each item in `enrich_result.missing`:

- **hardware.chipset**: web search `"{manufacturer} {model} chipset"`
- **hardware.docsis_version**: check if OFDM channels detected (= 3.1), else 3.0.
  With no channel data at all (unprovisioned modem) nothing is inferred —
  research it from manufacturer specs instead.
  Never conclude 4.0 from channel data alone — D4.0 reuses 3.1's OFDM/OFDMA
  channel types (see MODEM_YAML_SPEC § Hardware for the sourced reference);
  `"4.0"` requires a hardware source — chipset or manufacturer specs
- **hardware.release_date**: web search the launch announcement
  (manufacturer press release, ISP rollout coverage). An FCC grant or
  dated manufacturer manual is an acceptable proxy — label it as such
  in `sources.release_date`. Feeds the catalog README timeline;
  entries without it are silently omitted from that rendering.
- **isps**: web search `"{model} compatible ISPs"`
- **default_host**: taken from the HAR (the host most requests went to);
  confirm it is the modem's own address
- **brands**: user-visible box branding. Check firmware brand fields in
  the HAR (e.g. `customer`) and retail listings. Entries become
  manufacturer-dropdown buckets and must carry a source.
- **model_aliases**: alternate user-facing names only — rebadges,
  regional variants, sticker codes, each with a source. Firmware
  `product`/platform codes stay in the HAR as evidence; they never go
  in aliases (this is how the G54 got bad aliases, see #72).

`manufacturer` is stored as the firmware reports it and determines the
catalog directory; box branding that differs goes in `brands`. Full
research guidance: ONBOARDING_SPEC.md § Fields to research.

Confirm any values you can't find rather than guessing.

## Step 7: Generate Config

```python
from solentlabs.cable_modem_monitor_catalog_tools.generate_config import generate_config
result = generate_config(analysis, metadata, fleet=fleet)
```

If `result.validation.valid is False`:

- Read the errors
- Fix the analysis dict or metadata
- Retry

Review the generated YAML before proceeding. It comes out in the
layout [MODEM_YAML_SPEC.md § Layout](../../cable_modem_monitor_core/docs/MODEM_YAML_SPEC.md#layout)
defines; keep that layout through any hand edit, the catalog suite
gates it.

If the model already has variants (other `modem-*.yaml` files, or
sibling directories for the same model), render its setup picker the
way the config flow does: find the model with `list_modems`, pass its
`path` and `sibling_dirs` to `list_variants`, then
`format_variant_labels`. Calling `list_variants` on the directory
directly skips discovery and lists a variant the picker cannot reach.
The new variant must be in the list; read every label as a user would.
Each must name what sets that variant apart:
[ARCHITECTURE_DECISIONS.md § The variant name is the user-facing discriminator](../../cable_modem_monitor_core/docs/ARCHITECTURE_DECISIONS.md#the-variant-name-is-the-user-facing-discriminator).

## Step 8: Generate Golden File + Write Package

```python
from solentlabs.cable_modem_monitor_catalog_tools.generate_golden_file import generate_golden_file
golden = generate_golden_file(str(har_path), result.parser_yaml, transport=analysis["transport"])
```

Report channel counts for sanity check:

- Downstream: N channels, fields: [list]
- Upstream: N channels, fields: [list]
- System info: [list of fields]

If `result.missing_system_info_fields` is non-empty, inspect the HAR for
those fields before proceeding. Search the response bodies for the field
name or a likely label (e.g., "uptime", "Up Time") and add the mapping to
the parser.yaml. A parser that ships without a Tier-1 field will fail
`verify_diagnostics` at confirmation time.

`generate_golden_file` runs the parser coordinator, not the
orchestrator, so its output omits every orchestrator-derived field —
`rate_corrected` / `rate_uncorrected`, signal classification, status
derivation. Use it for the channel-count and field sanity check above.
The committed golden comes from the orchestrated replay in Step 9,
which is what CI compares against.

Then write the catalog package:

```python
from solentlabs.cable_modem_monitor_catalog_tools.write_modem_package import write_modem_package
write_result = write_modem_package(output_dir, ...)
```

See [ONBOARDING_SPEC.md](ONBOARDING_SPEC.md) for the full
`write_modem_package` signature. A non-empty `errors` means nothing was
written: read it, fix the config or recapture. `warnings` list declared
action URLs the capture never requests; note them in the PR.

The generator quotes strings with single quotes where prettier writes
double quotes, and prettier keeps single quotes around strings that
contain double quotes. The pre-commit prettier hook rewrites the new
YAML files and fails the first commit. Run
`pre-commit run prettier --files <new yaml files>` first and review the
diff.

## Step 9: Run Tests

The authoritative check is the catalog suite — it replays the HAR
through the full orchestrator, which is what CI runs:

```bash
.venv/bin/python -m pytest packages/cable_modem_monitor_catalog/tests/ \
  --no-header -q -k "<model>"
```

On a golden mismatch the replay writes `modem.actual.json` next to the
HAR. Once the diff is what you intend, promote it to
`modem.expected.json` and re-run.

`catalog_tools.run_tests(modem_dir)` runs the same orchestrated replay
and returns the result as a structured diff.

If tests fail, diagnose from the structured diff:

- **Auth failure**: check modem.yaml auth fields against HAR login flow
- **404 on resource**: check parser.yaml resource paths vs HAR URLs
- **Empty channels**: check column indices/field offsets
- **Golden mismatch**: compare field-by-field diff

Fix the config, re-run. Loop until green.

The new modem is picked up automatically — discovery walks the catalog
tree, so there is no index or baseline to update. `make
intake-regression` simply includes it in the accuracy report on the
next run.

## Step 10: Regenerate Catalog README

Run the generator to keep the catalog index current:

```bash
.venv/bin/python packages/cable_modem_monitor_catalog/scripts/generate_catalog_index.py
```

Stage `README.md` and `CATALOG_AUDIT.md` alongside the catalog files —
CI gates on README freshness and a stale README will fail the PR.

## Step 11: Show Changes

Run `git status` to see all files created or modified, and
`git diff --stat` for a summary. Do NOT commit or push automatically —
staging and commits are yours to make.

## Step 12: Open a Pull Request

Once tests are green and the diff looks right:

1. Create a branch, stage the new catalog files and commit. The
   message must pass commitlint: a `type(scope):` header such as
   `feat(catalog): add {manufacturer} {model}`, and body lines wrapped
   at 100 characters (see
   [CONTRIBUTING.md § Commit Message Format](../../../CONTRIBUTING.md#commit-message-format)).
   Run `make commit-lint` after committing; before the first commit it
   has nothing to check and passes.
2. Open a PR against `main` (or the active release branch). Reference
   the originating issue with `Related to #N` — never `Fixes #N`
   (see [CONTRIBUTING.md § Issue Closing Policy](../../../CONTRIBUTING.md#issue-closing-policy)).
3. Include in the PR description: the verdict from the HAR audit (if
   you ran one), channel counts from Step 8, and any unresolved
   warnings from `analyze_har`.

A maintainer reviews and merges. The modem lands in the catalog with
`status: awaiting_verification`. The Confirmation Phase below closes
the loop once a contributor reports the parser working on real
hardware.

## Confirmation Phase

After the catalog entry ships in a release, the contributor who filed
the original request (or any user with matching hardware) eventually
reports back from a real install. When their diagnostics show the
parser working, the maintainer captures that evidence as a
`*.verified.json` fixture and flips the `modem.yaml` status to
`confirmed`. This phase is maintainer-side; the contributor's only
job is to share their HA diagnostics download.

### Step 13: Receive Hardware Confirmation

Trigger: the originating issue gets a comment with a config-entry
diagnostics JSON attached and a positive report (channels populated,
no errors, "it works").

Open the diagnostics JSON and sanity-check:

- `data.modem_data.error` is empty
- `data.data_coordinator.last_update_success` is `true`
- `data.downstream_channels` and `data.upstream_channels` have the
  expected counts and locked entries with full fields (frequency,
  power, snr, corrected/uncorrected where applicable)
- `data.system_info` populated (docsis_status, system_uptime,
  hardware_version, software_version), plus total_corrected and
  total_uncorrected when `parser.yaml` declares them under `aggregate:`
- `data.config_entry.variant` matches the variant the contributor
  used (relevant for multi-variant modems — see Gotchas)

If anything is missing or wrong, treat it as another iteration: ask
clarifying questions, ship a patch alpha, and wait for fresh
diagnostics. Do NOT confirm partial wins.

### Step 14: Build verified.json

The verified.json is a faithful copy of the diagnostics `data`
section, with integration-side noise stripped and provenance metadata
prepended. It is **not** a curated subset — keep all modem-side data
verbatim so future schema work can diff against real hardware output.

Drop the HA wrapper (`home_assistant`, `custom_components`,
`integration_manifest`, `setup_times`, `issues`) and keep only `data`.
Strip these keys from `data`:

- `_solentlabs`
- `_review_before_sharing`
- `recent_logs`
- `last_error`

Prepend at the top of the resulting object:

```json
{
  "verified_at": "YYYY-MM-DD",
  "version": "<release tag, e.g. 3.14.0-beta.1>",
  ...
}
```

Render channel arrays compact — one channel object per line:

```json
"downstream_channels": [
  {"lock_status": "locked", "channel_type": "qam", "channel_id": 17, ...},
  {"lock_status": "locked", "channel_type": "qam", "channel_id": 18, ...},
  ...
]
```

This is the convention used by the majority of existing verified.json
files. Keep dict bodies indented normally; only the channel-array
elements are compact.

Save to: `packages/cable_modem_monitor_catalog/.../<manufacturer>/<model>/test_data/<variant>.verified.json`.

For single-variant modems, the file is `modem.verified.json`. For
multi-variant modems, name it after the variant the contributor used
(e.g. `modem-basic.verified.json`).

### Step 15: Flip Status

Edit `modem.yaml` (or the variant-specific YAML):

```yaml
status: awaiting_verification  →  status: confirmed
```

For multi-variant modems, **only flip the variant the contributor
verified.** A confirmation on one variant does not transfer to the
others — each variant exercises a different transport/auth path and
must be verified independently.

The flip changes the catalog README's row and counts, so regenerate it as
in [Step 10](#step-10-regenerate-catalog-readme); CI gates on freshness.

### Step 15a: Run Catalog Tests

Run the full catalog test suite before committing:

```bash
.venv/bin/python -m pytest packages/cable_modem_monitor_catalog/tests/ --no-header -q
```

This is ordinary pre-commit verification, not a promotion gate. Every
test here already ran on the commit that added the entry:
`test_modem_golden_spec_conformance` covers every modem regardless of
`status:`, so flipping to `confirmed` activates nothing new. A failure
means this step's edits broke something, not that latent drift surfaced.

Fix any failures before proceeding to Step 16. If the golden needs
updating after a parser fix, promote the `modem.actual.json` the
failing replay writes next to the HAR and re-run until clean.

### Step 16: Commit and Reply

Stage `verified.json`, the YAML, `README.md` and `CATALOG_AUDIT.md` and
commit with this message shape:

```text
feat(catalog): mark <Make> <Model> [(<variant>)] as confirmed

Verified by @<github-handle> on <release-tag> hardware (HW <ver>,
SW <ver>, <uptime or other distinguishing detail>, <DS> DS + <US> US
locked, all signals nominal).

Refreshes <variant>.verified.json from their diagnostics; flips
<modem.yaml | modem-<variant>.yaml> status awaiting_verification ->
confirmed. <Note any sibling variants that remain awaiting_verification
and what would be needed to confirm them.>

Related to #<issue>
```

Reply on the originating issue with a short, personal close: thank
the contributor, point them at the Cable Modem card (open a
dashboard, **Edit > Add card**, pick **Cable Modem**), and invite a
fresh issue if anything looks off later. Then close the issue.

## Confirmation Gotchas

These came out of real confirmations and are easy to miss on a first
pass.

### Channel-array format

Compact (one channel per line) is the convention. If you generate a
verified.json with `json.dumps(..., indent=2)` you'll get the
expanded form by default — reformat the channel arrays before
committing. The compact form keeps the diff readable when fixture
data churns and matches every other file in the catalog.

### verified.json is a point-in-time snapshot

Each `verified.json` reflects what the integration emitted at the
moment of confirmation, against the integration version cited in the
file's `version` field. The integration's diagnostics shape evolves
over time (fields get added, renamed, restructured) — that's normal,
and historical fixtures don't need to track those changes.

**Match the current diagnostics shape on the file you're writing
now.** Don't normalize older files retroactively. If a future
diagnostics change makes a historical fixture genuinely obsolete,
re-confirmation is the answer, not in-place editing.

### Catalog directory vs self-reported model

A modem's catalog directory name doesn't always match the model
string the firmware reports in diagnostics. For example, the modem
may self-report as `S33` while the catalog directory is `s33v2` to
distinguish hardware revisions. The `verify_diagnostics` CLI accepts
`--manufacturer` / `--model` overrides to bridge this gap.

### Multi-variant modems

A modem with `modem.yaml` plus one or more `modem-<variant>.yaml`
files (e.g. `modem-basic.yaml` for a Basic Auth variant of the same
hardware) has independent test_data and independent status per
variant. Each variant is its own confirmation surface:

- One contributor's confirmation only validates the variant their
  config_entry shows in `data.config_entry.variant`
- Sibling variants stay `awaiting_verification` until a different
  contributor (or the same contributor in different conditions)
  exercises that path
- The commit message must name which variant was confirmed and call
  out which siblings remain unverified

### Diagnostics partial wins

A diagnostics JSON can show "most things working" — channels
populated, latency healthy — while one or two `system_info` fields
are still null. That's not a confirmation; that's an alpha cycle.
Confirm only when the full system_info block is populated and there
are no errors in `modem_data`. Error totals belong to that block only
when `parser.yaml` declares an `aggregate:`; a modem that omits it on
purpose is complete without them.

## Key Rules

1. **HAR is the authority.** Two tiers of wire evidence are valid:
   - **Observed** — the request appears in HAR traffic. Use directly, full confidence.
   - **Source-inferred** — the endpoint is referenced in captured page source AND/OR
     confirmed by a working family-member modem in the catalog. Add to config and note
     as inferred; the pipeline marks these automatically via `source: source_inferred`.
   If neither condition is met, request the information from the contributor. Do not guess.
2. **Known patterns are automated.** If the pipeline can classify
   everything, config generation is deterministic. No LLM reasoning
   needed for the common case.
3. **Unknown patterns are Core gaps.** If the pipeline can't classify
   something, stop and report. Don't try to resolve it -- that's a
   development effort, not an intake task.
4. **Only the catalog changes.** Onboarding a new modem should only add
   files to `packages/cable_modem_monitor_catalog/`. If Core changes
   are needed, that's a gap to flag.
5. **Iterate on test failures.** Expect the first run to fail. Diagnose,
   fix, re-run. This is normal.
6. **Never commit automatically.** Show changes; stage them yourself.
7. **Alias vs separate entry.** Each model a user would purchase by name
   gets its own catalog directory — but a separate entry requires its
   own HAR evidence; until a capture exists, a rebadge is recorded as a
   sourced alias on the evidenced entry. Aliases hold alternate
   user-facing names only (rebadges, sticker codes); firmware-internal
   codes belong in neither aliases nor brands. Box branding goes in
   `brands` and becomes a manufacturer-dropdown bucket.
   See [MODEM_YAML_SPEC.md](../../cable_modem_monitor_core/docs/MODEM_YAML_SPEC.md) § Aliases vs Separate Entries.
8. **Consolidate issue resources.** When a HAR is incomplete (e.g.,
   missing XHR due to Playwright `networkidle` bug), extract data from
   screenshots, embedded HTML/JS, and user confirmations before building
   the fixture. Note provenance in `modem.yaml` sources.
9. **Logout is an operational requirement — confirm it works.** Logout prevents
   stale server-side sessions from blocking re-authentication. For every modem
   with `actions.logout` configured, ask the contributor to confirm the endpoint
   responds (any 2xx or redirect) after a successful login. Set
   `requires_session: true` when the captured logout request carried the
   credential its auth strategy uses: a `Cookie` header for cookie-based
   strategies, an `Authorization` header for `bearer`. Set it to `false`
   (the default) when the request carried no credential at all. Judge by the
   credential, not by the presence of any cookie — the F3896LG logout carries
   a `sidebar_state` UI cookie that authenticates nothing, while the header is
   what the endpoint actually needs.
10. **Fixture values trace to observed artifacts.** Every value written into a
    golden file or verified.json must come from a real artifact — the
    contributor's diagnostics, a HAR, page source, or a posted screenshot. Never
    invent a value to fill a gap or make a fixture look complete (no plausible
    channel reading, no placeholder uptime, no "typical" SNR). A missing field
    stays null, or the entry isn't confirmed yet (see Diagnostics partial wins).
    A fixture that looks correct but holds a hand-filled value is wrong even when
    the value happens to be right — the next contributor's real data won't match.
