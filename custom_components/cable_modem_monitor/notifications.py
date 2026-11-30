"""Persistent notifications whose text lives in strings.json ``common``.

Each notification ``<key>`` has a ``<key>_title`` and a ``<key>_message``
string. Home Assistant stores a notification as created and never learns
the viewer's language, so the text is looked up in the server's language
(docs/TRANSLATION_GUIDE.md § Translating Persistent Notifications).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from homeassistant.helpers.translation import async_get_translations

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def async_common_text(hass: HomeAssistant, key: str, placeholders: Mapping[str, str] | None = None) -> str:
    """One ``common`` string in the server's language, placeholders filled."""
    translations = await async_get_translations(hass, hass.config.language, "common", [DOMAIN])
    text = translations[f"component.{DOMAIN}.common.{key}"]
    return text.format(**placeholders) if placeholders else text


async def async_notify(
    hass: HomeAssistant,
    key: str,
    *,
    notification_id: str,
    placeholders: Mapping[str, str] | None = None,
) -> None:
    """Create notification ``key`` from its ``common`` title and message."""
    title = await async_common_text(hass, f"{key}_title", placeholders)
    message = await async_common_text(hass, f"{key}_message", placeholders)
    await hass.services.async_call(
        "persistent_notification",
        "create",
        {"title": title, "message": message, "notification_id": notification_id},
    )
