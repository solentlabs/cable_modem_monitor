"""Tests for orchestration/collector.py event emission."""

from __future__ import annotations

from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch

import pytest
import requests
from requests.cookies import RequestsCookieJar
from requests.structures import CaseInsensitiveDict
from solentlabs.cable_modem_monitor_core.auth.base import AuthFailureMode, AuthResult, LoginPageDrift
from solentlabs.cable_modem_monitor_core.auth.form import _login_page_drift
from solentlabs.cable_modem_monitor_core.models.modem_config.auth import FormAuth
from solentlabs.cable_modem_monitor_core.orchestration.actions.base import ActionResult
from solentlabs.cable_modem_monitor_core.orchestration.events import (
    AuthFailed,
    AuthSucceeded,
    CollectionComplete,
    ConnectionFailedDuringLoad,
    EventLevel,
    HnapConnectionFailed,
    HnapIncompleteResponse as HnapIncompleteResponseEvent,
    HnapLoadError,
    HnapSessionExpired,
    HnapSessionRefused,
    HttpStatusError,
    LoginPageDriftDetected,
    LogoutExecuted,
    LogoutFailed,
    ParseError,
    ResourceDecodeError as ResourceDecodeErrorEvent,
    ResourceFetched,
    ResourceLoadError as ResourceLoadErrorEvent,
    SessionCleared,
    SessionReused,
    StubPageDetected,
)
from solentlabs.cable_modem_monitor_core.orchestration.signals import CollectorSignal

from tests._helpers import load_fixture

from .event_capture import assert_event_emitted, capture_events

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_URL = "http://192.168.100.1"
_MODEL = "SB8200"


def _make_modem_config(
    *,
    model: str = _MODEL,
    transport: str = "http",
    auth=None,
    actions=None,
    session_config=None,
    timeout: int = 10,
) -> MagicMock:
    cfg = MagicMock()
    cfg.model = model
    cfg.transport = transport
    cfg.auth = auth if auth is not None else MagicMock(strategy="form", cookie_name="", token_prefix="")
    cfg.actions = actions
    cfg.session = session_config
    cfg.timeout = timeout
    return cfg


def _make_collector(modem_config=None):
    """Build a ModemDataCollector with all external I/O mocked out."""
    from solentlabs.cable_modem_monitor_core.orchestration.collector import ModemDataCollector

    if modem_config is None:
        modem_config = _make_modem_config()

    parser_config = MagicMock()
    post_processor = None

    with (
        patch("solentlabs.cable_modem_monitor_core.orchestration.collector.create_auth_manager") as mock_cam,
        patch("solentlabs.cable_modem_monitor_core.orchestration.collector.create_session") as mock_cs,
        patch("solentlabs.cable_modem_monitor_core.orchestration.collector.ModemParserCoordinator") as mock_coord,
    ):
        mock_cs.return_value = MagicMock(spec=requests.Session)
        auth_manager = MagicMock()
        # Real enum member, not a bare mock: the collector renders its
        # 401/403 hint from this, and the mode is a closed set.
        auth_manager.auth_failure_mode.return_value = AuthFailureMode.CREDENTIALS_SUSPECT
        # The collector asks the manager these (ARCHITECTURE § Auth manager
        # hooks); a bare mock would answer truthy and read as a live session.
        # Default: valid once a login produced a context. A test that needs a
        # context but an invalid session says so on the stub.
        auth_manager.session_is_valid.side_effect = lambda _session, context: context is not None
        auth_manager.loader_url_token.return_value = ("", "")
        mock_cam.return_value = auth_manager
        mock_coord.return_value = MagicMock()
        collector = ModemDataCollector(
            modem_config,
            parser_config,
            post_processor,
            _BASE_URL,
            username="admin",
            password="secret",
        )

    # requests.Session.cookies and .headers are instance attrs set in
    # Session.__init__, so they're absent from the spec'd mock. Set real ones so
    # clear_session() and cookie-presence checks work without AttributeError.
    collector._session.cookies = RequestsCookieJar()
    collector._session.headers = CaseInsensitiveDict()

    return collector


def _authenticated_collector():
    """Build a collector whose auth phase succeeds, so execute() reaches the load phase."""
    collector = _make_collector()
    auth_result = MagicMock(success=True, response=None, response_url=None, auth_context=MagicMock())
    cast(MagicMock, collector._auth_manager).authenticate.return_value = auth_result
    collector._auth_context = MagicMock()
    return collector


