"""Websocket command that hands the Cable Modem card its layout.

See DASHBOARD_CARD_SPEC.md § Backend Access.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import async_response, websocket_command
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.generated.languages import LANGUAGES

from ..dev_tools import async_card_text, build_card_config, card_watch_entities
from ..services import SERVICE_GENERATE_DASHBOARD_CARD_SCHEMA

CARD_CONFIG_COMMAND = "cable_modem_monitor/card_config"
ERR_CARD_UNAVAILABLE = "card_unavailable"


@websocket_command(
    {
        vol.Required("type"): CARD_CONFIG_COMMAND,
        # The generator's own options schema: one definition, defaults included.
        vol.Optional("options", default=dict): SERVICE_GENERATE_DASHBOARD_CARD_SCHEMA,
        # The viewer's language. It names a translation file, so only a language HA knows is accepted.
        vol.Optional("language"): vol.In(LANGUAGES),
    }
)
@async_response
async def ws_card_config(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Send the card dict and the entities that invalidate it, or the reason there is none."""
    text = await async_card_text(hass, msg.get("language", hass.config.language))
    try:
        card = build_card_config(hass, msg["options"], text)
        watch = card_watch_entities(hass, msg["options"])
    except ServiceValidationError as err:
        connection.send_error(msg["id"], ERR_CARD_UNAVAILABLE, str(err))
        return
    connection.send_result(msg["id"], {"card": card, "watch": watch})
