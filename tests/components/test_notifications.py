"""Persistent notifications render from strings.json ``common`` in the server's language.

Each check reads the text through Home Assistant's own translation loader:
the English carries what the notification must say, and another language
comes from its translation file. test_button.py and test_init.py check
the key phrases each button press and poll produces.
"""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.cable_modem_monitor.notifications import async_common_text, async_notify
from tests.ha_harness import async_mock_service

_VERIFY_URL = "https://example.invalid/verify"
_ONBOARDING = {"model": "TPS-2000", "downstream": "24", "upstream": "4"}


async def _message(hass: Any, key: str, placeholders: dict[str, str]) -> str:
    return await async_common_text(hass, f"{key}_message", placeholders)


async def test_onboarding_message_includes_counts_and_card_pointer(hass: Any, enable_custom_integrations: Any) -> None:
    message = await _message(hass, "onboarding", _ONBOARDING)
    assert message.startswith("TPS-2000 is online with 24 downstream and 4 upstream")
    assert "refresh your browser" in message
    assert "Add card" in message
    assert "Cable Modem" in message
    assert "generate_dashboard_card" not in message


# fmt: off
ONBOARDING_KEYS = [
    pytest.param("onboarding",        {},                                 False, id="confirmed-model"),
    pytest.param("onboarding_verify", {"verification_url": _VERIFY_URL},  True,  id="unconfirmed-model"),
]
# fmt: on


@pytest.mark.parametrize(("key", "extra", "asks"), ONBOARDING_KEYS)
async def test_onboarding_asks_for_confirmation_only_when_unconfirmed(
    hass: Any, enable_custom_integrations: Any, key: str, extra: dict[str, str], asks: bool
) -> None:
    message = await _message(hass, key, {**_ONBOARDING, **extra})
    assert ("Download diagnostics" in message) is asks
    assert (f"({_VERIFY_URL})" in message) is asks
    assert "Add card" in message


async def test_verification_request_names_the_model_and_links_the_issue(
    hass: Any, enable_custom_integrations: Any
) -> None:
    message = await _message(hass, "verification", {"model": "TPS-2000", "verification_url": _VERIFY_URL})
    assert message.startswith("TPS-2000 has not been confirmed")
    assert f"({_VERIFY_URL})" in message


async def test_text_follows_the_server_language(hass: Any, enable_custom_integrations: Any) -> None:
    """A German server gets the German title, placeholders filled."""
    hass.config.language = "de"
    title = await async_common_text(hass, "restart_sent_title", {"model": "TPS-2000"})
    assert title != "Restart Command Sent [TPS-2000]"
    assert "TPS-2000" in title


async def test_async_notify_creates_the_titled_notification(hass: Any, enable_custom_integrations: Any) -> None:
    calls = async_mock_service(hass, "persistent_notification", "create")
    await async_notify(hass, "lockout", notification_id="n1", placeholders={"model": "TPS-2000"})

    assert len(calls) == 1
    data = calls[0].data
    assert data["title"] == "Cable Modem Monitor: Modem locked out logins"
    assert data["message"].startswith("TPS-2000 reported a login lockout")
    assert data["notification_id"] == "n1"