_FIXTURES = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# SessionReused
# ---------------------------------------------------------------------------


def test_session_reused_emitted_when_session_valid():
    collector = _make_collector()
    collector._auth_context = MagicMock()  # makes session_is_valid return True
    collector._last_auth_result = MagicMock(success=True)
    collector._modem_config.transport = "basic"
    collector._modem_config.auth = MagicMock(strategy="basic", cookie_name="")

    with capture_events() as events:
        collector.authenticate()

    assert_event_emitted(events, SessionReused, model=_MODEL)


# ---------------------------------------------------------------------------
# AuthSucceeded
# ---------------------------------------------------------------------------


def _fresh_login_collector(response_url: str = "/status.html"):
    """Collector whose authenticate() always takes the fresh-login branch.

    The manager reports the session invalid on every call, so repeat calls
    re-authenticate instead of short-circuiting on reuse.
    """
    collector = _make_collector()
    collector._auth_context = None
    session_is_valid = cast(MagicMock, collector._auth_manager).session_is_valid
    session_is_valid.side_effect = None
    session_is_valid.return_value = False

    resp = MagicMock()
    resp.status_code = 200
    resp.url = _BASE_URL
    auth_result = MagicMock()
    auth_result.success = True
    auth_result.response = resp
    auth_result.response_url = response_url
    auth_result.auth_context = MagicMock()

    cast(MagicMock, collector._auth_manager).authenticate.return_value = auth_result
    return collector


def test_fresh_login_forgets_the_previous_logins_derived_values():
    """Each login starts with no derived values, so only the current login's are scrubbed."""
    collector = _fresh_login_collector()
    manager = cast(MagicMock, collector._auth_manager)
    order: list[str] = []
    manager.reset_derived_secrets.side_effect = lambda: order.append("reset")
    manager.authenticate.side_effect = lambda *a, **k: order.append("login") or manager.authenticate.return_value

    collector.authenticate()

    assert order == ["reset", "login"]


def test_collector_scrub_secrets_covers_password_and_derived_values():
    """The public scrub (used by the HA custom config report) removes both kinds of secret."""
    collector = _make_collector()
    cast(MagicMock, collector._auth_manager).derived_secrets.return_value = frozenset({"c2VjcmV0"})

    assert collector.scrub_secrets("pw secret, b64 c2VjcmV0") == "pw [REDACTED], b64 [DERIVED, len=8]"


def _only_auth_succeeded(events) -> AuthSucceeded:
    return next(e for e in events if isinstance(e, AuthSucceeded))


def test_auth_succeeded_emitted_on_successful_auth():
    collector = _fresh_login_collector()

    with capture_events() as events:
        collector.authenticate()

    assert_event_emitted(events, AuthSucceeded, model=_MODEL)


def test_auth_succeeded_first_login_is_info():
    """First successful login is the setup-confirmation line (ORCHESTRATION_SPEC § Log Level Tiers)."""
    collector = _fresh_login_collector()

    with capture_events() as events:
        collector.authenticate()

    assert _only_auth_succeeded(events).level == EventLevel.INFO


def test_auth_succeeded_relogin_is_debug():
    """Every login after the first is steady state, so it drops to DEBUG."""
    collector = _fresh_login_collector()
    collector.authenticate()

    with capture_events() as events:
        collector.authenticate()

    assert _only_auth_succeeded(events).level == EventLevel.DEBUG


def test_auth_succeeded_carries_response_url():
    """response_url is the only field that tells an accepted form login from a refused one."""
    collector = _fresh_login_collector(response_url="/login.html")

    with capture_events() as events:
        collector.authenticate()

    assert _only_auth_succeeded(events).response_url == "/login.html"


# ---------------------------------------------------------------------------
# LoginPageDriftDetected — WARNING the first time a drift is seen, DEBUG after
# ---------------------------------------------------------------------------

_MISMATCH_A = LoginPageDrift("action_mismatch", "http://h/goform/login", "http://h/goform/login?id=")
_MISMATCH_B = LoginPageDrift("action_mismatch", "http://h/goform/login", "http://h/cgi-bin/login")
_TWO_FORMS = LoginPageDrift("multiple_forms", "", "2 forms")
_SELECTOR_MISS = LoginPageDrift("selector_miss", "#login", "1 form")

