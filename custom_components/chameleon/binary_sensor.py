from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import get_state, register_handler, unregister_handlers
from .const import CONF_API_KEY, CONF_HOST, DOMAIN


# A second press must arrive within this window after release to be treated as
# part of the same multi-click sequence. The button state itself remains
# authoritative; Chameleon click-event registers are not used.
CLICK_SEQUENCE_WINDOW = 0.5


def _info(item, model):
    """Build an independent HA device for a Chameleon sensor."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"sensor_{item['register_id']}")},
        name=item["name"],
        manufacturer="Chameleon Smart Home",
        model=model,
    )


def _button_info(item):
    """Build an independent HA device for a physical button."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"button_{item['register_id']}")},
        name=item["name"],
        manufacturer="Chameleon Smart Home",
        model="Button",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    entities: list[BinarySensorEntity] = []
    for item in hass.data[DOMAIN]["device_map"]["MOTION_SENSORS"]:
        entities.append(
            ChameleonBinarySensor(
                hass, entry, item, BinarySensorDeviceClass.MOTION
            )
        )
    for item in hass.data[DOMAIN]["device_map"]["OPENING_SENSORS"]:
        entities.append(
            ChameleonBinarySensor(
                hass, entry, item, BinarySensorDeviceClass.OPENING
            )
        )
    for item in hass.data[DOMAIN]["device_map"]["BUTTONS"]:
        entities.append(ChameleonButtonState(hass, entry, item))
    async_add_entities(entities, update_before_add=False)


class ChameleonBinarySensor(BinarySensorEntity):
    _attr_has_entity_name = False

    def __init__(self, hass, entry, item, device_class):
        self.hass = hass
        self._entry = entry
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._register_id = item["register_id"]
        self._is_on = None
        self._attr_name = item["name"]
        self._attr_unique_id = f"chameleon_{self._register_id}"
        self._attr_device_class = device_class
        self._attr_should_poll = False

    @property
    def is_on(self):
        return self._is_on

    @property
    def device_info(self):
        return _info(self._item, self._item["type"])

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        register_handler(
            self.hass, self._register_id, self.async_set_chameleon_value
        )
        try:
            self.async_set_chameleon_value(
                await get_state(
                    self.hass, self._host, self._api_key, self._register_id
                )
            )
        except Exception:
            self._attr_available = False
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self):
        unregister_handlers(self.hass, [self._register_id])

    def async_set_chameleon_value(self, value):
        self._is_on = float(value) != 0
        self._attr_available = True
        self.async_write_ha_state()


class ChameleonButtonState(BinarySensorEntity):
    """Physical Chameleon button state: on while pressed, off when released.

    Only the Button State register is used. Chameleon single/double/triple click
    registers are intentionally ignored so click interpretation can be handled
    entirely by Home Assistant automations.
    """

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_icon = "mdi:gesture-tap-button"

    def __init__(self, hass, entry, item):
        self.hass = hass
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._register_id = int(item["register_id"])
        self._is_on = False
        self._pressed_at: datetime | None = None
        self._last_press_duration_ms: int | None = None

        # Click classification is derived entirely from Button State
        # press/release transitions.
        self._pending_clicks = 0
        self._click_finalize_task: asyncio.Task | None = None
        # Monotonic counters. Incrementing them makes a click detectable by
        # an HA attribute-change trigger without needing to reset a boolean
        # back to False (which would otherwise fire the automation twice).
        self._single_click = 0
        self._double_click = 0
        self._triple_click = 0
        self._last_click_type: str | None = None
        self._last_click_at: datetime | None = None

        self._attr_name = item["name"]
        self._attr_unique_id = f"chameleon_{self._register_id}"

    @property
    def is_on(self) -> bool:
        return self._is_on

    @property
    def device_info(self) -> DeviceInfo:
        return _button_info(self._item)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "button_state_register": self._register_id,
            "button_pressed": self._is_on,
            "pressed_at": (
                self._pressed_at.isoformat() if self._pressed_at else None
            ),
            "last_press_duration_ms": self._last_press_duration_ms,
            "single_click": self._single_click,
            "double_click": self._double_click,
            "triple_click": self._triple_click,
            "last_click_type": self._last_click_type,
            "last_click_at": (
                self._last_click_at.isoformat() if self._last_click_at else None
            ),
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        register_handler(
            self.hass, self._register_id, self.async_set_chameleon_value
        )
        try:
            self.async_set_chameleon_value(
                await get_state(
                    self.hass, self._host, self._api_key, self._register_id
                )
            )
        except Exception:
            self._attr_available = False
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        unregister_handlers(self.hass, [self._register_id])
        for task in (self._click_finalize_task,):
            if task and not task.done():
                task.cancel()
        self._click_finalize_task = None

    def async_set_chameleon_value(self, value: float) -> None:
        pressed = float(value) != 0
        if pressed and not self._is_on:
            # A new press inside the pending classification window means the
            # previous release was another click in the same sequence.
            if self._click_finalize_task and not self._click_finalize_task.done():
                self._click_finalize_task.cancel()
                self._click_finalize_task = None

            self._pressed_at = datetime.now(timezone.utc)
            self._last_press_duration_ms = None
        elif not pressed and self._is_on and self._pressed_at is not None:
            duration = datetime.now(timezone.utc) - self._pressed_at
            self._last_press_duration_ms = max(
                0, round(duration.total_seconds() * 1000)
            )
            self._pending_clicks = min(self._pending_clicks + 1, 3)
            self._schedule_click_classification()

        self._is_on = pressed
        self._attr_available = True
        self.async_write_ha_state()

    def _schedule_click_classification(self) -> None:
        if self._click_finalize_task and not self._click_finalize_task.done():
            self._click_finalize_task.cancel()
        self._click_finalize_task = self.hass.async_create_task(
            self._finalize_click_sequence()
        )

    async def _finalize_click_sequence(self) -> None:
        try:
            await asyncio.sleep(CLICK_SEQUENCE_WINDOW)
        except asyncio.CancelledError:
            return

        click_count = self._pending_clicks
        self._pending_clicks = 0
        if click_count not in (1, 2, 3):
            return

        if click_count == 1:
            self._single_click += 1
        elif click_count == 2:
            self._double_click += 1
        else:
            self._triple_click += 1
        self._last_click_type = {
            1: "single",
            2: "double",
            3: "triple",
        }[click_count]
        self._last_click_at = datetime.now(timezone.utc)
        self.async_write_ha_state()
