from __future__ import annotations

import logging

from datetime import timedelta
from typing import Any

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode
from homeassistant.const import UnitOfTemperature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from .api import (
    get_state,
    get_zone,
    register_handler,
    register_zone_snapshot_handler,
    dispatch_zone_snapshot,
    set_zone_parameters,
    unregister_handlers,
    unregister_zone_snapshot_handler,
)
from .const import CONF_API_KEY, CONF_HOST, DOMAIN


def _find_key(obj: object, wanted: str) -> object | None:
    """Find a key recursively, case-insensitively and ignoring underscores."""
    wanted_norm = wanted.replace("_", "").lower()

    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).replace("_", "").lower() == wanted_norm:
                return value
        for value in obj.values():
            found = _find_key(value, wanted)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = _find_key(value, wanted)
            if found is not None:
                return found
    return None


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {
        "1", "true", "on", "enabled", "eco"
    }


def _extract_payload_value(value: object, keys: tuple[str, ...]) -> object | None:
    """Extract scalar data from scalar or object API Actor payloads."""
    if isinstance(value, dict):
        for key in keys:
            if key in value:
                return value[key]
        # Case-insensitive fallback.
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
    """Set up Chameleon thermostats."""
    async_add_entities(
        [ChameleonThermostat(hass, entry, item) for item in hass.data[DOMAIN]["device_map"]["THERMOSTATS"]],
        update_before_add=False,
    )