_W = EventLevel.WARNING
_D = EventLevel.DEBUG

# ┌───────────────────────────────┬──────────────────────────────────────┬──────────────────────────┐
# │ case                          │ findings per login                   │ levels emitted           │
# ├───────────────────────────────┼──────────────────────────────────────┼──────────────────────────┤
# │ same drift, three logins      │ A, A, A                              │ W, D, D                  │
# │ same condition, new values    │ A, B                                 │ W, W                     │
# │ a seen drift returns          │ A, B, A                              │ W, W, D                  │
# │ two conditions in one login   │ (2 forms + miss), (2 forms + miss)   │ W, W, D, D               │
# │ each condition once           │ A, 2 forms, miss                     │ W, W, W                  │
# │ no drift                      │ -, -                                 │ none                     │
# └───────────────────────────────┴──────────────────────────────────────┴──────────────────────────┘

DRIFT_LEVEL_CASES = [
    pytest.param([(_MISMATCH_A,)] * 3, [_W, _D, _D], id="same_drift_repeats"),
    pytest.param([(_MISMATCH_A,), (_MISMATCH_B,)], [_W, _W], id="new_values_warn_again"),
    pytest.param([(_MISMATCH_A,), (_MISMATCH_B,), (_MISMATCH_A,)], [_W, _W, _D], id="seen_drift_returns"),
    pytest.param([(_TWO_FORMS, _SELECTOR_MISS)] * 2, [_W, _W, _D, _D], id="two_conditions_one_login"),
    pytest.param([(_MISMATCH_A,), (_TWO_FORMS,), (_SELECTOR_MISS,)], [_W, _W, _W], id="each_condition_once"),
    pytest.param([(), ()], [], id="no_drift"),
]


def _drift_collector(findings_per_login: list[tuple[LoginPageDrift, ...]], *, success: bool = True):
    """Collector that logs in afresh on every call, each login reporting the next findings."""
    collector = _fresh_login_collector()
    cast(MagicMock, collector._auth_manager).authenticate.side_effect = [
        AuthResult(success=success, error="" if success else "refused", login_page_drift=f) for f in findings_per_login
    ]
    return collector


@pytest.mark.parametrize("findings_per_login,expected_levels", DRIFT_LEVEL_CASES)
def test_login_page_drift_levels(findings_per_login, expected_levels):
    """Each distinct drift warns once per collector lifetime, then drops to DEBUG."""
    collector = _drift_collector(findings_per_login)

    with capture_events() as events:
        for _ in findings_per_login:
            collector.authenticate()

    drift = [e for e in events if isinstance(e, LoginPageDriftDetected)]
    assert [e.level for e in drift] == expected_levels
    assert all(e.model == _MODEL for e in drift)


def _token_page(token: str) -> str:
    return f"<html><body><form action='/goform/login?id={token}'></form></body></html>"


def test_rotating_action_token_warns_once():
    """A #189-shaped page whose ?id changes every load is one drift: one WARNING, then DEBUG, no token kept."""
    config = FormAuth(strategy="form", action="/goform/login", login_page="/")
    tokens = ["1740525841", "1740529999"]
    findings = [_login_page_drift(_token_page(t), config, "http://h/", "http://h/goform/login") for t in tokens]
    collector = _drift_collector(findings)

    with capture_events() as events:
        for _ in tokens:
            collector.authenticate()

    drift = [e for e in events if isinstance(e, LoginPageDriftDetected)]
    assert [e.level for e in drift] == [_W, _D]
    assert len(collector._login_page_drift_warned) == 1
    reported = repr(collector.login_page_drift) + repr([vars(e) for e in drift])
    assert not any(t in reported for t in tokens)
    assert collector.login_page_drift == (
        LoginPageDrift("action_mismatch", "http://h/goform/login", "http://h/goform/login?id="),
    )


def test_login_page_drift_reported_on_failed_login():
    """A refused login still reports the drift the page showed."""
    collector = _drift_collector([(_MISMATCH_A,)], success=False)

    with capture_events() as events:
        collector.authenticate()

    assert_event_emitted(
        events,
        LoginPageDriftDetected,
        condition="action_mismatch",
        configured=_MISMATCH_A.configured,
        observed=_MISMATCH_A.observed,
        level=_W,
    )


