# Config Flow Specification

The config flow is the user-facing setup wizard in Home Assistant. It guides
the user from "I want to monitor my modem" to a working integration entry
with authenticated polling.

**Design principles:**

- Progressive disclosure — each step narrows the next
- Dropdown-first — manufacturer then model, no search index needed at ~25 modems
- Validate once — a single connectivity + auth + parse check at the end

---

## Steps

The flow opens on Step 1a. Step 3's **Edit modem config** toggle leads
to the custom config path (§ Custom Config Setup). Step 1a shows
`static/setup-icon.svg`, a 64 px copy of `brand/icon.svg`
served unauthenticated at `/cable_modem_monitor/static`. HA's
`/api/brands` endpoint needs a token an image in a dialog cannot send,
HA strips size attributes from dialog markup, and the release zip
leaves out `brand/`.

```text
┌─────────────────────────────────────────────────┐
│ Step 1a: Select manufacturer                    │
│   [Technicolor           ▼]                     │
│                                                 │
│   Options: "All", "Auto-detect", plus one per   │
│   manufacturer in the catalog. "All" shows      │
│   every modem. See § Auto-detect.               │
│                                                 │
│   Source: Core's list_modems(catalog_path)      │
│   returns all modem summaries. HA filters       │
│   client-side by manufacturer.                  │
└─────────────────────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ Step 1b: Select model                           │
│   [CGM4981COM (XB7)  DOCSIS 3.1           ▼]   │
│                                                 │
│   Filtered to models from the selected          │
│   manufacturer, or all models if "All".         │
│   Display: {manufacturer} {model}  DOCSIS X.Y   │
└─────────────────────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ Step 2: Variant  (skipped if single-variant)    │
│   [URL Token (Comcast firmware) ▼]              │
│                                                 │
│   Source: modem-{variant}.yaml files in the     │
│   selected model directory.                     │
│   Shows: variant description, ISPs, auth type.  │
└─────────────────────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ Step 3: Connection                              │
│   Host: [192.168.100.1]                         │
│   Username: [admin]          (if auth requires) │
│   Password: [••••••••]       (if auth requires) │
│   [ ] Edit modem config      (advanced)         │
│                                                 │
│   Host default from modem.yaml default_host.    │
│   Credential fields shown/hidden based on       │
│   variant's auth strategy.                      │
└─────────────────────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────┐
│ Step 4: Validate  (inside the Step 3 submit)    │
│                                                 │
│   1. Test connectivity (HTTP/HTTPS)             │
│   2. Authenticate with variant's auth config    │
│   3. Fetch + parse one page to confirm          │
│   4. Detect health probe support (ICMP, HEAD)   │
│                                                 │
│   On success → create entry                     │
│   On failure → show error, return to step 3     │
└─────────────────────────────────────────────────┘
```

---

## Step Details

### Step 1: Find Your Modem

Two sub-steps that narrow the selection progressively:

**Step 1a — Select manufacturer.** A dropdown lists every name a user
might identify the maker by: the union of `manufacturer:` values and
`brands:` entries across the catalog, plus an "All" option that shows
every modem. A modem branded differently from its recorded manufacturer
(e.g., the CommScope-made G54 sold under the Arris brand) appears under
both names while remaining one catalog record. At ~25 modems the full
list is still usable, so "All" suits users who aren't sure of the
manufacturer.

**Step 1b — Select model.** A second dropdown filtered to models from the
selected manufacturer (or all models if "All" was chosen). This step
also includes the entity prefix selector (`none`, `model`, `ip`) —
see ENTITY_MODEL_SPEC § Entity Prefix for naming behavior.

**Source:** Core's `list_modems(catalog_path)` returns all modem
summaries. The HA config flow filters client-side by manufacturer
selection. No search index is needed at the current catalog size (~25
modems).

