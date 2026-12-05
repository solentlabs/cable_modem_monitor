# Modem Support Status

> Auto-generated. Run `scripts/generate_catalog_index.py` to refresh.

**54 configurations supported** — 41 confirmed on real hardware, 13 awaiting verification.

---

## Capture column

How each fixture was produced, read from the HAR's `creator` field.
Definitions and rules:
[MODEM_INTAKE_WORKFLOW.md § Assembled fixtures](https://github.com/solentlabs/cable_modem_monitor/blob/main/packages/cable_modem_monitor_catalog_tools/docs/MODEM_INTAKE_WORKFLOW.md#assembled-fixtures).

| Value | Meaning |
|-------|---------|
| `—` | Recorded from real hardware by a browser or capture tool |
| `hybrid` | Assembled from multiple real captures of the same unit; every byte observed |
| `reconstructed` | Holds a sibling model's or another unit's bytes; that part never observed on this unit |
| `synthetic` | Built from partial evidence; the fixture names its producer |
| `generated` | Built from partial evidence; no producer recorded in the file |

An entry showing anything other than `—` would benefit from a real
capture. Where an entry has several fixtures, the weakest is shown.

---

## Restart column

Whether the entry's own capture holds the request its declared restart sends.
A restart the capture lacks replays against a synthesized answer, so a passing
test proves only that Core sends the declared request, not that the firmware
accepts it.

| Value | Meaning |
|-------|---------|
| `captured` | A captured request is the declared restart (`http`: method and path; `hnap`: action name; `cbn`: `fun` code; `json_rpc`: method) |
| `not captured` | A restart is declared and no captured request matches |
| `n/a` | No restart declared |

An entry showing `not captured` would benefit from a capture that includes
pressing Restart. Read it with the Capture column: a restart inside a fixture
not marked `—` or `hybrid` may not have been observed on this unit, and the
entry's notes say where it came from. Where a config replays against several
fixtures, one holding the restart is enough.

---

## Landing column

Whether the entry's own capture holds the page Auto-detect reads: the
response to `GET /`, followed through recorded redirects. Without it, the
detection accuracy report cannot grade Auto-detect for the entry.

| Value | Meaning |
|-------|---------|
| `captured` | `GET /` is recorded and the page it lands on has a body |
| `no page` | `GET /` is recorded and the page it lands on has no body |
| `not captured` | No `GET /` is recorded |

An entry not showing `captured` would benefit from a capture that starts
at the modem's address. Where a config replays against several fixtures,
one holding the page is enough.

---

## Needs Testing

The integration is implemented and CI passes for these modems.
They just need someone with that hardware to confirm it works
and share a diagnostics snapshot.

| Modem | Transport | ISPs | Capture | Restart | Landing |
|-------|-----------|------|---------|---------|---------|
| G54 | HTML | Cox, Spectrum, Xfinity | generated | n/a | not captured |
| CM2000 | HTML | Comcast, Cox, Spectrum, Xfinity | reconstructed | captured | captured |
| CM2500 | HTML | Comcast, Cox, Spectrum | reconstructed | captured | captured |
| CM600 | HTML | Comcast, Cox, Spectrum, TWC | synthetic | not captured | not captured |
| CGA2121 | HTML | Telia | generated | n/a | not captured |
| CGA4236 | HTML | Unknown | — | n/a | not captured |
| CGA6444VF | HTML | Vodafone | — | n/a | not captured |
| TC4400 | HTML | Comcast, Cox, Spectrum, Rogers, Shaw, Videotron, Vodafone Germany, Unitymedia, Teksavvy | — | n/a | captured |

## Pending Review

These have a hardware report on file but haven't been promoted to Confirmed yet.
May have open repair work — review individually.

| Modem | Transport | ISPs | Capture | Restart | Landing |
|-------|-----------|------|---------|---------|---------|
| SB6190 | HTML | Comcast, Cox, Spectrum, TWC | — | n/a | no page |
| SB8200 (cookie) | HTML | Spectrum | synthetic | n/a | captured |
| SB8200 (url-token) | HTML | Comcast, Cox, Spectrum, Xfinity | synthetic | n/a | not captured |
| SB8200 (No Authentication) | HTML | Service Electric Cablevision | synthetic | n/a | not captured |
| CM1200 | HTML | Comcast, Spectrum, Cox | — | n/a | captured |

## Confirmed

Working on real hardware with a report on file.
Entries with an open capability gap are listed above, not here.

| Modem | Transport | ISPs | Capture | Restart | Landing |
|-------|-----------|------|---------|---------|---------|
| CM3500B | HTML | Vodafone Germany, Vodafone | generated | n/a | not captured |
| CM820B | HTML | Volya | synthetic | n/a | not captured |
| S33 | HNAP | Comcast, Cox, Spectrum, Xfinity | — | captured | captured |
| S33 (v2) | HNAP | Comcast, Cox, Spectrum, Xfinity | — | not captured | captured |
| S33 (v3) | HNAP | Comcast, Cox, Spectrum, Xfinity | — | not captured | captured |
| S34 | HNAP | Comcast, Cox, Spectrum, Xfinity | synthetic | not captured | not captured |
| SB6141 | HTML | Comcast, Cox, Spectrum, TWC, Mediacom | reconstructed | n/a | captured |
| SB6183 | HTML | Comcast, Cox, Spectrum, Xfinity, Mediacom | synthetic | n/a | captured |
| SB6190 (form-nonce) | HTML | Comcast, Spectrum | — | n/a | no page |
| SB8200 (body-token) | HTML | Spectrum | synthetic | n/a | captured |
| SB8200 (Form Login CBN) | CBN | Comcast, Cox, Spectrum, Xfinity | — | not captured | captured |
| SB8200 (HNAP) | HNAP | Cox | — | n/a | captured |
| SB8200 (php) | HTML | RCN | — | n/a | captured |
| SBG7400AC2 | HTML | Cox | hybrid | captured | captured |
| SBG8300 | HTML | Comcast, Cox, Spectrum | — | captured | captured |
| TG1682G | HTML | Comcast, Cox, Xfinity | — | n/a | captured |
| TG3442DE | HTML | Vodafone DE | — | captured | captured |
| TG3442S | HTML | LIWEST | — | captured | captured |
| TM1602A | HTML | Spectrum | — | n/a | no page |
| CH7465MT | CBN | Magenta AT | — | captured | captured |
| CODA56 | HTML | Comcast, Xfinity | — | n/a | captured |
| MB7621 | HTML | Comcast, Cox, Spectrum, TWC, CableOne, RCN, Comcast Xfinity, Suddenlink, BrightHouse | — | captured | captured |
| MB8600 | HNAP | Comcast, Xfinity, Cox, Spectrum | synthetic | not captured | not captured |
| MB8611 | HNAP | Comcast, Xfinity, Cox, Spectrum | synthetic | captured | not captured |
| C3700 | HTML | Comcast, Cox, Spectrum | hybrid | captured | captured |
| C6250 | HTML | Comcast | — | captured | captured |
| C7000v2 | HTML | Comcast | — | not captured | captured |
| CM1100 | HTML | Comcast | — | n/a | not captured |
| CM1200 (basic) | HTML | Comcast, Spectrum, Cox | — | n/a | not captured |
| CM2050V | HTML | Comcast, Xfinity | — | n/a | captured |
| CM3000 | HTML | Comcast, Cox, Spectrum, Xfinity | — | n/a | captured |
| F3896LG-VMB | HTML | Virgin Media UK | generated | captured | not captured |
| F3896LG-ZG | HTML | Ziggo | — | not captured | captured |
| NE6037 | JSON-RPC | Play | — | captured | captured |
| DM1000 | HTML | Koodo | hybrid | captured | captured |
| CGA437ATCH4 | HTML | Vectra | — | captured | captured |
| XB10 | HTML | Xfinity | — | not captured | captured |
| XB6 | HTML | Rogers | — | n/a | captured |
| XB7 | HTML | Rogers, Comcast, Xfinity | generated | n/a | not captured |
| XB8 | HTML | Rogers, Comcast, Xfinity, Cox | — | captured | captured |
| EVW32C-0N | HTML | Telemach | hybrid | captured | captured |

---

Generated by `scripts/generate_catalog_index.py`.
