"""Tests of the registration of the dashboard card."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.onlycat.frontend import CARD_URL, async_register_card


@pytest.mark.asyncio
async def test_card_is_registered_once() -> None:
    """The card is served and loaded once, also with several config entries."""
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
        await async_register_card(hass)
        await async_register_card(hass)

    add_url.assert_called_once_with(hass, f"{CARD_URL}?v=1.2.3")
    hass.http.async_register_static_paths.assert_awaited_once()
    (config,) = hass.http.async_register_static_paths.await_args.args[0]
    assert config.url_path == CARD_URL
    assert Path(config.path).is_file()  # noqa: ASYNC240
