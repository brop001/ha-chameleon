from __future__ import annotations

import logging

from typing import Any

from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import get_state, register_handler, set_state, unregister_handlers
from .const import CONF_API_KEY, CONF_HOST, DOMAIN



_LOGGER = logging.getLogger(__name__)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Chameleon shutters."""
    entities: list[CoverEntity] = [ChameleonShutter(hass, entry, item) for item in hass.data[DOMAIN]["device_map"]["SHUTTERS"]]
    async_add_entities(entities, update_before_add=False)


class ChameleonShutter(CoverEntity):
    """Representation of a Chameleon shutter."""

    _attr_has_entity_name = True
    _attr_device_class = CoverDeviceClass.SHUTTER
    _attr_supported_features = (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.SET_POSITION
    )
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, item: dict) -> None:
        self.hass = hass
        self._host = entry.data[CONF_HOST]
        self._api_key = entry.data[CONF_API_KEY]
        self._item = item
        self._regs = item["registers"]
        self._position_raw = 0.0
        self._current_state: float | None = None

        self._attr_name = item["name"]
        self._attr_unique_id = f"chameleon_{self._regs['position']}"
        self._attr_available = True
        self._register_ids = [
            r
            for key, r in self._regs.items()
            if r and key in {"state", "position"}
        ]

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._item["name"])},
            name=self._item["name"],
            manufacturer="Chameleon Smart Home",
            model="Shutter",
        )

    @staticmethod
    def _to_ha_position(raw: float) -> int:
        """Chameleon: 0 = fully open, 100 = fully closed.

        Home Assistant cover position convention is the opposite:
        0 = closed, 100 = open.
        """
        return max(0, min(100, round(100 - float(raw))))

    @staticmethod
    def _to_chameleon_position(position: int) -> int:
        """Convert Home Assistant position to Chameleon position."""
        return max(0, min(100, round(100 - int(position))))

    @property
    def current_cover_position(self) -> int:
        return self._to_ha_position(self._position_raw)

    @property
    def is_closed(self) -> bool:
        return self.current_cover_position == 0

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        # Current state and position are push-updated through API Actors.
        register_handler(
            self.hass,
            self._regs["state"],
            self._handle_state,
        )
        register_handler(
            self.hass,
            self._regs["position"],
            self._handle_position,
        )

        # Never make the entity permanently unavailable just because one initial
        # read failed. API Actor pushes can recover the state immediately.
        for key in ("state", "position"):
            register_id = self._regs.get(key)
            if not register_id:
                continue
            try:
                value = await get_state(
                    self.hass,
                    self._host,
                    self._api_key,
                    register_id,
                )
                if key == "state":
                    self._handle_state(value)
                else:
                    self._handle_position(value)
            except Exception as err:  # noqa: BLE001
                self._attr_available = True
                _LOGGER.warning(
                    "Could not initially read Chameleon shutter %s register %s: %s",
                    self._item["name"],
                    register_id,
                    err,
                )

        self.async_write_ha_state()

    def _handle_position(self, value: float) -> None:
        self._position_raw = max(0.0, min(100.0, float(value)))
        self._attr_available = True
        self.async_write_ha_state()

    def _handle_state(self, value: float) -> None:
        # Keep the raw Current state available for diagnostics; the authoritative
        # user-facing position is the Percent register.
        self._current_state = float(value)
        self._attr_available = True
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        unregister_handlers(self.hass, self._register_ids)

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open by setting the Chameleon Percent register to 0.

        The Move Up/Move Down command registers do not work on the user's
        Chameleon controller, while the Percent register does. Chameleon uses
        0 = fully open and 100 = fully closed, which is inverted relative to
        Home Assistant.
        """
        await set_state(
            self.hass,
            self._host,
            self._api_key,
            self._regs["position"],
            0,
        )
        self._position_raw = 0.0
        self._attr_available = True
        self.async_write_ha_state()

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close by setting the Chameleon Percent register to 100."""
        await set_state(
            self.hass,
            self._host,
            self._api_key,
            self._regs["position"],
            100,
        )
        self._position_raw = 100.0
        self._attr_available = True
        self.async_write_ha_state()

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        position = int(kwargs["position"])
        chameleon_position = self._to_chameleon_position(position)

        await set_state(
            self.hass,
            self._host,
            self._api_key,
            self._regs["position"],
            chameleon_position,
        )

        self._position_raw = chameleon_position
        self._attr_available = True
        self.async_write_ha_state()
