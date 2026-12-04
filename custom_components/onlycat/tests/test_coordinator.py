"""Tests for the OnlyCat coordinator."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.onlycat.api import OnlyCatApiClientCommunicationError
from custom_components.onlycat.coordinator import OnlyCatDataUpdateCoordinator


@pytest.mark.asyncio
async def test_pet_location_error_does_not_skip_other_fetches() -> None:
    """Test that a failed pet location fetch still fetches the other data."""
    client = AsyncMock()
    device = SimpleNamespace(device_id="OC-00000000001")
    coordinator = object.__new__(OnlyCatDataUpdateCoordinator)
    coordinator.config_entry = SimpleNamespace(
        runtime_data=SimpleNamespace(client=client, devices=[device]),
        data={"settings": {"enable_detailed_metrics": True}},
    )
    coordinator.fetch_pet_locations = AsyncMock(
        side_effect=OnlyCatApiClientCommunicationError
    )
    coordinator.fetch_device_transit_policies = AsyncMock()

    data = await coordinator._async_update_data()

    coordinator.fetch_device_transit_policies.assert_awaited_once_with(device)
    sent = [sent_call.args[0] for sent_call in client.send_message.await_args_list]
    assert sent == ["getDeviceRebootLogs", "getDeviceTelemetry"]
    assert set(data[device.device_id]) == {"errors", "metrics"}