**Display format:** `{manufacturer} {model}` with DOCSIS version and
verification status. Alternate user-facing names — `model_aliases` ∪
`brands` — shown in parentheses. Labels are bucket-contextual: when the
user filtered by a brand bucket, the line leads with that brand and the
parenthetical lists aliases and other brands (`Xfinity XB6
(CGM4140COM)` under Xfinity), adding the manufacturer-composed name
only when no alias anchors the entry (`Arris G54 (CommScope G54)`
under Arris; `CommScope G54 (Arris)` under CommScope or All). The lead
always matches the filter the user chose.

```text
Arris SB8200                    DOCSIS 3.1
Arris SB8200 (Surfboard)        DOCSIS 3.1
Technicolor CGM4981COM (XB7)    DOCSIS 3.1
Netgear CM1200                  DOCSIS 3.1  *
```

**Verification rollup:** The `*` on a model reflects the aggregate status across
all variant files in the model's primary directory and any sibling directories
(see § Known Gap). If at least one variant is `confirmed`, the model shows no
`*`. If every variant is unconfirmed, the model shows `*`. This means a user
whose variant is confirmed will not see `*` on their model just because another
variant is newly added and awaiting verification.

**Help link:** The step description links to the catalog's modem list,
`packages/cable_modem_monitor_catalog/README.md` on GitHub `main`, at its
Supported Modems table (`#supported-modems`). The URL is a `catalog_url`
description placeholder supplied by the flow, so no translation carries it. The file is generated by
`packages/cable_modem_monitor_catalog/scripts/generate_catalog_index.py`;
CI fails when it is stale.

**Physical vs logical:** The catalog is organized by manufacturer on disk
(`modems/{mfr}/{model}/`). The dropdown presents a logical view — users
see brands and aliases without needing to know the directory structure.

### Auto-detect

"Auto-detect" is the second Step 1a option, below "All"; Step 1a
preselects nothing. It narrows the
modem choice; it never makes it. The user confirms every result. It is a
best attempt: manual selection is unchanged, and a sweep that fails
outright lands on Step 1a.
Contract: Core's
[DETECTION_SPEC.md](../../../packages/cable_modem_monitor_core/docs/DETECTION_SPEC.md).

```mermaid
flowchart TD
    A[Auto-detect chosen] --> B[Sweep catalog default_host addresses]
    B -->|nothing answers| N[No-match page]
    B -->|one or more answer| C[Candidates, best first]
    C -->|1 tier-1 entry, or only 1 named| D[Confirm page]
    C -->|2 to 4 tier-1 entries| E[Pick list]
    C -->|5+ tier-1 entries| F[Step 1b over the tier-1 entries]
    C -->|no tier-1 entry| G[Step 1a, every manufacturer]
    D -->|Yes| V[Step 2 variant, if more than one]
    D -->|Show other likely matches| F
    D -->|Choose manually| M
    E --> V
    F --> V
    G --> F2[Step 1b for the chosen manufacturer]
    F2 --> V
    N --> M[Manual selection with host prefilled]
```

