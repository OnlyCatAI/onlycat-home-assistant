"""Tests for OnlyCatApiClient."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.onlycat.api import OnlyCatApiClient


@pytest.mark.asyncio
async def test_connect_event_reaches_listeners() -> None:
    """Test that the reserved socket connect event is forwarded to listeners."""
    socket = MagicMock()
    client = OnlyCatApiClient(api_key="key", session=MagicMock(), socket=socket)
    listener = AsyncMock()
    client.add_event_listener("connect", listener)

    handlers = {call.args[0]: call.args[1] for call in socket.on.call_args_list}
    await handlers["connect"]()

    listener.assert_awaited_once_with()
