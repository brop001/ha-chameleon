from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import (
    get_state,
    register_handler,
    register_zone_handler,
    register_zone_snapshot_handler,
    set_state,
    set_zone_parameters,
    unregister_handlers,
    unregister_zone_handlers,
    unregister_zone_snapshot_handler,
    get_zone,
    dispatch_zone_snapshot,
)

from .const import CONF_API_KEY, CONF_HOST, DOMAIN


def _find_zone_key(obj: object, wanted: str) -> object | None:
    wanted_norm = wanted.replace("_", "").lower()
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).replace("_", "").lower() == wanted_norm:
                return value
        for value in obj.values():
            found = _find_zone_key(value, wanted)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = _find_zone_key(value, wanted)
            if found is not None:
                return found
    return None


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {
        "1", "true", "on", "enabled", "eco"
    }


def _extract_value(value: object, keys: tuple[str, ...]) -> object | None:
    if isinstance(value, dict):
        for key in keys:
            if key in value:
                return value[key]
        wanted = {k.replace("_", "").lower() for k in keys}
        for key, item in value.items():
            if str(key).replace("_", "").lower() in wanted:
                return item
        if len(value) == 1:
            return next(iter(value.values()))
        return None
    return value



_LOGGER = logging.getLogger(__name__)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Chameleon switches."""
    entities: list[SwitchEntity] = [
        ChameleonOutlet(hass, entry, item) for item in hass.data[DOMAIN]["device_map"]["OUTLETS"]
    ]
    entities.extend(ChameleonGateSwitch(hass, entry, item) for item in hass.data[DOMAIN]["device_map"]["GATES"])
    for item in hass.data[DOMAIN]["device_map"]["THERMOSTATS"]:
        entities.append(ChameleonThermostatEco(hass, entry, item))
        entities.append(ChameleonThermostatAC(hass, entry, item))
    async_add_entities(entities, update_before_add=False)


class ChameleonOutlet(SwitchEntity):
    """Chameleon outlet control as an independent HA device."""

    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        self.hass = hass
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._register_id = item["register_id"]
        self._is_on = False

        self._attr_name = item["name"]
        self._attr_unique_id = f"chameleon_{self._register_id}"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, f"outlet_{self._register_id}")},
            name=self._item["name"],
            manufacturer="Chameleon Smart Home",
            model=self._item["type"],
        )

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        register_handler(self.hass, self._register_id, self.async_set_chameleon_value)
        try:
            self.async_set_chameleon_value(
                await get_state(
                    self.hass,
                    self._host,
                    self._api_key,
                    self._register_id,
                )
            )
        except Exception as err:  # noqa: BLE001
            self._attr_available = False
            _LOGGER.warning(
                "Could not initially read Chameleon outlet %s: %s",
                self._item["name"],
                err,
            )
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        unregister_handlers(self.hass, [self._register_id])

    async def async_turn_on(self, **kwargs) -> None:
        await set_state(
            self.hass, self._host, self._api_key, self._register_id, 1
        )
        self.async_set_chameleon_value(1)

    async def async_turn_off(self, **kwargs) -> None:
        await set_state(
            self.hass, self._host, self._api_key, self._register_id, 0
        )
        self.async_set_chameleon_value(0)

    def async_set_chameleon_value(self, value) -> None:
        self._is_on = float(value) != 0
        self._attr_available = True
        self.async_write_ha_state()


class ChameleonGateSwitch(SwitchEntity):
    """Momentary gate opener represented as a switch for Actor feedback."""

    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        self.hass = hass
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._register_id = int(item["register_id"])
        self._is_on = False
        self._pulse_task = None
        self._attr_name = item["name"]
        self._attr_unique_id = f"chameleon_{self._register_id}"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, f"gate_{self._register_id}")},
            name=self._item["name"],
            manufacturer="Chameleon Smart Home",
            model="Gate opener",
        )

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        register_handler(self.hass, self._register_id, self.async_set_chameleon_value)
        try:
            self.async_set_chameleon_value(
                await get_state(
                    self.hass,
                    self._host,
                    self._api_key,
                    self._register_id,
                )
            )
        except Exception as err:  # noqa: BLE001
            self._attr_available = False
            _LOGGER.warning(
                "Could not initially read Chameleon gate %s: %s",
                self._item["name"],
                err,
            )
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        register_ids = [self._register_id]
        unregister_handlers(self.hass, register_ids)

    async def async_turn_on(self, **kwargs) -> None:
        """Send a gate-open pulse, then return the register to OFF."""
        await set_state(
            self.hass, self._host, self._api_key, self._register_id, 1
        )
        self.async_set_chameleon_value(1)

    async def async_turn_off(self, **kwargs) -> None:
        await set_state(
            self.hass, self._host, self._api_key, self._register_id, 0
        )
        self.async_set_chameleon_value(0)

    def async_set_chameleon_value(self, value) -> None:
        self._is_on = float(value) != 0
        self._attr_available = True
        self.async_write_ha_state()


class _ZoneSwitchBase(SwitchEntity):
    """Common base for Chameleon thermostat zone switches."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        self.hass = hass
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._zone_id = int(item["zone_id"])
        self._zone_name = item["zone"]
        self._is_on = False

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._item["name"])},
            name=self._item["name"],
            manufacturer="Chameleon Smart Home",
            model="Generic thermostat",
        )

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def _load_zone(self) -> object:
        return await get_zone(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
        )