def test_login_page_drift_is_the_latest_logins():
    """Diagnostics read the findings of the most recent login, so a healed page clears them."""
    collector = _drift_collector([(_TWO_FORMS,), ()])

    collector.authenticate()
    assert collector.login_page_drift == (_TWO_FORMS,)
    collector.authenticate()
    assert collector.login_page_drift == ()


# ---------------------------------------------------------------------------
# AuthFailed — connection error (no response)
# ---------------------------------------------------------------------------


def test_auth_failed_emitted_on_connection_error():
    collector = _make_collector()
    collector._auth_context = None
    collector._modem_config.auth = MagicMock(strategy="form", cookie_name="sessionid")
    collector._session.cookies = RequestsCookieJar()

    with (
        capture_events() as events,
        patch.object(
            collector._auth_manager,
            "authenticate",
            side_effect=requests.ConnectionError("refused"),
        ),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, AuthFailed, model=_MODEL)
    event = next(e for e in events if isinstance(e, AuthFailed))
    assert event.method is None
    assert event.url is None
    assert event.level == EventLevel.WARNING


# ---------------------------------------------------------------------------
# AuthFailed — bad response (auth strategy returned failure)
# ---------------------------------------------------------------------------


def test_auth_failed_emitted_with_response_fields():
    collector = _make_collector()
    collector._auth_context = None
    collector._modem_config.auth = MagicMock(strategy="form", cookie_name="sessionid")
    collector._session.cookies = RequestsCookieJar()

    mock_request = MagicMock()
    mock_request.method = "POST"
    mock_response = MagicMock()
    mock_response.request = mock_request
    mock_response.url = f"{_BASE_URL}/login"
    mock_response.status_code = 200
    mock_response.headers = {"Content-Type": "text/html"}
    mock_response.text = "<html>Login failed</html>"

    auth_result = MagicMock()
    auth_result.success = False
    auth_result.response = mock_response
    auth_result.error = "wrong credentials"

    cast(MagicMock, collector._auth_manager).authenticate.return_value = auth_result

    with capture_events() as events:
        collector.execute()

    assert_event_emitted(events, AuthFailed, model=_MODEL)
    event = next(e for e in events if isinstance(e, AuthFailed))
    assert event.method == "POST"
    assert event.status_code == 200


# ---------------------------------------------------------------------------
# HttpStatusError (401/403 on resource)
# ---------------------------------------------------------------------------


def test_http_status_error_emitted_on_401():
    from solentlabs.cable_modem_monitor_core.loaders.http import ResourceLoadError as LoaderResourceLoadError

    collector = _authenticated_collector()

    with (
        capture_events() as events,
        patch.object(
            collector,
            "_load_resources",
            side_effect=LoaderResourceLoadError("401", status_code=401, path="/status.html"),
        ),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, HttpStatusError, model=_MODEL)
    event = next(e for e in events if isinstance(e, HttpStatusError))
    assert event.status_code == 401
    assert event.path == "/status.html"
    assert event.level == EventLevel.WARNING


def test_http_status_error_401_carries_wire_detail():
    """A 401 must surface the modem's response body and the request we sent (#120)."""
    from solentlabs.cable_modem_monitor_core.loaders.http import ResourceLoadError as LoaderResourceLoadError

    collector = _authenticated_collector()
    fixture = load_fixture(_FIXTURES / "http_401_wire_detail.json")
    expected = fixture["_expected"]

    with (
        capture_events() as events,
        patch.object(
            collector,
            "_load_resources",
            side_effect=LoaderResourceLoadError("401", **fixture["_load_error"]),
        ),
    ):
        collector.execute()

    event = next(e for e in events if isinstance(e, HttpStatusError))
    assert event.response_body == expected["response_body"]
    assert event.content_type == expected["content_type"]
    assert event.request_line == expected["request_line"]


def test_http_status_error_401_scrubs_password_from_body():
    """The 401 body is modem-controlled text; scrub credentials before logging."""
    from solentlabs.cable_modem_monitor_core.loaders.http import ResourceLoadError as LoaderResourceLoadError

    fixture = load_fixture(_FIXTURES / "http_401_body_echoes_password.json")
    collector = _authenticated_collector()
    collector._password = fixture["_password"]

    with (
        capture_events() as events,
        patch.object(
            collector,
            "_load_resources",
            side_effect=LoaderResourceLoadError("401", **fixture["_load_error"]),
        ),
    ):
        collector.execute()

    event = next(e for e in events if isinstance(e, HttpStatusError))
    assert event.response_body == fixture["_expected"]["response_body"]


