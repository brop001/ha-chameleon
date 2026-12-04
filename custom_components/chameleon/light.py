from __future__ import annotations

from typing import Any

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import get_state, register_handler, set_state, unregister_handlers
from .const import CONF_API_KEY, CONF_HOST, DOMAIN


def _device_info(item: dict) -> DeviceInfo:
    # Every light is an independent HA device. Use the register ID as the
    # stable device identifier so lights sharing a Chameleon parent device
    # are not grouped together in Home Assistant.
    return DeviceInfo(
        identifiers={(DOMAIN, f"light_{item['register_id']}")},
        name=item["name"],
        manufacturer="Chameleon Smart Home",
        model=item["type"],
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    session_data = []
    for item in hass.data[DOMAIN]["device_map"]["DIMMER_LIGHTS"]:
        entity = ChameleonDimmerLight(hass, entry, item)
        session_data.append(entity)
    for item in hass.data[DOMAIN]["device_map"]["ONOFF_LIGHTS"]:
        entity = ChameleonOnOffLight(hass, entry, item)
        session_data.append(entity)
    async_add_entities(session_data, update_before_add=False)


class _BaseLight(LightEntity):
    # Keep the display name exactly as the Chameleon register name.
    _attr_has_entity_name = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        self.hass = hass
        self._entry = entry
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._register_id = item["register_id"]
        self._attr_name = item["name"]
        self._attr_unique_id = f"chameleon_{self._register_id}"
        self._is_on = False
        self._brightness = None
        self._attr_should_poll = False

    @property
    def device_info(self) -> DeviceInfo:
        return _device_info(self._item)

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        register_handler(self.hass, self._register_id, self.async_set_chameleon_value)
        try:
            value = await get_state(self.hass, self._host, self._api_key, self._register_id)
            self.async_set_chameleon_value(value)
        except Exception:
            self._attr_available = False
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        unregister_handlers(self.hass, [self._register_id])

    def async_set_chameleon_value(self, value: float) -> None:
        raise NotImplementedError


class ChameleonDimmerLight(_BaseLight):
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}
    _attr_color_mode = ColorMode.BRIGHTNESS

    def __init__(self, hass, entry, item) -> None:
        super().__init__(hass, entry, item)
        self._brightness = 0

    @property
    def brightness(self) -> int:
        return self._brightness

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = kwargs.get("brightness")
        value = 100 if brightness is None else round(int(brightness) * 100 / 255)
        await set_state(self.hass, self._host, self._api_key, self._register_id, value)
        self.async_set_chameleon_value(value)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await set_state(self.hass, self._host, self._api_key, self._register_id, 0)
        self.async_set_chameleon_value(0)

    async def async_set_level(self, brightness: int) -> None:
        value = round(int(brightness) * 100 / 255)
        await set_state(self.hass, self._host, self._api_key, self._register_id, value)
        self.async_set_chameleon_value(value)

    def async_set_chameleon_value(self, value: float) -> None:
        value = max(0.0, min(100.0, float(value)))
        self._brightness = round(value * 255 / 100)
        self._is_on = value > 0
        self._attr_available = True
        self.async_write_ha_state()


class ChameleonOnOffLight(_BaseLight):
    _attr_supported_color_modes = {ColorMode.ONOFF}
    _attr_color_mode = ColorMode.ONOFF

    async def async_turn_on(self, **kwargs: Any) -> None:
        await set_state(self.hass, self._host, self._api_key, self._register_id, 1)
        self.async_set_chameleon_value(1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await set_state(self.hass, self._host, self._api_key, self._register_id, 0)
        self.async_set_chameleon_value(0)

    def async_set_chameleon_value(self, value: float) -> None:
        self._is_on = float(value) != 0
        self._attr_available = True
        self.async_write_ha_state()
