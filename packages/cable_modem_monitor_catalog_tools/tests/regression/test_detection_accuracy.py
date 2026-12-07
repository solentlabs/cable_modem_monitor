"""Tests for the detection accuracy grading and HAR landing-response lookup.

Pins INTAKE_PIPELINE.md § Detection Accuracy. Entries and HARs are
synthetic; no catalog modem is named.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from solentlabs.cable_modem_monitor_catalog_tools.regression import build_scorecard
from solentlabs.cable_modem_monitor_catalog_tools.regression.detection_accuracy import (
    DetectionResult,
    LandingResponse,
    detection_scorecard,
    grade_detection,
    grade_har,
    grade_standing,
    landing_captures,
    landing_response,
    render_detection_report,
    render_standing_summary,
)
from solentlabs.cable_modem_monitor_catalog_tools.regression.marker_accuracy import MARKERS, score_markers
from solentlabs.cable_modem_monitor_core.catalog_manager import ModemSummary
from solentlabs.cable_modem_monitor_core.detection import Candidate, Observation, PageMatch, Reply, match_page
from solentlabs.cable_modem_monitor_core.models.modem_config.auth import LandingSignals

ENTRY = ModemSummary(manufacturer="Acme", model="AB600", brands=["Cosmos"], path=Path("acme/ab600"))
OTHER = ModemSummary(manufacturer="Acme", model="AB700", path=Path("acme/ab700"))
STRANGER = ModemSummary(manufacturer="Bolt", model="ZZ1", path=Path("bolt/zz1"))
CATALOG = [ENTRY, OTHER, STRANGER]
OBSERVATION = Observation("http", 200, "/login", "micro_httpd", "Router", None, True)

GRADE_CASES = [
    (None, "NOT_TESTABLE", "no-landing-response"),
    ("Acme AB600", "EXACT", "model-named"),
    ("AB600 and AB700", "EXACT", "model-named-among-others"),
    ("Acme router", "MAKER_ONLY", "own-maker-only"),
    ("Cosmos broadband", "MAKER_ONLY", "own-brand-only"),
    ("Acme AB700", "MAKER_ONLY", "sibling-model-with-own-maker"),
    ("Bolt ZZ1", "WRONG", "other-entry-named"),
    ("Bolt", "WRONG", "other-maker-named"),
    ("nothing here", "NO_HIT", "names-nothing"),
    ("", "NO_HIT", "empty-page"),
]


@pytest.mark.parametrize(("text", "outcome", "case_id"), GRADE_CASES, ids=[c[-1] for c in GRADE_CASES])
def test_grade_detection(text: str | None, outcome: str, case_id: str) -> None:
    match = None if text is None else match_page(text, CATALOG)

    assert grade_detection(match, ENTRY) == outcome


def test_grade_detection_matches_the_entry_by_path_not_by_equality() -> None:
    twin = ModemSummary(manufacturer="Acme", model="AB600", path=Path("acme/ab600-twin"))
    match = PageMatch(models=[twin], buckets=[], matched=["AB600"])

    assert grade_detection(match, ENTRY) == "WRONG"


# ---------------------------------------------------------------------------
# Landing response from a HAR
# ---------------------------------------------------------------------------


def _entry(
    url: str,
    *,
    status: int = 200,
    body: str = "",
    headers: dict[str, str] | None = None,
    method: str = "GET",
    b64: bool = False,
) -> dict[str, Any]:
    text = base64.b64encode(body.encode()).decode() if b64 else body
    content: dict[str, Any] = {"text": text}
    if b64:
        content["encoding"] = "base64"
    return {
        "request": {"method": method, "url": url},
        "response": {
            "status": status,
            "headers": [{"name": k, "value": v} for k, v in (headers or {}).items()],
            "content": content,
        },
    }


def _landed(entries: list[dict[str, Any]]) -> tuple[str, int, str] | None:
    landing = landing_response(entries)
    if landing is None:
        return None
    return landing.url, landing.status, landing.body.decode()


LANDING_CASES = [
    ([_entry("http://h/status.html")], None, "no-root-request"),
    ([_entry("http://h/", method="POST")], None, "root-post-only"),
    ([_entry("http://h/?x=1", body="q")], None, "root-with-query-is-not-root"),
    ([], None, "empty-har"),
    ([_entry("http://h/", body="page")], ("http://h/", 200, "page"), "plain-root"),
    ([_entry("http://h/x"), _entry("http://h/", body="page")], ("http://h/", 200, "page"), "root-not-first"),
    ([_entry("http://h/", body="aGk=", b64=True)], ("http://h/", 200, "aGk="), "base64-decoded"),
    (
        [_entry("http://h/", status=302, headers={"Location": "/login"}), _entry("http://h/login", body="form")],
        ("http://h/login", 200, "form"),
        "relative-redirect",
    ),
    (
        [
            _entry("http://h/", status=302, headers={"location": "https://h/login"}),
            _entry("https://h/login", body="form"),
        ],
        ("https://h/login", 200, "form"),
        "cross-scheme-redirect",
    ),
    (
        [
            _entry("http://h/", status=301, headers={"Location": "/a"}),
            _entry("http://h/a", status=302, headers={"Location": "/b"}),
            _entry("http://h/b", body="end"),
        ],
        ("http://h/b", 200, "end"),
        "two-hops",
    ),
    (
        [_entry("http://h/", status=302, headers={"Location": "/gone"}, body="moved")],
        ("http://h/", 302, "moved"),
        "unrecorded-target-stops-at-redirect",
    ),
    ([_entry("http://h/", status=302, headers={"Location": "/"})], ("http://h/", 302, ""), "self-redirect-stops"),
    (
        [_entry("http://h/", status=302, headers={"Location": "/1"})]
        + [_entry(f"http://h/{n}", status=302, headers={"Location": f"/{n + 1}"}) for n in range(1, 8)],
        ("http://h/5", 302, ""),
        "stops-after-five-redirects",
    ),
]


@pytest.mark.parametrize(("entries", "expected", "case_id"), LANDING_CASES, ids=[c[-1] for c in LANDING_CASES])
def test_landing_response(entries: list[dict[str, Any]], expected: tuple[str, int, str] | None, case_id: str) -> None:
    assert _landed(entries) == expected


def test_landing_response_keeps_headers_for_the_matcher() -> None:
    landing = landing_response([_entry("http://h/", headers={"Server": "micro_httpd"})])

    assert isinstance(landing, LandingResponse)
    assert landing.headers == {"Server": "micro_httpd"}


# ---------------------------------------------------------------------------
# One HAR, graded
# ---------------------------------------------------------------------------


def test_grade_har_matches_the_server_header_and_body_as_detect_does() -> None:
    entries = [_entry("http://192.168.100.1/", headers={"Server": "Acme AB600"}, body="<html></html>")]

    result = grade_har("acme/ab600", "modem.har", entries, ENTRY, CATALOG, {"192.168.100.1"})

    assert result.outcome == "EXACT"
    assert result.on_default_host is True
    assert result.observation is not None and result.observation.server == "Acme AB600"


def test_grade_har_without_a_root_request_is_not_testable_and_still_reports_the_host() -> None:
    entries = [_entry("http://10.9.9.9/status.html")]

    result = grade_har("acme/ab600", "modem.har", entries, ENTRY, CATALOG, {"192.168.100.1"})

    assert result.outcome == "NOT_TESTABLE"
    assert result.match is None
    assert result.on_default_host is False


# ---------------------------------------------------------------------------
# Report text
# ---------------------------------------------------------------------------


def _result(modem: str, outcome: str, **kwargs: Any) -> DetectionResult:
    kwargs.setdefault("on_default_host", True)
    return DetectionResult(modem=modem, har_file="modem.har", outcome=outcome, **kwargs)


def test_report_counts_every_outcome_and_lists_wrong_and_no_hit() -> None:
    wrong_match = PageMatch(models=[STRANGER], buckets=["Bolt"], matched=["Bolt", "ZZ1"])
    results = [
        _result("a/one", "EXACT"),
        _result("a/two", "MAKER_ONLY"),
        _result("b/three", "WRONG", match=wrong_match),
        _result("c/four", "NO_HIT", observation=OBSERVATION),
        _result("d/five", "NOT_TESTABLE", on_default_host=False),
    ]

    report = render_detection_report(results)

    for count in ("EXACT 1", "MAKER_ONLY 1", "NO_HIT 1", "WRONG 1", "NOT_TESTABLE 1", "LOST 0"):
        assert count in report
    assert "b/three" in report and "Bolt ZZ1" in report
    assert "c/four" in report and "micro_httpd" in report and "/login" in report
    listed = report.split("  WRONG:", 1)[1]
    assert "a/one" not in listed and "d/five" not in listed
    assert "4 of 5" in report


def test_report_with_no_wrong_says_so() -> None:
    assert "WRONG: none" in render_detection_report([_result("a/one", "EXACT")])


# ---------------------------------------------------------------------------
# Marker inputs and the scorecard block
# ---------------------------------------------------------------------------


def test_landing_captures_keep_only_hars_with_an_observation_and_an_entry() -> None:
    graded = _result("a/one", "EXACT", observation=OBSERVATION, entry_path=Path("acme/ab600"))
    untestable = _result("a/two", "NOT_TESTABLE", entry_path=Path("acme/ab700"))
    unattached = _result("a/three", "EXACT", observation=OBSERVATION)

    captures = landing_captures([graded, untestable, unattached])

    assert [(c.modem, c.entry) for c in captures] == [("a/one", Path("acme/ab600"))]


def test_detection_scorecard_records_outcomes_and_each_markers_two_numbers() -> None:
    results = [
        _result("a/one", "EXACT", observation=OBSERVATION, entry_path=Path("acme/ab600")),
        _result("a/two", "NOT_TESTABLE", entry_path=Path("acme/ab700")),
    ]
    scores = score_markers(landing_captures(results), [Path("acme/ab600"), Path("acme/ab700")])

    block = detection_scorecard(results, scores)

    assert block["summary"] == {"EXACT": 1, "MAKER_ONLY": 0, "NO_HIT": 0, "WRONG": 0, "NOT_TESTABLE": 1}
    assert block["entry_summary"] == {"MATCHED": 0, "RANKED": 0, "UNRANKED": 0, "LOST": 0, "NOT_TESTABLE": 2}
    graded, untestable = block["hars"]
    assert graded["markers"]["scheme"] == {"narrowing": 2, "wrongly_removed": None}
    assert set(graded["markers"]) == set(MARKERS)
    assert untestable["markers"] is None


def test_build_scorecard_carries_the_detection_block_only_when_given() -> None:
    assert "detection" not in build_scorecard([])
    assert build_scorecard([], {"summary": {}, "hars": []})["detection"] == {"summary": {}, "hars": []}


# ---------------------------------------------------------------------------
# Entry outcomes: where the HAR's own entry lands in narrow()
# ---------------------------------------------------------------------------


def _hop_entries() -> list[dict[str, Any]]:
    root = _entry("http://h/", status=302, headers={"Location": "/login", "Set-Cookie": "SID=1; Path=/"})
    root["response"]["cookies"] = [{"name": "EXTRA", "value": "2"}]
    return [root, _entry("http://h/login", body='<script src="/app.js">', headers={"Server": "lighttpd/1.4"})]


def test_landing_response_keeps_every_hop_and_the_cookie_names_the_chain_set() -> None:
    landing = landing_response(_hop_entries())

    assert landing is not None
    assert [url for url, _, _ in landing.hops] == ["http://h/", "http://h/login"]
    assert landing.cookies == ("SID", "EXTRA")


_SIG = LandingSignals


def _own(**kwargs: Any) -> ModemSummary:
    return ModemSummary(manufacturer="Acme", model="AB600", path=Path("acme/ab600"), **kwargs)


# ┌──────────────────────────────────────────────┬──────────────────────────────┬──────────────┐
# │ entry                                        │ landing reply                │ outcome      │
# ├──────────────────────────────────────────────┼──────────────────────────────┼──────────────┤
# │ signal /app.js declared                      │ points at /app.js            │ MATCHED      │
# │ cookie SID declared                          │ chain set SID                │ MATCHED      │
# │ page names the model                         │ -                            │ MATCHED      │
# │ server_headers lighttpd                    │ Server lighttpd/1.4          │ RANKED       │
# │ nothing declared                             │ -                            │ UNRANKED     │
# │ signal /other.js declared                    │ points at /app.js            │ UNRANKED     │
# │ auth none                                    │ page holds a password field  │ LOST         │
# └──────────────────────────────────────────────┴──────────────────────────────┴──────────────┘
#
# fmt: off
ENTRY_OUTCOME_CASES = [
    (dict(landing_signals=_SIG(("/app.js",))),   '<script src="/app.js">',  "MATCHED",  "path_signal"),
    (dict(landing_signals=_SIG((), ("SID",))),   "<html></html>",           "MATCHED",  "cookie_signal"),
    ({},                                         "Acme AB600",              "MATCHED",  "model_named"),
    (dict(server_headers=["lighttpd"]),        "<html></html>",           "RANKED",   "server_listed"),
    ({},                                         "<html></html>",           "UNRANKED", "nothing_declared"),
    (dict(landing_signals=_SIG(("/other.js",))), "<html></html>",           "UNRANKED", "signal_absent"),
    (dict(auth_strategies=["none"]),             '<input type="password">', "LOST",     "login_form_on_no_auth"),
]
# fmt: on


@pytest.mark.parametrize(
    ("config", "page", "outcome", "case_id"), ENTRY_OUTCOME_CASES, ids=[c[-1] for c in ENTRY_OUTCOME_CASES]
)
def test_grade_har_entry_outcome(config: dict[str, Any], page: str, outcome: str, case_id: str) -> None:
    entries = _hop_entries()
    entries[1]["response"]["content"]["text"] = page
    entry = _own(**config)
    catalog = [entry, OTHER, STRANGER]

    result = grade_har("acme/ab600", "modem.har", entries, entry, catalog, {"h"})

    assert result.entry_outcome == outcome


def test_grade_har_without_a_landing_reply_has_no_entry_outcome() -> None:
    result = grade_har("acme/ab600", "modem.har", [_entry("http://h/status.html")], ENTRY, CATALOG, {"h"})

    assert result.entry_outcome == "NOT_TESTABLE"


def test_report_lists_lost_and_unranked_entries_with_what_the_config_declared() -> None:
    results = [
        _result("a/one", "NO_HIT", entry_outcome="MATCHED", candidates=5, tier_1=1, observation=OBSERVATION),
        _result(
            "b/two",
            "NO_HIT",
            entry_outcome="UNRANKED",
            candidates=9,
            observation=OBSERVATION,
            declared=["/login.cgi", "SID"],
            reply=Reply(["/a.js", "/b.js"], ["PHPSESSID"], "lighttpd"),
        ),
        _result("c/three", "NO_HIT", entry_outcome="LOST", candidates=4, observation=OBSERVATION),
    ]

    report = render_detection_report(results)

    assert "MATCHED 1  RANKED 0  UNRANKED 1  LOST 1" in report
    assert "mean 6.0" in report and "tier 1 mean 0.3" in report
    assert "declared /login.cgi, SID; the reply points at 2 paths, cookies: PHPSESSID, server: lighttpd" in report
    assert "LOST (a real modem removed" in report and "c/three" in report
    assert "a/one (modem.har): declared" not in report


# ---------------------------------------------------------------------------
# Info page (DETECTION_SPEC.md § Info page)
# ---------------------------------------------------------------------------


def _twin(model: str, path: str) -> ModemSummary:
    return ModemSummary(
        manufacturer="Acme",
        model=model,
        path=Path(path),
        auth_strategies=["none"],
        landing_signals=_SIG(("/app.js",)),
        info_paths=["/app.js", "/info.cgi"],
    )


def _info(*, body: str = "Model AB700", status: int = 200, cookie: bool = False) -> dict[str, Any]:
    entry = _entry("http://h/info.cgi", status=status, body=body)
    if cookie:
        entry["request"]["headers"] = [{"name": "Cookie", "value": "SID=1"}]
    return entry


# ┌──────────────────────────────────────┬──────────┬─────────────────┬──────────────┐
# │ HAR records /info.cgi                │ recorded │ info page names │ first        │
# ├──────────────────────────────────────┼──────────┼─────────────────┼──────────────┤
# │ credential-free, 200, names the entry│ yes      │ the entry       │ the entry    │
# │ only with a Cookie                   │ no       │ -               │ catalog order│
# │ not at all                           │ no       │ -               │ catalog order│
# │ credential-free, not 200             │ yes      │ -               │ catalog order│
# └──────────────────────────────────────┴──────────┴─────────────────┴──────────────┘
#
# fmt: off
INFO_PAGE_CASES = [
    ([_info()],             True,  ["acme/ab700"], "acme/ab700", "names_own"),
    ([_info(cookie=True)],  False, [],             "acme/ab600", "cookie_sent"),
    ([],                    False, [],             "acme/ab600", "not_recorded"),
    ([_info(status=302)],   True,  [],             "acme/ab600", "not_200"),
]
# fmt: on


@pytest.mark.parametrize(
    ("extra", "recorded", "named", "first", "case_id"), INFO_PAGE_CASES, ids=[c[-1] for c in INFO_PAGE_CASES]
)
def test_grade_har_reads_the_info_page(
    extra: list[dict[str, Any]], recorded: bool, named: list[str], first: str, case_id: str
) -> None:
    a, b = _twin("AB600", "acme/ab600"), _twin("AB700", "acme/ab700")
    entries = [_entry("http://h/", body='<script src="/app.js">'), *extra]

    result = grade_har("acme/ab700", "modem.har", entries, b, [a, b], {"h"})

    assert result.info_path == "/info.cgi"
    assert result.info_recorded is recorded
    assert [str(p) for p in result.info_models] == named
    assert result.match is not None
    assert str((result.match.models or [a])[0].path) == first


def test_report_counts_info_pages_and_lists_each() -> None:
    results = [
        _result(
            "a/one", "EXACT", entry_path=Path("a/one"), info_path="/i", info_recorded=True, info_models=[Path("a/one")]
        ),
        _result("b/two", "EXACT", info_path="/i"),
        _result("c/three", "EXACT"),
    ]

    report = render_detection_report(results)

    assert "Info page: called for 2, recorded credential-free 1, named its own entry 1" in report
    assert "a/one (modem.har): /i names one" in report
    assert "b/two (modem.har): /i not recorded credential-free" in report


# ---------------------------------------------------------------------------
# Standing (INTAKE_PIPELINE.md § Standing)
# ---------------------------------------------------------------------------


def _cand(summary: ModemSummary, tier: int, named: bool = False) -> Candidate:
    return Candidate(summary, tier, named=named)


# ┌───────────────────────────────────────────┬─────────────┬──────────────────┬──────┬───────┐
# │ candidates (own = AB600)                  │ standing    │ group            │ tied │ ahead │
# ├───────────────────────────────────────────┼─────────────┼──────────────────┼──────┼───────┤
# │ own named, others tier 2                  │ SINGLED_OUT │ tier 1 named     │ 0    │ 0     │
# │ own and another both named                │ TIED        │ tier 1 named     │ 1    │ 0     │
# │ own by signal, another by signal          │ TIED        │ tier 1 by signal │ 1    │ 0     │
# │ own by signal, another named              │ OUTRANKED   │ tier 1 by signal │ 0    │ 1     │
# │ own tier 2, another tier 1                │ OUTRANKED   │ tier 2           │ 0    │ 1     │
# │ own alone in tier 3                       │ NO_TIER_1   │ tier 3           │ 0    │ 0     │
# │ own and another in tier 2, none in tier 1 │ NO_TIER_1   │ tier 2           │ 1    │ 0     │
# │ own removed                               │ LOST        │ -                │ 0    │ 0     │
# └───────────────────────────────────────────┴─────────────┴──────────────────┴──────┴───────┘
#
# fmt: off
STANDING_CASES = [
    ([_cand(ENTRY, 1, True),  _cand(OTHER, 2)],          "SINGLED_OUT", "tier 1 named",   0, 0, "named_alone"),
    ([_cand(ENTRY, 1, True),  _cand(OTHER, 1, True)],    "TIED",      "tier 1 named",     1, 0, "both_named"),
    ([_cand(ENTRY, 1),        _cand(OTHER, 1)],          "TIED",      "tier 1 by signal", 1, 0, "both_by_signal"),
    ([_cand(OTHER, 1, True),  _cand(ENTRY, 1)],          "OUTRANKED", "tier 1 by signal", 0, 1, "other_named"),
    ([_cand(OTHER, 1),        _cand(ENTRY, 2)],          "OUTRANKED", "tier 2",           0, 1, "other_tier_1"),
    ([_cand(ENTRY, 3)],                                  "NO_TIER_1", "tier 3",           0, 0, "alone_in_tier_3"),
    ([_cand(ENTRY, 2),        _cand(OTHER, 2)],          "NO_TIER_1", "tier 2",           1, 0, "tied_in_tier_2"),
    ([_cand(OTHER, 1)],                                  "LOST",      None,               0, 0, "removed"),
]
# fmt: on


@pytest.mark.parametrize(
    ("candidates", "standing", "group", "tied", "ahead", "case_id"),
    STANDING_CASES,
    ids=[c[-1] for c in STANDING_CASES],
)
def test_grade_standing(
    candidates: list[Candidate], standing: str, group: str | None, tied: int, ahead: int, case_id: str
) -> None:
    graded = grade_standing(candidates, ENTRY)

    assert (graded[0], graded[1], len(graded[2]), len(graded[3])) == (standing, group, tied, ahead)


def test_grade_standing_matches_the_entry_by_path_not_by_equality() -> None:
    twin = ModemSummary(manufacturer="Acme", model="AB600", path=Path("acme/ab600-twin"))

    assert grade_standing([_cand(twin, 1, True)], ENTRY)[0] == "LOST"


def test_grade_har_grades_standing_from_the_final_candidates() -> None:
    entries = [_entry("http://h/", body="Acme AB700 login")]

    result = grade_har("acme/ab600", "modem.har", entries, ENTRY, CATALOG, {"h"})

    assert result.standing == "OUTRANKED"
    assert [s.path for s in result.ahead] == [Path("acme/ab700")]


def test_report_prints_each_standing_and_one_line_per_har() -> None:
    results = [
        _result("a/one", "EXACT", standing="SINGLED_OUT", group="tier 1 named"),
        _result("b/two", "MAKER_ONLY", standing="OUTRANKED", group="tier 1 by signal", ahead=[STRANGER], tied=[OTHER]),
        _result("c/three", "NOT_TESTABLE"),
    ]

    report = render_detection_report(results)

    assert "Standing: SINGLED_OUT 1  TIED 0  OUTRANKED 1  NO_TIER_1 0  LOST 0  NOT_TESTABLE 1" in report
    assert "a/one (modem.har): SINGLED_OUT in tier 1 named" in report
    assert "b/two (modem.har): OUTRANKED in tier 1 by signal; behind Bolt ZZ1; tied with 1: Acme AB700" in report
    assert "c/three (modem.har): NOT_TESTABLE" in report


def test_detection_scorecard_records_each_standing() -> None:
    results = [_result("a/one", "EXACT", standing="OUTRANKED", ahead=[STRANGER], tied=[OTHER])]

    block = detection_scorecard(results, [])

    assert block["standing_summary"]["OUTRANKED"] == 1
    assert block["hars"][0]["standing"] == "OUTRANKED"
    assert block["hars"][0]["ahead"] == ["bolt/zz1"]
    assert block["hars"][0]["tied"] == 1


def test_standing_summary_heads_with_every_count_and_lists_hars_not_singled_out() -> None:
    results = [
        _result("a/one", "EXACT", standing="SINGLED_OUT"),
        _result("b/two", "MAKER_ONLY", standing="OUTRANKED", ahead=[STRANGER], tied=[OTHER]),
    ]

    summary = render_standing_summary(results)

    assert summary.startswith("## Auto-detect standing: SINGLED_OUT **1** · TIED **0** · OUTRANKED **1**")
    assert "| b/two | modem.har | OUTRANKED | Bolt ZZ1 | 1 |" in summary
    assert "a/one" not in summary