class ChameleonThermostatEco(_ZoneSwitchBase):
    """Per-zone ECO mode control using the heating/cooling zone API."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        super().__init__(hass, entry, item)
        self._attr_name = "ECO mode"
        self._attr_unique_id = f"chameleon_{self._zone_id}_eco"
        self._zone_handler_keys: list[tuple[str, str]] = []

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        register_zone_snapshot_handler(
            self.hass,
            self._zone_name,
            self._handle_zone_snapshot,
        )
        register_zone_handler(
            self.hass,
            "ZoneEcoMode",
            self._zone_name,
            self._handle_zone_actor,
        )
        self._zone_handler_keys.append(("ZoneEcoMode", self._zone_name))
        try:
            payload = await self._load_zone()
            value = _find_zone_key(payload, "ecomode")
            if value is not None:
                self.async_set_chameleon_value(value)
            else:
                self._attr_available = True
                self.async_write_ha_state()
        except Exception as err:  # noqa: BLE001
            self._attr_available = False
            _LOGGER.warning(
                "Could not read Chameleon ECO mode for %s: %s",
                self._item["name"],
                err,
            )
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        unregister_zone_handlers(self.hass, self._zone_handler_keys)
        unregister_zone_snapshot_handler(
            self.hass, self._zone_name, self._handle_zone_snapshot
        )

    async def async_turn_on(self, **kwargs) -> None:
        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"ecomode": True},
        )
        payload = await self._load_zone()
        self._handle_zone_snapshot(payload)
        dispatch_zone_snapshot(self.hass, self._zone_name, payload)

    async def async_turn_off(self, **kwargs) -> None:
        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"ecomode": False},
        )
        payload = await self._load_zone()
        self._handle_zone_snapshot(payload)
        dispatch_zone_snapshot(self.hass, self._zone_name, payload)

    def _handle_zone_snapshot(self, payload: object) -> None:
        value = _find_zone_key(payload, "ecomode")
        if value is not None:
            self.async_set_chameleon_value(value)

    def _handle_zone_actor(self, value: object) -> None:
        parsed = _extract_value(value, ("ecomode", "ecoMode", "value"))
        if parsed is not None:
            self.async_set_chameleon_value(parsed)

    def async_set_chameleon_value(self, value) -> None:
        parsed = _extract_value(value, ("ecomode", "ecoMode", "value"))
        if parsed is None:
            return
        self._is_on = _as_bool(parsed)
        self._attr_available = True
        self.async_write_ha_state()


class ChameleonThermostatAC(_ZoneSwitchBase):
    """Per-zone AC-enabled control using the heating/cooling zone API."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        super().__init__(hass, entry, item)
        self._attr_name = "AC"
        self._attr_unique_id = f"chameleon_{self._zone_id}_ac"
        self._zone_handler_keys: list[tuple[str, str]] = []

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        register_zone_snapshot_handler(
            self.hass,
            self._zone_name,
            self._handle_zone_snapshot,
        )
        try:
            payload = await self._load_zone()
            value = _find_zone_key(payload, "acenabled")
            if value is not None:
                self.async_set_chameleon_value(value)
            else:
                self._attr_available = True
                self.async_write_ha_state()
        except Exception as err:  # noqa: BLE001
            self._attr_available = False
            _LOGGER.warning(
                "Could not read Chameleon AC enabled state for %s: %s",
                self._item["name"],
                err,
            )
            self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        unregister_zone_handlers(self.hass, self._zone_handler_keys)
        unregister_zone_snapshot_handler(
            self.hass, self._zone_name, self._handle_zone_snapshot
        )

    async def async_turn_on(self, **kwargs) -> None:
        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"acenabled": True},
        )
        payload = await self._load_zone()
        self._handle_zone_snapshot(payload)
        dispatch_zone_snapshot(self.hass, self._zone_name, payload)

    async def async_turn_off(self, **kwargs) -> None:
        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"acenabled": False},
        )
        payload = await self._load_zone()
        self._handle_zone_snapshot(payload)
        dispatch_zone_snapshot(self.hass, self._zone_name, payload)

    def _handle_zone_snapshot(self, payload: object) -> None:
        value = _find_zone_key(payload, "acenabled")
        if value is not None:
            self.async_set_chameleon_value(value)

    def _handle_zone_state(self, value: object) -> None:
        if isinstance(value, (dict, list)):
            ac_enabled = _find_zone_key(value, "acenabled")
            if ac_enabled is not None:
                self.async_set_chameleon_value(ac_enabled)

    def async_set_chameleon_value(self, value) -> None:
        self._is_on = _as_bool(value)
        self._attr_available = True
        self.async_write_ha_state()
