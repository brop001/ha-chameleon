from __future__ import annotations

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import get_state, register_handler, set_state, unregister_handlers
from .const import CONF_API_KEY, CONF_HOST, DOMAIN

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([ChameleonFan(hass,entry,item) for item in hass.data[DOMAIN]["device_map"]["FANS"]], update_before_add=False)

class ChameleonFan(FanEntity):
    # Each fan is a separate HA device; show only its own short entity name.
    _attr_has_entity_name=False
    _attr_supported_features=FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
    def __init__(self,hass,entry,item):
        self.hass=hass; self._host=entry.data[CONF_HOST]; self._api_key=entry.data[CONF_API_KEY]; self._item=item; self._register_id=item['register_id']; self._is_on=False
        self._attr_name=item['name']; self._attr_unique_id=f"chameleon_{self._register_id}"; self._attr_should_poll=False
    @property
    def device_info(self):
        return DeviceInfo(
            identifiers={(DOMAIN, f"fan_{self._register_id}")},
            name=self._item["name"],
            manufacturer="Chameleon Smart Home",
            model=self._item["type"],
        )
    @property
    def is_on(self): return self._is_on
    async def async_added_to_hass(self):
        await super().async_added_to_hass(); register_handler(self.hass,self._register_id,self.async_set_chameleon_value)
        try: self.async_set_chameleon_value(await get_state(self.hass,self._host,self._api_key,self._register_id))
        except Exception: self._attr_available=False; self.async_write_ha_state()
    async def async_will_remove_from_hass(self): unregister_handlers(self.hass,[self._register_id])
    async def async_turn_on(self, percentage=None, preset_mode=None, **kwargs):
        # Home Assistant may pass percentage and preset_mode positionally even for
        # a simple on/off fan entity. Ignore them because the Chameleon fan
        # register used here is a binary value.
        await set_state(self.hass,self._host,self._api_key,self._register_id,1)
        self.async_set_chameleon_value(1)
    async def async_turn_off(self, **kwargs): await set_state(self.hass,self._host,self._api_key,self._register_id,0); self.async_set_chameleon_value(0)
    def async_set_chameleon_value(self,value): self._is_on=float(value)!=0; self._attr_available=True; self.async_write_ha_state()