# ---------------------------------------------------------------------------
# ResourceLoadError event (non-auth load failure)
# ---------------------------------------------------------------------------


def test_resource_load_error_event_emitted():
    from solentlabs.cable_modem_monitor_core.loaders.http import ResourceLoadError as LoaderResourceLoadError

    collector = _make_collector()
    collector._auth_context = MagicMock()

    with (
        capture_events() as events,
        patch.object(
            collector,
            "_load_resources",
            side_effect=LoaderResourceLoadError("timeout", status_code=None, path="/data.html"),
        ),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, ResourceLoadErrorEvent, model=_MODEL)
    event = next(e for e in events if isinstance(e, ResourceLoadErrorEvent))
    assert event.level == EventLevel.WARNING


# ---------------------------------------------------------------------------
# ConnectionFailedDuringLoad
# ---------------------------------------------------------------------------


def test_connection_failed_during_load_emitted():
    collector = _make_collector()
    collector._auth_context = MagicMock()

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", side_effect=requests.ConnectionError("refused")),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, ConnectionFailedDuringLoad, model=_MODEL)
    event = next(e for e in events if isinstance(e, ConnectionFailedDuringLoad))
    assert event.level == EventLevel.WARNING


# ---------------------------------------------------------------------------
# CollectionComplete
# ---------------------------------------------------------------------------


def _collecting_collector():
    """Collector whose execute() reaches CollectionComplete without I/O."""
    collector = _make_collector()
    collector._auth_context = MagicMock()
    return collector


def _run_collections(collector, count: int):
    """Run execute() `count` times; return (events, result) from the last run only."""
    modem_data = {"downstream": [1, 2, 3], "upstream": [1, 2]}
    with (
        patch.object(collector, "_load_resources", return_value=(modem_data, [])),
        patch.object(collector, "_run_parse_phase", return_value=modem_data),
        patch.object(collector, "_execute_logout_if_needed"),
    ):
        for _ in range(count - 1):
            collector.execute()
        with capture_events() as events:
            result = collector.execute()
    return events, result


def _only_collection_complete(events) -> CollectionComplete:
    return next(e for e in events if isinstance(e, CollectionComplete))


def test_collection_complete_emitted_on_success():
    collector = _collecting_collector()

    events, result = _run_collections(collector, 1)

    assert result.success is True
    assert_event_emitted(events, CollectionComplete, model=_MODEL)
    event = _only_collection_complete(events)
    assert event.ds_count == 3
    assert event.us_count == 2
    assert event.elapsed_ms >= 0


def test_collection_complete_first_collection_is_info():
    """First completed collection confirms the poll returned data (ORCHESTRATION_SPEC § Logging Contract)."""
    collector = _collecting_collector()

    events, _result = _run_collections(collector, 1)

    assert _only_collection_complete(events).level == EventLevel.INFO


def test_collection_complete_subsequent_is_debug():
    """Every collection after the first is steady state, so it drops to DEBUG."""
    collector = _collecting_collector()

    events, _result = _run_collections(collector, 2)

    assert _only_collection_complete(events).level == EventLevel.DEBUG


# ---------------------------------------------------------------------------
# HNAP errors
# ---------------------------------------------------------------------------


def test_hnap_connection_failed_emitted():
    from solentlabs.cable_modem_monitor_core.loaders.hnap import HNAPLoadError

    collector = _make_collector(_make_modem_config(transport="hnap"))
    collector._auth_context = MagicMock(private_key="key")
    collector._session.cookies = RequestsCookieJar()  # no uid → session_is_valid False → full auth path

    exc = HNAPLoadError("connection refused")
    exc.__cause__ = requests.ConnectionError("refused")

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", side_effect=exc),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, HnapConnectionFailed, model=_MODEL)


def test_hnap_session_expired_emitted_on_reused_session():
    from solentlabs.cable_modem_monitor_core.loaders.hnap import HNAPLoadError

    collector = _make_collector(_make_modem_config(transport="hnap"))
    collector._auth_context = MagicMock(private_key="key")
    # Give the session a uid cookie so session_is_valid returns True for HNAP,
    # causing authenticate() to short-circuit and leave _session_reused = True.
    uid_jar = RequestsCookieJar()
    uid_jar.set("uid", "test-uid")
    collector._session.cookies = uid_jar

    exc = HNAPLoadError("HTTP 401", status_code=401)
    exc.__cause__ = None

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", side_effect=exc),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, HnapSessionExpired, model=_MODEL)
    event = next(e for e in events if isinstance(e, HnapSessionExpired))
    assert event.status_code == 401


