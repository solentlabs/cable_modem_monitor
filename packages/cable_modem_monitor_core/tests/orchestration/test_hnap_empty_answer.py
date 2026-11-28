"""An HNAP answer with no data on a reused session, from the wire to the snapshot (UC-21c).

The collector's classification and the orchestrator's retry are each
tested against a mocked neighbour. This joins them: real collector,
loader, auth manager, parser and orchestrator, with only
``requests.Session.post`` scripted. It pins what the user sees, how
many requests the poll sends (one retry, never a login loop), that the
retry goes out on a new ``requests.Session`` (a new connection, as a
reload opens), and that the breaker never counts it.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from solentlabs.cable_modem_monitor_core.models.modem_config.auth import HnapAuth
from solentlabs.cable_modem_monitor_core.models.parser_config.common import ChannelMapping
from solentlabs.cable_modem_monitor_core.models.parser_config.config import ParserConfig
from solentlabs.cable_modem_monitor_core.models.parser_config.hnap import HNAPSection
from solentlabs.cable_modem_monitor_core.orchestration.collector import ModemDataCollector
from solentlabs.cable_modem_monitor_core.orchestration.models import ConnectionStatus
from solentlabs.cable_modem_monitor_core.orchestration.orchestrator import Orchestrator

_DS = {"GetStatusDownstreamResponse": {"DownstreamChannel": "1^Locked"}}
_US = {"GetStatusUpstreamResponse": {"UpstreamChannel": "1^Locked"}}

# Wire answers, by name. A login is two POSTs: challenge, then login.
_LOGIN = ("challenge", "login")
_ANSWERS: dict[str, dict[str, Any]] = {
    "challenge": {
        "LoginResponse": {"Challenge": "c", "PublicKey": "p", "Cookie": "uid-1", "LoginResult": "OK"},
    },
    "login": {"LoginResponse": {"LoginResult": "OK"}},
    "data": {"GetMultipleHNAPsResponse": {"GetMultipleHNAPsResult": "OK", **_DS, **_US}},
    "partial": {"GetMultipleHNAPsResponse": {"GetMultipleHNAPsResult": "OK", **_DS}},
    "empty": {"GetMultipleHNAPsResponse": {"GetMultipleHNAPsResult": "UN-AUTH"}},
}


def _section(response_key: str, data_key: str) -> HNAPSection:
    return HNAPSection(
        format="hnap",
        response_key=response_key,
        data_key=data_key,
        record_delimiter="|+|",
        field_delimiter="^",
        fields=[
            ChannelMapping(index=0, field="channel_id", type="integer"),
            ChannelMapping(index=1, field="lock_status", type="string"),
        ],
    )


def _parser_config() -> ParserConfig:
    return ParserConfig.model_validate(
        {
            "downstream": _section("GetStatusDownstreamResponse", "DownstreamChannel"),
            "upstream": _section("GetStatusUpstreamResponse", "UpstreamChannel"),
        }
    )


def _modem_config() -> Any:
    config = MagicMock()
    config.transport = "hnap"
    config.timeout = 10
    config.model = "T100"
    config.auth = HnapAuth(strategy="hnap", hmac_algorithm="sha256")
    config.actions = None
    config.session = None
    return config


def _response(name: str) -> MagicMock:
    payload = _ANSWERS[name]
    resp = MagicMock()
    resp.status_code = 200
    resp.url = "http://192.0.2.1/HNAP1/"
    resp.headers = {"Content-Type": "text/html"}
    resp.text = json.dumps(payload)
    resp.content = resp.text.encode()
    resp.json.return_value = payload
    return resp


# Poll 1 logs in and collects, so poll 2 starts on a reused session.
#
# ┌────────────────────────┬──────────────────────────────────┬─────────────┬───────┬───────────┬───────────┐
# │ case                   │ poll 2 on the wire               │ status      │ new   │ recovered │ streak    │
# │                        │                                  │             │ conn  │           │           │
# ├────────────────────────┼──────────────────────────────────┼─────────────┼───────┼───────────┼───────────┤
# │ retry returns data     │ empty, login, data               │ ONLINE      │ yes   │ 1         │ 0         │
# │ retry still empty      │ empty, login, empty              │ UNREACHABLE │ yes   │ 0         │ 0         │
# │ partial: never retried │ partial                          │ ONLINE      │ no    │ 0         │ 0         │
# └────────────────────────┴──────────────────────────────────┴─────────────┴───────┴───────────┴───────────┘
# fmt: off
CASES = [
    pytest.param(["empty", *_LOGIN, "data"],  ConnectionStatus.ONLINE,      True,  1, id="retry_returns_data"),
    pytest.param(["empty", *_LOGIN, "empty"], ConnectionStatus.UNREACHABLE, True,  0, id="retry_still_empty"),
    pytest.param(["partial"],                 ConnectionStatus.ONLINE,      False, 0, id="partial_not_retried"),
]
# fmt: on


@pytest.mark.parametrize("poll_two,status,new_connection,recovered", CASES)
def test_empty_answer_on_reused_session(
    poll_two: list[str], status: ConnectionStatus, new_connection: bool, recovered: int
) -> None:
    """Poll 2 retries once on a new session, or not at all, and never reaches the breaker."""
    collector = ModemDataCollector(_modem_config(), _parser_config(), None, "http://192.0.2.1", "admin", "pw")
    orchestrator = Orchestrator(collector, health_monitor=None, modem_config=_modem_config())
    script = iter([*_LOGIN, "data", *poll_two])
    senders: list[requests.Session] = []

    def _post(session: requests.Session, *_args: Any, **_kwargs: Any) -> MagicMock:
        senders.append(session)
        return _response(next(script))

    with patch.object(requests.Session, "post", autospec=True, side_effect=_post):
        assert orchestrator.get_modem_data().connection_status is ConnectionStatus.ONLINE
        first = collector.session
        snapshot = orchestrator.get_modem_data()

    assert next(script, None) is None, "every scripted answer is consumed: one retry, no more"
    assert snapshot.connection_status is status
    poll_two_senders = senders[3:]
    assert poll_two_senders[0] is first
    # The retry's login and data request both go out on the new session.
    assert all(s is collector.session for s in poll_two_senders[1:])
    assert (collector.session is not first) == new_connection
    assert orchestrator._policy.stale_session_recovery_streak == recovered
    assert orchestrator._policy.auth_failure_streak == 0
    assert orchestrator._policy.circuit_open is False
