"""Tests for OnlyCatApiClient."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.onlycat.api import (
    OnlyCatApiClient,
    OnlyCatApiClientAuthenticationError,
    OnlyCatApiClientCommunicationError,
)
from custom_components.onlycat.const import ONLYCAT_API_STATUS_CODES


def _client(reply: Any) -> OnlyCatApiClient:
    client = OnlyCatApiClient("api-key", session=MagicMock(), socket=MagicMock())
    client.send_message = AsyncMock(return_value=reply)
    return client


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


@pytest.mark.asyncio
async def test_get_devices_returns_list() -> None:
    """Test get_devices returns the device list."""
    devices = [{"deviceId": "OC-00000000001"}]
    client = _client(devices)

    assert await client.get_devices(subscribe=True) == devices
    client.send_message.assert_awaited_once_with("getDevices", {"subscribe": True})


@pytest.mark.asyncio
async def test_get_devices_unauthorized() -> None:
    """Test get_devices raises on an unauthorized reply."""
    client = _client({"code": ONLYCAT_API_STATUS_CODES["UNAUTHORIZED"]})

    with pytest.raises(OnlyCatApiClientAuthenticationError):
        await client.get_devices(subscribe=False)


@pytest.mark.parametrize("reply", [None, {"code": 500}, "unexpected"])
@pytest.mark.asyncio
async def test_get_devices_unexpected_reply(reply: Any) -> None:
    """Test get_devices raises on a reply that is not a device list."""
    client = _client(reply)

    with pytest.raises(OnlyCatApiClientCommunicationError):
        await client.get_devices(subscribe=False)
