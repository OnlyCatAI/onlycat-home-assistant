"""Sensors describing the latest OnlyCat flap event."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.translation import async_get_translations

from .const import DOMAIN
from .data.event_summary import EVENT_OPTIONS

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .data.device import Device
    from .data.event_store import EventStore
    from .data.event_summary import EventSummary, SubEvent

TRANSLATION_PREFIX = f"component.{DOMAIN}.entity.sensor."


class OnlyCatLastEventSensor(SensorEntity):
    """The newest subevent of the flap, as the OnlyCat app describes it."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options: ClassVar[list[str]] = list(EVENT_OPTIONS)
    _attr_translation_key = "onlycat_last_event_sensor"
    _attr_icon = "mdi:cat"

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info to map to a device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.device.device_id)},
            name=self.device.description,
            serial_number=self.device.device_id,
        )

    def __init__(self, device: Device, event_store: EventStore) -> None:
        """Initialize the sensor class."""
        self.entity_description = SensorEntityDescription(
            key="OnlyCat",
            name="Last flap event",
            translation_key="onlycat_last_event_sensor",
        )
        self.device: Device = device
        self._event_store = event_store
        self._attr_native_value = None
        self._attr_extra_state_attributes = {}
        self._attr_unique_id = (
            device.device_id.replace("-", "_").lower() + "_last_event"
        )
        self.entity_id = "sensor." + self._attr_unique_id

    async def async_added_to_hass(self) -> None:
        """Subscribe to summary updates once added to hass."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._event_store.add_event_summary_listener(
                self.device.device_id, self.on_event_summary
            )
        )

    async def on_event_summary(self, summary: EventSummary) -> None:
        """Handle a new event summary."""
        if not summary or not summary.is_final:
            return
        last = summary.subevents[-1] if summary.subevents else None
        event = self._event_store.get_current_event(self.device.device_id)
        timestamp = summary.timestamp or (event.timestamp if event else None)
        self._attr_native_value = last.option if last else "unknown"
        self._attr_extra_state_attributes = {
            "event_id": summary.event_id,
            "timestamp": timestamp,
            "action": str(last.action) if last else None,
            "direction": str(last.direction) if last else None,
            "summary_key": last.summary_key if last else None,
            "rfid_code": last.rfid_code if last else None,
            "unknown_cat": bool(last and last.rfid_code is None),
            "cat": self._cat_label(last),
            "subevents": [
                self._subevent_attributes(subevent) for subevent in summary.subevents
            ],
        }
        self.async_write_ha_state()

    def _cat_label(self, subevent: SubEvent | None) -> str | None:
        """Return the pet's name, if this subevent belongs to a known cat."""
        if subevent is None or subevent.rfid_code is None:
            return None
        pet = self._event_store.get_pet_by_rfid(subevent.rfid_code)
        return pet.label or subevent.rfid_code

    @staticmethod
    def _subevent_attributes(subevent: SubEvent) -> dict:
        """Return a plain dict for one subevent."""
        return {
            "rfid_code": subevent.rfid_code,
            "action": str(subevent.action),
            "direction": str(subevent.direction),
            "summary_key": subevent.summary_key,
        }


class OnlyCatLastVisitorSensor(SensorEntity):
    """The cat (or unknown visitor) of the newest flap event."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "onlycat_last_visitor_sensor"
    _attr_icon = "mdi:account-question"

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info to map to a device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.device.device_id)},
            name=self.device.description,
            serial_number=self.device.device_id,
        )

    def __init__(self, device: Device, event_store: EventStore) -> None:
        """Initialize the sensor class."""
        self.entity_description = SensorEntityDescription(
            key="OnlyCat",
            name="Last visitor",
            translation_key="onlycat_last_visitor_sensor",
        )
        self.device: Device = device
        self._event_store = event_store
        self._attr_native_value = None
        self._unknown_cat_label = "Unknown cat"
        self._attr_unique_id = (
            device.device_id.replace("-", "_").lower() + "_last_visitor"
        )
        self.entity_id = "sensor." + self._attr_unique_id

    async def async_added_to_hass(self) -> None:
        """Subscribe to summary updates and load the localised unknown label."""
        await super().async_added_to_hass()
        self._unknown_cat_label = await self._translated_label("unknown_cat")
        self.async_on_remove(
            self._event_store.add_event_summary_listener(
                self.device.device_id, self.on_event_summary
            )
        )

    async def _translated_label(self, key: str) -> str:
        """Return a translated label for a synthetic visitor."""
        fallback = key.replace("_", " ").capitalize()
        if self.hass is None:
            return fallback
        translations = await async_get_translations(
            self.hass, self.hass.config.language, "entity", [DOMAIN]
        )
        translation_key = (
            TRANSLATION_PREFIX + f"onlycat_last_visitor_sensor.state.{key}"
        )
        return translations.get(translation_key, fallback)

    async def on_event_summary(self, summary: EventSummary) -> None:
        """Handle a new event summary."""
        if not summary or not summary.is_final:
            return
        last = summary.subevents[-1] if summary.subevents else None
        if last is None:
            self._attr_native_value = None
        elif last.rfid_code is None:
            self._attr_native_value = self._unknown_cat_label
        else:
            pet = self._event_store.get_pet_by_rfid(last.rfid_code)
            self._attr_native_value = pet.label or last.rfid_code
        self._attr_extra_state_attributes = {
            "event_id": summary.event_id,
            "rfid_code": last.rfid_code if last else None,
            "unknown_cat": bool(last and last.rfid_code is None),
        }
        self.async_write_ha_state()