def test_hnap_load_error_emitted_on_fresh_session_error():
    from solentlabs.cable_modem_monitor_core.loaders.hnap import HNAPLoadError

    collector = _make_collector(_make_modem_config(transport="hnap"))
    collector._auth_context = MagicMock(private_key="key")
    # Invalid session (for HNAP: no uid cookie) → authenticate() goes through
    # full auth path → _session_reused = False → fresh-session error path in
    # _classify_hnap_error (status_code=200 not in (401, 403)).
    collector._session.cookies = RequestsCookieJar()
    session_is_valid = cast(MagicMock, collector._auth_manager).session_is_valid
    session_is_valid.side_effect = None
    session_is_valid.return_value = False

    exc = HNAPLoadError("bad JSON", status_code=200)
    exc.__cause__ = None

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", side_effect=exc),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, HnapLoadError, model=_MODEL)


# ---------------------------------------------------------------------------
# HnapIncompleteResponse — WARNING the first time a shape is seen, DEBUG after
# ---------------------------------------------------------------------------

_INC_A = ("OK", ("GetStatusUpstreamResponse",), ("GetStatusDownstreamResponse",))
_INC_B = ("OK", ("GetStatusDownstreamResponse",), ("GetStatusUpstreamResponse",))

# ┌───────────────────────────┬───────────────┬──────────────┐
# │ case                      │ per poll      │ levels       │
# ├───────────────────────────┼───────────────┼──────────────┤
# │ same shape, three polls   │ A, A, A       │ W, D, D      │
# │ shape changes             │ A, B          │ W, W         │
# │ a seen shape returns      │ A, B, A       │ W, W, D      │
# │ complete answers          │ -, -          │ none         │
# └───────────────────────────┴───────────────┴──────────────┘

INCOMPLETE_LEVEL_CASES = [
    pytest.param([_INC_A] * 3, [_W, _D, _D], id="same_shape_repeats"),
    pytest.param([_INC_A, _INC_B], [_W, _W], id="new_shape_warns_again"),
    pytest.param([_INC_A, _INC_B, _INC_A], [_W, _W, _D], id="seen_shape_returns"),
    pytest.param([None, None], [], id="complete"),
]


@pytest.mark.parametrize("per_poll,expected_levels", INCOMPLETE_LEVEL_CASES)
def test_hnap_incomplete_levels(per_poll, expected_levels):
    """Each distinct partial answer warns once per collector lifetime, then drops to DEBUG."""
    from solentlabs.cable_modem_monitor_core.loaders import hnap as hnap_loader

    collector = _make_collector(_make_modem_config(transport="hnap", auth=MagicMock(strategy="hnap")))
    collector._auth_context = MagicMock(private_key="key")
    findings = iter(per_poll)

    def _fetch(self, _config):
        shape = next(findings)
        self.incomplete = hnap_loader.HnapIncompleteResponse(*shape) if shape else None
        return {"hnap_response": {}}

    with (
        capture_events() as events,
        patch.object(hnap_loader.HNAPLoader, "fetch", autospec=True, side_effect=_fetch),
    ):
        for _ in per_poll:
            collector._load_hnap_resources()

    emitted = [e for e in events if isinstance(e, HnapIncompleteResponseEvent)]
    assert [e.level for e in emitted] == expected_levels
    if emitted:
        assert emitted[0].result == "OK"
        assert emitted[0].missing == _INC_A[1]
        assert emitted[0].present == _INC_A[2]


# ---------------------------------------------------------------------------
# An answer holding no requested action: refused on a reused session, a load
# error on a fresh one; never logged as incomplete or parsed (UC-21c)
# ---------------------------------------------------------------------------