class ChameleonThermostat(ClimateEntity):
    """Chameleon thermostat backed by the heating/cooling zone API."""

    _attr_has_entity_name = True
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL]
    _attr_supported_features = (
        ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
    )
    _attr_fan_modes = ["Auto", "Low", "Medium", "High"]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = 5
    _attr_max_temp = 35
    _attr_target_temperature_step = 0.5
    _attr_precision = 0.1
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        self.hass = hass
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._regs = item["registers"]
        self._zone = item["zone"]
        self._zone_id = int(item["zone_id"])

        thermostat_display_names = {
            "Bathroom": "Bathroom Thermostat",
            "Living room": "Living room Thermostat",
            "Office": "Office Thermostat",
            "Kid's room": "Kid's room Thermostat",
            "Bedroom": "Bedroom Thermostat",
            "Shed": "Shed Thermostat",
            "Hall": "Hall Thermostat",
        }
        self._attr_name = thermostat_display_names.get(
            item["zone"], item["name"]
        )
        room_register = self._regs.get("room")
        if room_register:
            self._attr_unique_id = f"chameleon_{room_register}"
        else:
            # Hall is a virtual thermostat and has no physical state register.
            self._attr_unique_id = f"chameleon_zone_{self._zone_id}"
        self._attr_available = True

        self._current_temperature: float | None = None
        self._current_humidity: float | None = None
        self._heat: float | None = None
        self._cool: float | None = None
        self._heat_eco: float | None = None
        self._cool_eco: float | None = None
        self._target_temperature: float | None = None
        self._eco_mode = False
        self._ac_enabled = False
        self._zone_enabled = False
        self._fan_mode: str | None = None
        self._hvac_mode = HVACMode.OFF
        self._zone_poll_unsub = None

        self._register_ids = [
            reg for key, reg in self._regs.items()
            if reg and key in {"room", "humidity", "heat", "cool", "heat_eco", "cool_eco", "display_state"}
        ]

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._item["name"])},
            name=self._item["name"],
            manufacturer="Chameleon Smart Home",
            model="Generic thermostat",
        )

    @property
    def current_temperature(self) -> float | None:
        return self._current_temperature

    @property
    def current_humidity(self) -> float | None:
        return self._current_humidity

    @property
    def target_temperature(self) -> float | None:
        return self._target_temperature

    @property
    def hvac_mode(self) -> HVACMode:
        return self._hvac_mode

    @property
    def fan_mode(self) -> str | None:
        return self._fan_mode

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "chameleon_zone": self._zone,
            "chameleon_zone_id": self._zone_id,
            "eco_mode": self._eco_mode,
            "ac_enabled": self._ac_enabled,
            "fan_mode": self._fan_mode,
            "zone_enabled": self._zone_enabled,
            "heat_temperature": self._heat,
            "cool_temperature": self._cool,
            "eco_heat_temperature": self._heat_eco,
            "eco_cool_temperature": self._cool_eco,
        }

    async def async_added_to_hass(self) -> None:
        """Register feedback handlers and start 30-second zone synchronization."""
        await super().async_added_to_hass()

        for register_id in self._register_ids:
            register_handler(
                self.hass,
                register_id,
                self._make_register_handler(register_id),
            )

        register_zone_snapshot_handler(
            self.hass,
            self._zone,
            self._apply_zone_payload,
        )

        try:
            await self._refresh_zone(reason="startup")
            await self._refresh_registers()
        except Exception as err:  # noqa: BLE001
            self._attr_available = False
            _LOGGER.warning(
                "Could not initialize Chameleon thermostat %s: %s",
                self._item["name"],
                err,
            )
            self.async_write_ha_state()

        self._zone_poll_unsub = async_track_time_interval(
            self.hass,
            self._async_zone_poll,
            timedelta(seconds=30),
        )

    async def _refresh_registers(self) -> None:
        """Read the state-register backed thermostat values once."""
        for register_id in self._register_ids:
            try:
                value = await get_state(
                    self.hass, self._host, self._api_key, register_id
                )
                handler = self.hass.data[DOMAIN]["handlers"].get(register_id)
                if handler:
                    handler(value)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug(
                    "Could not read Chameleon register %s for %s: %s",
                    register_id,
                    self._item["name"],
                    err,
                )

    async def _refresh_zone(self, reason: str) -> None:
        """Read the zone API and synchronize the thermostat immediately."""
        payload = await get_zone(
            self.hass, self._host, self._api_key, self._zone_id
        )
        self._apply_zone_payload(payload)
        dispatch_zone_snapshot(self.hass, self._zone, payload)
        _LOGGER.debug(
            "Chameleon zone %s refreshed (%s)",
            self._zone,
            reason,
        )

    async def _async_zone_poll(self, _now) -> None:
        """Refresh the zone API every 30 seconds."""
        try:
            await self._refresh_zone(reason="periodic")
        except Exception as err:  # noqa: BLE001
            self._attr_available = False
            _LOGGER.warning(
                "Could not refresh Chameleon thermostat %s: %s",
                self._item["name"],
                err,
            )
            self.async_write_ha_state()

    def _make_register_handler(self, register_id: int):
        def handler(value: float) -> None:
            try:
                v = float(value)
            except (TypeError, ValueError) as err:
                _LOGGER.exception(
                    "Chameleon register handler parse failed: thermostat=%s register=%s raw=%r",
                    self._item["name"],
                    register_id,
                    value,
                )
                raise err

            matched_key = None
            for key, reg in self._regs.items():
                if reg == register_id:
                    matched_key = key
                    break

            if matched_key is None:
                _LOGGER.error(
                    "Chameleon register handler has no mapping: thermostat=%s register=%s raw=%r",
                    self._item["name"],
                    register_id,
                    value,
                )
                return

            if matched_key == "room":
                self._current_temperature = v
            elif matched_key == "humidity":
                self._current_humidity = v
            elif matched_key == "heat":
                self._heat = v
            elif matched_key == "cool":
                self._cool = v
            elif matched_key == "heat_eco":
                self._heat_eco = v
            elif matched_key == "cool_eco":
                self._cool_eco = v
            elif matched_key == "display_state":
                # Display State is our immediate feedback workaround for mode/ECO.
                # 0 = Heat, 1 = Cool, 2 = Heat Eco, 3 = Cool Eco.
                self._apply_display_state(v)

            # State-register feedback provides instant thermostat mode/ECO updates.
            # For physical thermostats (zones 1-6), the active target-temperature
            # register is also used for instant Chameleon -> HA target updates.
            # Zone 7 has no physical thermostat actors, so it remains zone-API only.
            if matched_key in {"heat", "cool", "heat_eco", "cool_eco"}:
                use_value = (
                    (matched_key == "heat" and self._hvac_mode == HVACMode.HEAT and not self._eco_mode)
                    or (matched_key == "cool" and self._hvac_mode == HVACMode.COOL and not self._eco_mode)
                    or (matched_key == "heat_eco" and self._hvac_mode == HVACMode.HEAT and self._eco_mode)
                    or (matched_key == "cool_eco" and self._hvac_mode == HVACMode.COOL and self._eco_mode)
                )
                if use_value and self._zone_id != 7:
                    self._target_temperature = v

            self._update_selected_target()
            self._attr_available = True
            self.async_write_ha_state()


        return handler

    def _apply_display_state(self, value: float) -> None:
        """Decode the thermostat Display State register for feedback only."""
        state = int(round(value))
        mapping = {
            0: (HVACMode.HEAT, False),
            1: (HVACMode.COOL, False),
            2: (HVACMode.HEAT, True),
            3: (HVACMode.COOL, True),
        }
        decoded = mapping.get(state)
        if decoded is None:
            return
        self._hvac_mode, self._eco_mode = decoded
        self._zone_enabled = True

    def _update_selected_target(self) -> None:
        """Keep the Zone API target temperature authoritative.

        Thermostat State Registers are used for feedback, but the target shown
        in the HA Climate UI comes from the Chameleon Zone API. Do not replace
        the zone target with a state-register-derived value here.
        """
        return

    def _apply_zone_payload(self, payload: object) -> None:
        """Apply an initial zone snapshot; subsequent feedback uses State Registers."""
        target_state = _find_key(payload, "targetstate")
        eco_mode = _find_key(payload, "ecomode")
        target_temperature = _find_key(payload, "targettemperature")
        current_temperature = _find_key(payload, "currenttemperature")
        relative_humidity = _find_key(payload, "relativehumidity")
        ac_enabled = _find_key(payload, "acenabled")
        fan_level = _find_key(payload, "acfanlevel")

        if target_state is not None:
            mode = str(target_state).strip().lower()
            if mode == "heat":
                self._zone_enabled = True
                self._hvac_mode = HVACMode.HEAT
            elif mode == "cool":
                self._zone_enabled = True
                self._hvac_mode = HVACMode.COOL
            elif mode == "off":
                self._zone_enabled = False
                self._hvac_mode = HVACMode.OFF
        if eco_mode is not None:
            self._eco_mode = _as_bool(eco_mode)
        if ac_enabled is not None:
            self._ac_enabled = _as_bool(ac_enabled)
        if fan_level is not None:
            normalized = str(fan_level).strip()
            mapping = {"auto": "Auto", "low": "Low", "medium": "Medium", "high": "High"}
            self._fan_mode = mapping.get(normalized.lower(), normalized)
        if target_temperature is not None:
            try:
                self._target_temperature = float(target_temperature)
            except (TypeError, ValueError):
                pass
        if current_temperature is not None:
            try:
                self._current_temperature = float(current_temperature)
            except (TypeError, ValueError):
                pass
        if relative_humidity is not None:
            try:
                self._current_humidity = float(relative_humidity)
            except (TypeError, ValueError):
                pass

        self._update_selected_target()
        self._attr_available = True
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode not in self._attr_hvac_modes:
            return

        # The zone API exposes the actual per-zone target state as Heat/Cool/Off.
        # Use that directly; the global /v1/heating-cooling endpoint is not
        # required for the individual thermostat.
        target_state = hvac_mode.value.capitalize()
        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"targetstate": target_state},
        )

        await self._refresh_zone(reason="hvac_mode_change")

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the zone target temperature through the Chameleon Zone API."""
        temperature = kwargs.get("temperature")
        if temperature is None:
            return

        temperature = float(temperature)
        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"targettemperature": temperature},
        )

        await self._refresh_zone(reason="target_temperature_change")

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set the AC fan level for this zone."""
        normalized = str(fan_mode).strip()
        mapping = {
            "auto": "Auto",
            "low": "Low",
            "medium": "Medium",
            "high": "High",
        }
        value = mapping.get(normalized.lower())
        if value is None:
            raise ValueError(f"Unsupported Chameleon fan mode: {fan_mode}")

        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"acfanlevel": value},
        )
        await self._refresh_zone(reason="fan_mode_change")

    async def async_turn_on(self, **kwargs: Any) -> None:
        mode = self._hvac_mode if self._hvac_mode != HVACMode.OFF else HVACMode.HEAT
        await set_zone_parameters(
            self.hass,
            self._host,
            self._api_key,
            self._zone_id,
            {"targetstate": mode.value.capitalize()},
        )
        await self._refresh_zone(reason="turn_on")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_will_remove_from_hass(self) -> None:
        if self._zone_poll_unsub:
            self._zone_poll_unsub()
            self._zone_poll_unsub = None
        unregister_handlers(self.hass, self._register_ids)
        unregister_zone_snapshot_handler(
            self.hass, self._zone, self._apply_zone_payload
        )
        await super().async_will_remove_from_hass()
