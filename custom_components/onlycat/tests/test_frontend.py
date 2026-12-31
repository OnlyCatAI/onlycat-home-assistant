"""Tests of the registration of the dashboard card."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.onlycat.frontend import async_register_cards


@pytest.mark.asyncio
async def test_cards_are_registered_once() -> None:
    """The cards are served and loaded once, also with several config entries."""
    hass = MagicMock()
    hass.data = {}
    hass.http.async_register_static_paths = AsyncMock()
    with (
        patch(
            "custom_components.onlycat.frontend.async_get_integration",
            return_value=MagicMock(version="1.2.3"),
        ),
        patch("custom_components.onlycat.frontend.add_extra_js_url") as add_url,
    ):
        await async_register_cards(hass)
        await async_register_cards(hass)

    cards = ("onlycat-video-card.js", "onlycat-control-card.js")
    assert [call.args for call in add_url.call_args_list] == [
        (hass, f"/onlycat/{file}?v=1.2.3") for file in cards
    ]
    hass.http.async_register_static_paths.assert_awaited_once()
    configs = hass.http.async_register_static_paths.await_args.args[0]
    assert [config.url_path for config in configs] == [
        f"/onlycat/{file}" for file in (*cards, "onlycat-media.js")
    ]
    assert all(Path(config.path).is_file() for config in configs)  # noqa: ASYNC240