# ┌──────────┬─────────┬──────────────────────┬────────────┐
# │ session  │ token   │ event                │ signal     │
# ├──────────┼─────────┼──────────────────────┼────────────┤
# │ reused   │ UN-AUTH │ HnapSessionRefused   │ LOAD_AUTH  │
# │ reused   │ absent  │ HnapSessionRefused   │ LOAD_AUTH  │
# │ fresh    │ UN-AUTH │ HnapLoadError        │ LOAD_ERROR │
# └──────────┴─────────┴──────────────────────┴────────────┘
# fmt: off
EMPTY_ANSWER_CASES = [
    pytest.param(True,  "UN-AUTH", HnapSessionRefused, CollectorSignal.LOAD_AUTH,  id="reused_token"),
    pytest.param(True,  None,      HnapSessionRefused, CollectorSignal.LOAD_AUTH,  id="reused_no_token"),
    pytest.param(False, "UN-AUTH", HnapLoadError,      CollectorSignal.LOAD_ERROR, id="fresh"),
]
# fmt: on


@pytest.mark.parametrize("reused,token,event_type,signal", EMPTY_ANSWER_CASES)
def test_hnap_empty_answer(reused, token, event_type, signal):
    """The empty answer is classified by session context and never reaches the parser."""
    from solentlabs.cable_modem_monitor_core.loaders import hnap as hnap_loader

    collector = _make_collector(_make_modem_config(transport="hnap", auth=MagicMock(strategy="hnap")))
    collector._auth_context = MagicMock(private_key="key")
    if not reused:
        session_is_valid = cast(MagicMock, collector._auth_manager).session_is_valid
        session_is_valid.side_effect = None
        session_is_valid.return_value = False
    cast(MagicMock, collector._auth_manager).authenticate.return_value = AuthResult(success=True)

    with (
        capture_events() as events,
        patch.object(hnap_loader.HNAPLoader, "fetch", side_effect=hnap_loader.HNAPEmptyAnswerError(token)),
        patch.object(collector, "_parse") as parse,
    ):
        result = collector.execute()

    assert result.signal == signal
    parse.assert_not_called()
    assert not [e for e in events if isinstance(e, (HnapIncompleteResponseEvent, HnapSessionExpired))]
    emitted = [e for e in events if isinstance(e, event_type)]
    assert len(emitted) == 1
    if event_type is HnapSessionRefused:
        assert emitted[0].result == token
        assert "session expired" not in (result.error or "")


# ---------------------------------------------------------------------------
# ParseError
# ---------------------------------------------------------------------------


def test_parse_error_emitted():
    collector = _make_collector()
    collector._auth_context = MagicMock()

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", return_value=({}, [])),
        patch.object(collector, "_parse", side_effect=ValueError("unexpected structure")),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, ParseError, model=_MODEL)
    event = next(e for e in events if isinstance(e, ParseError))
    assert "unexpected structure" in event.reason
    assert event.level == EventLevel.WARNING


# ---------------------------------------------------------------------------
# StubPageDetected
# ---------------------------------------------------------------------------


def test_stub_page_detected_emitted_on_zero_fulfillment():
    from solentlabs.cable_modem_monitor_core.parsers.diagnostics import AnchorCount, ParseDiagnostics

    collector = _make_collector()
    collector._auth_context = MagicMock()

    diagnostics = MagicMock(spec=ParseDiagnostics)
    diagnostics.has_zero_fulfillment = True
    diagnostics.zero_fulfillment_resources = ["/status.html"]
    diagnostics.by_resource = {"/status.html": AnchorCount(fulfilled=0, expected=5)}

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", return_value=({"status.html": MagicMock()}, [])),
        patch.object(collector, "_parse", return_value=({"downstream": []}, diagnostics)),
    ):
        result = collector.execute()

    assert result.success is False
    assert_event_emitted(events, StubPageDetected, model=_MODEL)
    event = next(e for e in events if isinstance(e, StubPageDetected))
    assert event.anchors_found == 0
    assert event.anchors_expected == 5
    assert event.level == EventLevel.WARNING


# ---------------------------------------------------------------------------
# Logout events
# ---------------------------------------------------------------------------


def _make_collector_with_logout(logout_action=True):
    cfg = _make_modem_config()
    cfg.session = MagicMock()
    if logout_action:
        cfg.actions = MagicMock()
        cfg.actions.logout = MagicMock()
    else:
        cfg.actions = None
    return _make_collector(cfg)


