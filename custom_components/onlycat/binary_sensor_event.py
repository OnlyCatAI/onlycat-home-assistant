"""Sensor platform for OnlyCat."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .data.device import Device
    from .data.event import Event
    from .data.event_store import EventStore
    from .data.event_summary import EventSummary


ENTITY_DESCRIPTION = BinarySensorEntityDescription(
    key="OnlyCat",
    name="Flap event",
    device_class=BinarySensorDeviceClass.MOTION,
    translation_key="onlycat_event_sensor",
)


class OnlyCatEventSensor(BinarySensorEntity):
    """OnlyCat Sensor class."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info to map to a device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.device.device_id)},
            name=self.device.description,
            serial_number=self.device.device_id,
        )

    def __init__(
        self,
        device: Device,
        event_store: EventStore,
    ) -> None:
        """Initialize the sensor class."""
        self.entity_description = ENTITY_DESCRIPTION
        self._attr_is_on = False
        self._attr_extra_state_attributes = {}
        self._attr_raw_data = None
        self.device: Device = device
        self._attr_unique_id = device.device_id.replace("-", "_").lower() + "_event"
        self._event_store = event_store
        self.entity_id = "binary_sensor." + self._attr_unique_id

    async def async_added_to_hass(self) -> None:
        """Subscribe to updates once the entity has been added to hass."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._event_store.add_event_listener(
                self.device.device_id, self.on_event_update
            )
        )
        self.async_on_remove(
            self._event_store.add_event_summary_listener(
                self.device.device_id, self.on_event_summary_update
            )
        )

    async def on_event_update(self, event: Event) -> None:
        """Handle event update."""
        if not event:
            return
        if (self._attr_extra_state_attributes.get("eventId")) != event.event_id:
            _LOGGER.info(
                "Event ID has changed (%s -> %s), updating state.",
                self._attr_extra_state_attributes.get("eventId"),
                event.event_id,
            )
            self._attr_is_on = True
            self._attr_extra_state_attributes = {}
        self._attr_extra_state_attributes.update(
            {
                "eventId": event.event_id,
                "timestamp": event.timestamp,
                "eventTriggerSource": event.event_trigger_source.name,
            }
        )
        if event.event_classification:
            self._attr_extra_state_attributes["eventClassification"] = (
                event.event_classification.name
            )
        if event.rfid_codes:
            self._attr_extra_state_attributes["rfidCodes"] = event.rfid_codes
        if event.frame_count:
            # Frame count is present, event is concluded
            self._attr_is_on = False
        self.async_write_ha_state()

    async def on_event_summary_update(self, summary: EventSummary) -> None:
        """Handle event summary update."""
        if not summary:
            return
        if (self._attr_extra_state_attributes.get("eventId")) != summary.event_id:
            return
        for subevent in summary.subevents:
            if subevent.rfid_code:
                self._attr_extra_state_attributes["rfidCode"] = subevent.rfid_code
                self._attr_extra_state_attributes["unknownCat"] = False
            else:
                self._attr_extra_state_attributes["unknownCat"] = True
            if subevent.direction:
                self._attr_extra_state_attributes["direction"] = subevent.direction
            if subevent.action:
                self._attr_extra_state_attributes["action"] = subevent.action
            self._attr_extra_state_attributes["summaryKey"] = subevent.summary_key
        self.async_write_ha_state()
