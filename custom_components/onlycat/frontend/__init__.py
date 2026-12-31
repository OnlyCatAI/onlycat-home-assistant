"""Dashboard cards of the OnlyCat integration."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.loader import async_get_integration

from custom_components.onlycat.const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CARD_FILES = (
    "onlycat-video-card.js",
    "onlycat-control-card.js",
)
DATA_CARD_REGISTERED = f"{DOMAIN}_card_registered"


async def async_register_cards(hass: HomeAssistant) -> None:
    """Serve the cards and load them in the frontend, once for all entries."""
    if hass.data.get(DATA_CARD_REGISTERED):
        return
    hass.data[DATA_CARD_REGISTERED] = True
    integration = await async_get_integration(hass, DOMAIN)
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                f"/{DOMAIN}/{file}",
                str(Path(__file__).parent / file),
                cache_headers=False,
            )
            for file in (*CARD_FILES, "onlycat-media.js")
        ]
    )
    # The version makes browsers load the cards anew after an update
    for file in CARD_FILES:
        add_extra_js_url(hass, f"/{DOMAIN}/{file}?v={integration.version}")