@pytest.mark.parametrize(
    "action_result, accepted",
    [
        pytest.param(ActionResult(success=True, message="Action completed with status 200"), True, id="accepted"),
        pytest.param(ActionResult(success=False, message="Action refused with status 403"), False, id="refused"),
    ],
)
def test_logout_events_follow_the_action_result(action_result, accepted):
    """A refused logout emits LogoutFailed and leaves the session alone."""
    collector = _make_collector_with_logout()
    collector._auth_context = MagicMock()

    modem_data = {"downstream": [], "upstream": []}

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", return_value=(modem_data, [])),
        patch.object(collector, "_run_parse_phase", return_value=modem_data),
        patch(
            "solentlabs.cable_modem_monitor_core.orchestration.collector.execute_action",
            return_value=action_result,
        ),
    ):
        collector.execute()

    if accepted:
        assert_event_emitted(events, LogoutExecuted, model=_MODEL)
        assert any(isinstance(e, SessionCleared) for e in events)
        assert collector.session_is_valid is False
        return

    assert_event_emitted(events, LogoutFailed, model=_MODEL)
    assert not any(isinstance(e, LogoutExecuted) for e in events)
    assert not any(isinstance(e, SessionCleared) for e in events)
    failure = next(e for e in events if isinstance(e, LogoutFailed))
    assert failure.reason == action_result.message
    # The modem still holds the session, so the cookie has to stay.
    assert collector.session_is_valid is True


def test_logout_failed_emitted_on_exception():
    collector = _make_collector_with_logout()
    collector._auth_context = MagicMock()

    modem_data = {"downstream": [], "upstream": []}

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", return_value=(modem_data, [])),
        patch.object(collector, "_run_parse_phase", return_value=modem_data),
        patch(
            "solentlabs.cable_modem_monitor_core.orchestration.collector.execute_action",
            side_effect=RuntimeError("action failed"),
        ),
    ):
        collector.execute()

    assert_event_emitted(events, LogoutFailed, model=_MODEL)
    assert not any(isinstance(e, LogoutExecuted) for e in events)
    event = next(e for e in events if isinstance(e, LogoutFailed))
    assert event.level == EventLevel.WARNING


# ---------------------------------------------------------------------------
# ResourceFetched
# ---------------------------------------------------------------------------


def test_resource_fetched_emitted_per_page():
    from solentlabs.cable_modem_monitor_core.orchestration.models import ResourceFetch

    collector = _make_collector()
    collector._auth_context = MagicMock()

    fetches = [
        ResourceFetch(path="/status.html", duration_ms=45.0, size_bytes=2048, status_code=200),
        ResourceFetch(path="/connection.html", duration_ms=32.0, size_bytes=1024, status_code=200),
    ]
    modem_data = {"downstream": [], "upstream": []}

    with (
        capture_events() as events,
        patch.object(collector, "_load_resources", return_value=(modem_data, fetches)),
        patch.object(collector, "_run_parse_phase", return_value=modem_data),
        patch.object(collector, "_execute_logout_if_needed"),
    ):
        result = collector.execute()

    assert result.success is True
    fetched = [e for e in events if isinstance(e, ResourceFetched)]
    assert len(fetched) == 2
    assert fetched[0].path == "/status.html"
    assert fetched[0].elapsed_ms == 45.0
    assert fetched[0].status_code == 200
    assert fetched[0].level == EventLevel.DEBUG


# ---------------------------------------------------------------------------
# ResourceDecodeError
# ---------------------------------------------------------------------------


def test_resource_decode_error_emitted():
    from solentlabs.cable_modem_monitor_core.auth.base import AuthResult

    collector = _make_collector()

    mock_loader = MagicMock()
    mock_loader.fetch.return_value = {}
    mock_loader.resource_fetches = []
    mock_loader.decode_errors = [("/status.html", "json", "invalid JSON")]

    with (
        capture_events() as events,
        patch(
            "solentlabs.cable_modem_monitor_core.orchestration.collector.HTTPResourceLoader",
            return_value=mock_loader,
        ),
        patch(
            "solentlabs.cable_modem_monitor_core.orchestration.collector.collect_fetch_targets",
            return_value=[],
        ),
    ):
        collector._load_http_resources(AuthResult(success=True))

    assert_event_emitted(events, ResourceDecodeErrorEvent, model=_MODEL)
    event = next(e for e in events if isinstance(e, ResourceDecodeErrorEvent))
    assert event.path == "/status.html"
    assert event.fmt == "json"
    assert event.reason == "invalid JSON"
    assert event.level == EventLevel.WARNING