Tiers and candidates are defined in
[DETECTION_SPEC.md § Narrowing](../../../packages/cable_modem_monitor_core/docs/DETECTION_SPEC.md#narrowing).

**Confirm page.** Shown for the one tier-1 entry, or, when several
tier-1 entries exist, for the one entry the page names when exactly one is
named. It names the modem and the address that answered. A three-way
choice, defaulting to the first, sits with the entity prefix and channel
identity fields:

1. **Yes, this is my modem** continues to Step 2.
2. **No, show other likely matches** opens Step 1b over the rest of the
   tier-1 and tier-2 entries, tier 1 first; each carries the address
   that answered to Step 3. With none left it opens Step 1a.
3. **No, I'll choose manually** opens Step 1a with the address that
   answered carried to Step 3.

**Pick list.** The tier-1 entries, named ones first, ending in the
existing variant question. When more than one address produced tier-1 entries, each row
names its address; otherwise rows do not.

**Step 1b over the tier-1 entries.** With five or more tier-1 entries,
Step 1a is skipped and Step 1b lists just those, named ones first, one
row per model: other brands stay in its label (`Arris TG1682G
(Touchstone)`) rather than adding the rows the All view gives them.

**No tier-1 entry.** The device answered but nothing identified it. The
user lands on the ordinary Step 1a, every manufacturer and "All" with
Auto-detect omitted, and the address that answered carries to Step 3.
The flow never shows a flat list of the whole catalog here.

**Entity prefix and channel identity.** Asked on the confirm and pick
pages with the same fields as Step 1b, which asks them itself on the
filtered route.

**Host.** The address that answered carries to Step 3. The user is not
asked for a host before detection.

**No-match page.** Shown when nothing answers or the user rejects the
confirm page. It says the modem was not identified,
which can mean it is not supported, shows what each device answered as a
table, one row per address from `Detection.observation` and a row of `-`
when nothing answered, and offers:

- continue to manual selection (Step 1a without Auto-detect), host
  prefilled with the first address that answered, else the modem default;
- the supported modem list, linked through the flow's `{catalog_url}`
  description placeholder;
- [requesting support for a modem](https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/MODEM_REQUEST.md).

### Step 2: Variant (conditional)

**Shown when:** The selected model entry has more than one variant. Variants
come from two sources: multiple `modem-{variant}.yaml` files within the primary
directory, and sibling directories that share the same `(manufacturer, model)`
identity under a different transport. All are flattened into a single list.

**Skipped when:** Exactly one variant exists across the primary directory and
any siblings. Flow proceeds directly to Step 3 with that config.

**Source:** `list_variants(modem_dir, sibling_dirs)` in the catalog manager.
Scans all directories, returns a combined flat list sorted with default variants
first.

**Display format:** The login type, then the variant name in parentheses
when the variant has one. Hardware version is added in parentheses only
when two variants would otherwise show the same label. Unconfirmed
variants are marked with `*`.

```text
URL Token
URL Token (v7) *
HNAP (v2)
HNAP (v3)
Form Login CBN *
```

The variant label comes from fields in each variant's YAML:

- `auth.strategy` → the login type: `selector.auth_strategy` in
  `strings.json`, else Core's display name. Translated in the server's
  language, as a flow does not know the viewer's
  ([TRANSLATION_GUIDE.md § Translating Selector Options](../../../docs/TRANSLATION_GUIDE.md#translating-selector-options))
- variant name (from filename stem) → shown in parentheses when present
- `hardware.hw_version` → shown in parentheses only to tell apart two
  otherwise identical labels (`format_variant_labels`)
- `status` → `*` appended when `status != "confirmed"`

**Composite variant keys:** To prevent collisions when multiple directories each
contribute a default variant (`name=None`), the dropdown value is
`"{rel_dir}/{name|__default__}"`. The selected directory is stored as
`_selected_modem_dir` and used for all downstream steps.

### Step 3: Connection

**Fields shown depend on the variant's auth strategy:**

| Auth strategy | Fields shown |
|---------------|-------------|
| `none` | Host only |
| `basic` | Host, Username, Password |
| `bearer` | Host, Username, Password |
| `form` | Host, Username, Password |
| `form_cbn` | Host, Username, Password |
| `form_nonce` | Host, Username, Password |
| `form_pbkdf2` | Host, Username, Password |
| `form_sjcl` | Host, Username, Password |
| `url_token` | Host, Username, Password |
| `hnap` | Host, Username, Password |

**Exception — `none` with per-action auth:** when the top-level strategy
is `none` but the restart action has `action_auth` set, credential fields
are still shown so the user can supply credentials for the restart action.

The credential-visibility check loads the selected modem's variant YAML
synchronously at form-build time. The `restart_requires_credentials(modem_dir, variant)`
helper in `config_flow_helpers.py` performs this check.

**Host default:** From `default_host` in the selected modem/variant YAML
(typically `192.168.100.1`).

**Host input accepts IP, hostname, or full URL.** Address-bar pastes
are tolerated: any path, query, or fragment is discarded, with or
without a scheme (`https://192.168.100.1/cgi-bin/luci/` → host
`192.168.100.1`, protocol `https`). Only the protocol and host[:port]
are ever kept —
data-page paths come from the catalog, never from the user. If the
user enters a bare IP (e.g., `192.168.100.1`), protocol detection
probes both :80 and :443 automatically in Step 4. If the user includes
a protocol prefix (e.g., `https://192.168.100.1`), only that port is
probed — no fallback to the other transport. This gives users an
escape hatch when automatic detection picks the wrong protocol.

**Edit modem config toggle.** Off by default, and kept on the retry
form after a failed validation. Submitting with it on opens the custom
config path instead of validating (§ Custom Config Setup).

**Entity prefix is selected in Step 1.** Options: `none`, `model`, `ip`.
`none` is only available if no other instance is already using it.
See ENTITY_MODEL_SPEC.md Entity Prefix section for naming behavior.

### Step 4: Validate

Runs in an executor thread to avoid blocking the HA event loop.

The step that receives the form awaits validation and returns its outcome
(the entry, or the form with an error) from that same submit. The config,
options and reauth flows all validate this way; none uses a progress step.
HA reports a progress task's completion with a single event, and the
frontend subscribes only after it renders the progress step, so a
validation that fails in milliseconds (a refused connection) finishes
first and leaves the dialog spinning. While a submit is pending, HA's
frontend shows its own loading indicator.

**Validation pipeline:**

1. **Protocol detection** — if the user entered a bare IP/hostname
   (no `http://` or `https://` prefix), TCP-probe ports 80 and 443.
   When 443 accepts a connection *and* completes a TLS handshake,
   prefer HTTPS — modems that expose both ports almost always intend
   HTTPS for authenticated traffic. Standard Python SSL is tried
   first; `SECLEVEL=0` is the fallback only when standard fails.
   `legacy_ssl=True` when standard SSL fails but `SECLEVEL=0`
   succeeds, or when the negotiated TLS version is TLS 1.1 or older
   — both require `LegacySSLAdapter` at runtime. When 443 is closed
   or both handshakes fail, fall back to HTTP if port 80 is open.
   The probe never sends an HTTP request — only TCP connects plus,
   on 443, TLS handshakes. Records `working_url`, `protocol`, and
   `legacy_ssl` for runtime. If the user explicitly included a
   protocol prefix, respect it and probe only that transport.
2. **Authenticate + Parse** — load modem config from the catalog, create
   a `ModemDataCollector`, and run `execute()`. This single call
   authenticates with the variant's auth strategy, fetches data pages,
   and runs the parser. Confirm non-empty output. Authentication
   runs exactly once: a structured rejection (UC-86) is surfaced
   directly to the user; protocol-retry loops are explicitly avoided
   because they collide with single-session firmware and obscure the
   real failure. The collector is closed in a `finally` for the same
   reason — `execute()` only reaches its own logout phase on the success
   path, so a failed attempt would otherwise strand the server-side
   session and collide with the user's next try.
3. **Health probes** — test ICMP ping and HTTP HEAD support for the
   health monitoring pipeline.

**Implementation — Core API call sequence:**

```text
config_flow_helpers.validate_connection(hass, host, user, pass, modem_dir, variant)
 │
 ├─ parse_host_input(host)                    [lib/host_validation]
 │   → (hostname, user_protocol | None)
 │
 └─ _run_validation(...)                      [executor thread]
      │
      ├─ 1. detect_protocol(hostname)         [Core connectivity]
      │     TCP probe :80 and :443; TLS handshake on :443 —
      │     standard Python SSL first, SECLEVEL=0 fallback;
      │     legacy_ssl=True when standard fails or version ≤ TLS 1.1
      │     → ConnectivityResult(protocol, legacy_ssl, working_url)
      │
      ├─ 2. load_modem_config(modem.yaml)     [Core config_loader]
      │     load_parser_config(parser.yaml)
      │     load_post_processor(parser.py)
      │
      ├─ 3. ModemDataCollector(legacy_ssl=...)  [Core orchestration]
      │     .execute()
      │     Auth → Fetch pages → Parse → Logout (success path only)
      │     → ModemResult(success, modem_data, signal, error)
      │     Single attempt — no retry chain (UC-86)
      │     .close() in finally — releases the session on every outcome
      │
      ├─ 4. test_icmp(hostname)               [Core connectivity]
      │     → bool (supports ICMP ping)
      │
      ├─ 5. test_http_head(url, legacy_ssl)   [Core connectivity]
      │     → bool (supports HTTP HEAD)
      │
      └─ 6. Return results for config entry
            {protocol, legacy_ssl, supports_icmp, supports_head}
```

**Error classification from `ModemResult.signal`:**

| CollectorSignal | strings.json key | User message |
|----------------|-------------------|-------------|
| `CONNECTIVITY` | `cannot_connect` | Modem not responding |
| `AUTH_FAILED` | `invalid_auth` | Login failed |
| `AUTH_UNAVAILABLE` | `modem_busy` | Modem declined the login (5xx, or an answer the strategy marks busy); not a credential problem (UC-87a) |
| `AUTH_LOCKOUT` | `invalid_auth` | Login failed |
| `LOAD_ERROR` | `cannot_connect` | Modem not responding |
| `LOAD_AUTH` | strategy-dependent, see below | |
| `LOAD_INTEGRITY` | strategy-dependent, see below | |
| `PARSE_ERROR` | `parse_failed` | Connected but couldn't read data |

Every signal except `OK` is mapped. An unmapped signal falls through to
`unknown` ("Unexpected error, check the logs"), which tells the user nothing;
`test_every_signal_is_mapped` fails when a new `CollectorSignal` lands without
a key.

`LOAD_AUTH` and `LOAD_INTEGRITY` are read through the auth strategy, because
a 401 after a "successful" login only means the session was refused if the
strategy actually verified the login:

| `auth_failure_mode()` | strings.json key | User message |
|-----------------------|------------------|--------------|
| `CREDENTIALS_SUSPECT` (default) | `invalid_auth` | Login failed, check credentials |
| `SESSION_REJECTED` | `session_rejected` | Logged in, but the modem refused the data request |
| `NOT_CONFIGURED` | `invalid_auth` | Login failed, check credentials |

`basic` never validates a credential and plain `form` accepts any response
under HTTP 400, so for those a post-login 401 is most often the bad password
surfacing late. Authority and the proven-not-assumed rule:
ARCHITECTURE_DECISIONS.md § Post-login 401 is read per auth strategy.

`auth_signals` is config-flow-local: it selects `PermissionError` over
`RuntimeError`, and both carry the same encoded error key, so membership
changes nothing a user sees. HA's reauth prompt is started on the runtime path
instead (`_announce_auth_stop` — `ConnectionStatus.AUTH_FAILED` plus an open
circuit breaker, minus the `AUTH_LOCKOUT` trip, which gets a notification
rather than a form it must not invite the user to submit).

Reauth matters most here. An already configured modem that starts refusing
data trips the auth streak, opens the breaker, and prompts for
reauthentication, so a user with correct credentials arrives at
`reauth_confirm`. Every flow resolves
the displayed key through `_validation_error_key`, rather than assuming an
auth-shaped exception means bad credentials.

**Protocol detection failure** (before `ModemDataCollector` runs):

| Condition | strings.json key | User message |
|-----------|-------------------|-------------|
| No HTTP/HTTPS response | `network_unreachable` | Can't reach modem |

**On success:** Create the config entry and proceed to dashboard.
Protocol, legacy_ssl, supports_icmp, and supports_head are persisted
and reused at every runtime poll. Options-flow and reauth validation
re-detect all four; Reset Entities and config-entry migration 2.3
re-detect only the probe flags (ORCHESTRATION_SPEC § Probe Discovery).

**On failure:** Classify the error and return to Step 3 with a message:

| Error | Message | Guidance |
|-------|---------|----------|
| Network unreachable | Can't reach modem | Check IP, check you're on the modem's network |
| Modem not responding | Connection refused | Check IP, try HTTP vs HTTPS |
| Auth failed | Login failed | Check username/password, try logging in via browser |
| Parse failed | Connected but couldn't read data | Modem may need different variant selection |

---

## Custom Config Setup

Step 3's **Edit modem config** toggle opens the custom path: the same
Steps 1–3 followed by a loop on the variant's modem.yaml, so a user can adjust
the config without waiting for a release. It also serves a modem or
variant the catalog lacks when a nearby entry needs only small changes.
The user guide is [docs/CUSTOM_CONFIG.md](../../../docs/CUSTOM_CONFIG.md).

**Separation.** The two paths share the Step 1–3 methods and the
validation pipeline. The custom path's only branch in them is that a
Step 3 submit with the toggle on opens the `custom_config` step instead
of validating.

**`custom_config` step fields:**

| Field | Initial value |
|-------|---------------|
| Modem config | The selected variant's modem.yaml text |

Host and credentials come from Step 3, where a scheme prefix on the
host picks the transport (§ Step 3). Changing them means starting the
setup again: HA flows have no back step, and a field for it costs the
editor a full form row. The edited config may change the login strategy,
so a toggle-on submit from a Step 3 without credential fields re-renders
it with them before the editor opens. Only modem.yaml is editable; parser.yaml and parser.py load
from the catalog.

**Each submit** runs one attempt:

1. Parse the text as YAML and validate it against Core's `ModemConfig`
   schema. A failure stops the attempt before anything reaches the
   modem.
2. Run the Step 4 pipeline with that config in place of the catalog
   file. Authentication runs exactly once.
3. On success, create the entry (§ Config Entry, custom fields). Text
   that matches the catalog file ("Returning to the catalog" below) creates an
   ordinary entry.
4. On failure, re-show the form with the user's text, a link to HA's
   log page, and `custom_attempt_failed` (`custom_yaml_invalid` for a
   YAML or schema error). Normal setup's error messages are not reused:
   an edited config fails a login as readily as a bad password does.

**Attempt report.** Every failed attempt writes one WARNING record holding:

- integration version, catalog file the text started from, host as
  submitted
- outcome: the strings.json error key with the failure detail, or the
  YAML/schema error
- every Core and integration record the attempt emitted, DEBUG and up,
  in order

One record, because HA's log page on HAOS keeps WARNING and above only:
the step lines survive inside it. During the attempt HA's own log gets
only the records it would have logged anyway; the DEBUG lines go to the
report alone, which is scrubbed and they are not. The text is sanitized as diagnostics
logs are (`sanitize_log_message`) and scrubbed of the password and
derived credentials (`scrub_secrets`,
[ORCHESTRATION_SPEC.md](../../../packages/cable_modem_monitor_core/docs/ORCHESTRATION_SPEC.md)),
since users paste it into LLM chats and public issues.

**Nothing is saved until an attempt passes.** A failing config never
becomes an entry, so it is never polled. Closing the dialog discards
the text; the guide tells users to keep their YAML outside the dialog.

**Editing a saved custom entry.** Configure on a custom entry opens the
`custom_config` options step: the Configure fields plus the modem
config, filled with `custom_modem_yaml`. Each submit runs one attempt
as above, after the options flow's wait for a quiet modem. A pass
saves the text and the other fields; `custom_base_yaml` and
`custom_base_version` keep their values. A failure logs the attempt
report and saves nothing. Text that matches the catalog file returns
the entry to it at the reload that follows (below).

**Switching an existing entry.** Configure on an entry that loads its
catalog file has an **Edit modem config** toggle, off by default.
Submitting with it on skips that form's validation and opens the
`custom_config` options step with the modem config field alone, filled
with the catalog file's text. Each submit runs one attempt as above,
with the connection and interval fields just submitted. A pass adds
the custom fields to the same entry: `custom_base_yaml` is that catalog
text and `custom_base_version` the running integration version. The
entry ID does not change, so entity IDs, names and history carry over.
Text that matches the catalog file saves only the other fields, as
setup does. A failure, or closing the step, saves nothing and
leaves the entry on its catalog file.

**Returning to the catalog.** At each startup a custom entry compares
the installed catalog file with its own YAML and with
`custom_base_yaml`. Two texts match when they run a modem the same way:
the parsed YAML is compared, so comments, formatting and key order don't
count, and neither do the descriptive fields (`DESCRIPTIVE_FIELDS` in
`custom_config.py`: metadata, display values, and what only setup reads).
Landing a finding edits those too, such as the reporter's credit. A field
added to the schema counts unless it is listed there.

| Catalog file vs user YAML | Catalog file vs base | Action |
|---------------------------|----------------------|--------|
| equal | any | Drop the custom fields, load the catalog file, notify the user (persistent notification) |
| differs | changed | Repair issue: the project's config changed. Its fix tests the catalog file once; on pass the custom fields are dropped, on fail the user's YAML stays and the attempt report is logged |
| differs | unchanged | Nothing |

The repair's test logs in while the entry may be polling. On a modem
that allows one session this can cost the entry one poll, which the
next poll recovers; the test does not wait for a quiet modem.

The equal case brings a reporter back in sync once their finding is in
the catalog. Deleting the entry and adding the modem again also returns
to the catalog file.

---

## Config Entry

After successful validation, these fields are stored in the HA config
entry. The config entry is thin — it stores user selections and derived
connection info. Everything else (auth config, page URLs, parser class,
session config) is loaded from the catalog package at startup using the
`manufacturer/model/variant` tuple.

```yaml
# User selections
manufacturer: "arris"              # Step 1 (canonical, from catalog)
model: "sb8200"                    # Step 1 (canonical, from catalog)
user_selected_modem: "Arris SB8200 (Surfboard)"  # Step 1 (display name user selected)
entity_prefix: "model"             # Step 1 (none|model|ip)
variant: "url-token"               # Step 2 (null if single-variant)

# Connection
host: "192.168.100.1"              # Step 3
username: "admin"                  # Step 3 (null if no-auth)
password: "encrypted"              # Step 3 (null if no-auth)

# Derived during validation (Step 4)
protocol: "https"                  # Detected or user-specified
legacy_ssl: false                  # True if legacy ciphers required
supports_icmp: true
supports_head: true

# Polling configuration (options flow)
scan_interval: 600                 # seconds (10 min default), or 0 for disabled
health_check_interval: 30          # seconds (30s default), or 0 for disabled

# Custom config entries only (absent otherwise)
custom_modem_yaml: "..."           # the user's modem.yaml text, used instead of the catalog file
custom_base_yaml: "..."            # the catalog text it started from
custom_base_version: "3.14.15"     # integration version that supplied the base text
```

A custom entry loads `custom_modem_yaml` wherever any other entry loads
its variant file: startup and reauth validation. Configure tests the
text submitted with it (§ Custom Config Setup). The
diagnostics download carries the diff from base to user text
([HA_ADAPTER_SPEC.md § Diagnostics Platform](HA_ADAPTER_SPEC.md#diagnostics-platform)).

**Thin entry, runtime lookup.** The parser code is in the catalog package
and can't be stored in the config entry — the package is already a hard
runtime dependency. So auth config, page URLs, session config, and parser
class are all loaded from the package at startup. This means modem config
fixes (corrected page URLs, updated auth params) apply automatically on
restart without reconfiguration. A custom config entry is the exception
until it returns to the catalog file (§ Custom Config Setup).

**Variant resolution at startup:** The loader resolves the
`manufacturer/model/variant` tuple to a config file:

- `variant: "url-token"` → loads `modem-url-token.yaml`
- `variant: null` → loads `modem.yaml`

Existing entries keep loading only while their file keeps its name; when
a file may be renamed is set in
[MODEM_DIRECTORY_SPEC.md § modem.yaml / modem-{variant}.yaml](../../../packages/cable_modem_monitor_core/docs/MODEM_DIRECTORY_SPEC.md#modemyaml--modem-variantyaml-required).

### Config Entry Uniqueness

Setup aborts with `already_configured` when either key matches an existing
entry:

- **Entity prefix** (the entry's `unique_id`). The prefix controls every
  entity_id, so two entries with one prefix collide.
- **Host** (the parsed hostname). One modem is one entry, as HA's
  `unique-config-entry` rule requires. Modems expose no hardware ID every
  catalog entry can read, so the host is the key.

When the `CMM_LOCAL_DEV` env var is set (the local test harness,
`docker-compose.test.yml`), the host check is skipped so a bench can add
several modems at the default IP under different prefixes.

---

## Reconfiguration (Options Flow)

Users can reconfigure via Settings → Integrations → Cable Modem Monitor →
Configure.

**What can change:**

- Host, username, password (without re-selecting modem)
- Data poll interval (30s–86400s, or disabled for manual-only)
- Health check interval (10s–86400s, or disabled)
- The modem config: on a custom config entry, or on any entry through
  the **Edit modem config** toggle (§ Custom Config Setup)

**What cannot change:**

- Manufacturer, model, variant — these determine the parser and auth
  config. Changing them means deleting the entry and adding it again.

**No Reconfigure step.** Configure is the one place to change connection
details; the integration provides no `async_step_reconfigure`. It would
be a second entry to the same settings and add config-flow strings in
all 12 languages.

**Polling modes.** Data and health intervals are independently
configurable, including disabled. See
[HA_ADAPTER_SPEC.md](HA_ADAPTER_SPEC.md#polling-modes) for the
complete matrix and interval limits.

---

## Reauthentication Flow

When Core's auth circuit breaker opens, the integration triggers HA's
native reauth flow. Two mechanisms open it, and either one gets here: a
rejected credential (`AUTH_FAILED`) or a firmware lockout
(`AUTH_LOCKOUT`) trips it on the first occurrence, while a
session-shaped failure (`LOAD_AUTH`, `LOAD_INTEGRITY`) accumulates and
trips it at 6 consecutive failures. The user re-enters credentials via
`async_step_reauth` (reusing the Step 3 connection form). Validation
runs identically to Step 4.

See [HA_ADAPTER_SPEC.md](HA_ADAPTER_SPEC.md#reauth-flow) for the
full orchestrator state machine and circuit breaker behavior.

---

## Performance Characteristics

| Step | I/O | Scale factor | Typical cost |
|------|-----|-------------|-------------|
| Find modem | Read identity fields from all modem*.yaml | O(total modems) | ~25 files, <100ms |
| Variant | Read modem-{variant}.yaml in one model dir | O(variants per model) | 2-3 files, <5ms |
| Connection | None (form only) | O(1) | 0ms |
| Validate | HTTP requests to modem | O(pages) | 1-5s (network bound) |

All YAML reads run in an executor thread. No event loop blocking.

The "Find modem" step reads all modem.yaml files to search identity fields.
At ~25 modems this is negligible. If the catalog grows significantly, Core
can generate a build-time index during catalog package build — no changes
to the config flow API needed.
