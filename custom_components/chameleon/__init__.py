from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from aiohttp.web import Request, Response
from aiohttp.hdrs import METH_POST

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from homeassistant.exceptions import ConfigEntryNotReady

from .device_map import MAP_FILENAME, read_device_map
from .const import DOMAIN, WEBHOOK_ID

PLATFORMS = [
    "light",
    "binary_sensor",
    "cover",
    "fan",
    "switch",
    "climate",
]

_LOGGER = logging.getLogger(__name__)


def _parse_numeric_value(value: object) -> float:
    """Parse Chameleon State Register values including unit-suffixed strings.

    API Actors can send values such as ``25.4C`` or ``54.9%`` when the
    value placeholder is quoted.  The State Register REST API itself returns
    plain numbers, so accept both forms here.
    """
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(',', '.')
        try:
            return float(text)
        except ValueError:
            match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
            if match:
                return float(match.group(0))
    raise ValueError(f"Not a numeric value: {value!r}")


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up Chameleon."""
    hass.data.setdefault(
        DOMAIN,
        {"handlers": {}, "zone_handlers": {}, "zone_snapshot_handlers": {}},
    )
    webhook.async_register(
        hass,
        DOMAIN,
        "Chameleon API Actor",
        WEBHOOK_ID,
        _handle_webhook,
        allowed_methods=[METH_POST],
    )
    return True


async def _handle_webhook(
    hass: HomeAssistant,
    webhook_id: str,
    request: Request,
) -> Response:
    """Handle Chameleon API Actor push events."""
    payload = None
    raw_body = b""
    try:
        raw_body = await request.read()
        payload = json.loads(raw_body.decode("utf-8"))
        value = payload.get("value") if isinstance(payload, dict) else None
    except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError) as err:
        _LOGGER.warning(
            "CHAMELEON WEBHOOK JSON PARSE FAILED: error=%r raw_body=%r",
            err,
            raw_body,
        )
        return Response(status=400, text="Expected JSON body")

    register_id_text = request.query.get("register_id")
    if register_id_text is not None:
        try:
            register_id = int(register_id_text)
            numeric_value = _parse_numeric_value(value)
        except (ValueError, TypeError):
            _LOGGER.warning(
                "Invalid numeric Chameleon register payload: register_id=%s value=%r",
                register_id_text,
                value,
            )
            return Response(
                status=400,
                text='Expected ?register_id=N and numeric JSON {"value": ...}',
            )

        _LOGGER.debug(
            "Chameleon register webhook: register_id=%s raw_value=%r",
            register_id,
            value,
        )
        handler = hass.data.get(DOMAIN, {}).get("handlers", {}).get(register_id)
        if handler is None:
            _LOGGER.warning("No Chameleon handler for register %s", register_id)
            return Response(status=404, text="Unknown register")

        try:
            handler(numeric_value)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Error handling Chameleon register %s", register_id)
            return Response(status=500, text="Handler error")
        return Response(status=200)

    zone = request.query.get("zone")
    source = request.query.get("source")
    if zone and source:
        # Chameleon API Actors can use slightly different source labels
        # depending on how the Actor was configured. Accept the documented
        # Zone* names plus the lower/legacy aliases used by earlier CSVs.
        source_aliases = {
            "ZoneTargetState": ["ZoneTargetState", "target_state"],
            "ZoneTargetTemperature": ["ZoneTargetTemperature", "target_temperature"],
            "ZoneCurrentTemperature": ["ZoneCurrentTemperature", "current_temperature"],
            "ZoneHumidity": ["ZoneHumidity", "humidity"],
            "ZoneEcoMode": ["ZoneEcoMode", "eco_mode"],
            "ZoneState": ["ZoneState", "zone_state"],
            "ZoneFanSpeed": ["ZoneFanSpeed", "fan_speed"],
        }
        candidates = source_aliases.get(source, [source])
        handler = None
        for candidate in candidates:
            handler = (
                hass.data.get(DOMAIN, {})
                .get("zone_handlers", {})
                .get((candidate, zone))
            )
            if handler is not None:
                break

        _LOGGER.debug(
            "Chameleon zone webhook: zone=%s source=%s value=%r",
            zone,
            source,
            value,
        )
        if handler is None:
            _LOGGER.warning(
                "No Chameleon zone handler for source=%s zone=%s",
                source,
                zone,
            )
            return Response(status=404, text="Unknown zone handler")

        try:
            handler(value)
        except Exception:  # noqa: BLE001
            _LOGGER.exception(
                "Error handling Chameleon zone event source=%s zone=%s",
                source,
                zone,
            )
            return Response(status=500, text="Handler error")
        return Response(status=200)

    return Response(
        status=400,
        text="Expected register_id or zone+source query parameters",
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> bool:
    """Set up a Chameleon config entry."""
    path = Path(hass.config.path(MAP_FILENAME))
    try:
        device_map = await hass.async_add_executor_job(read_device_map, path)
    except (OSError, ValueError, SyntaxError) as err:
        raise ConfigEntryNotReady(f"Check Chameleon device map at {path}: {err}") from err
    hass.data[DOMAIN]["device_map"] = device_map
    # Avoid duplicate registrations when HA reloads the entry.
    hass.data.setdefault(DOMAIN, {}).setdefault("handlers", {})
    hass.data.setdefault(DOMAIN, {}).setdefault("zone_handlers", {})
    hass.data.setdefault(DOMAIN, {}).setdefault("zone_snapshot_handlers", {})
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> bool:
    """Unload Chameleon config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    return unloaded


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Upgrade the legacy entry in place, preserving its identity."""
    if entry.version == 1:
        data = dict(entry.data)
        data.pop("register_id", None)
        hass.config_entries.async_update_entry(entry, data=data, version=2)
        return True
    return entry.version == 2
