"""Dashboard card of the OnlyCat integration."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.loader import async_get_integration

from custom_components.onlycat.const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CARD_FILE = "onlycat-video-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE}"
DATA_CARD_REGISTERED = f"{DOMAIN}_card_registered"


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the video card and load it in the frontend, once for all entries."""
    if hass.data.get(DATA_CARD_REGISTERED):
        return
    hass.data[DATA_CARD_REGISTERED] = True
    integration = await async_get_integration(hass, DOMAIN)
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                CARD_URL, str(Path(__file__).parent / CARD_FILE), cache_headers=False
            )
        ]
    )
    # The version makes browsers load the card anew after an update
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
