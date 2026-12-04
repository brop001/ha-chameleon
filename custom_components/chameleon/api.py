from __future__ import annotations

from typing import Callable
import logging
import time

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def get_state(
    hass: HomeAssistant,
    host: str,
    api_key: str,
    register_id: int,
) -> float:
    """Read a Chameleon state register once."""
    session = async_get_clientsession(hass)
    url = f"http://{host}/v1/states/{register_id}"
    headers = {"Authorization": f"Bearer {api_key}"}
    started = time.monotonic()
    _LOGGER.debug("Chameleon API GET %s", url)
    async with session.get(url, headers=headers) as response:
        body = await response.text()
        elapsed = time.monotonic() - started
        _LOGGER.debug(
            "Chameleon API GET %s -> HTTP %s in %.3fs, response=%s",
            url, response.status, elapsed, body,
        )
        response.raise_for_status()
        return float(body)


async def set_state(
    hass: HomeAssistant,
    host: str,
    api_key: str,
    register_id: int,
    value: float,
) -> None:
    """Write a Chameleon state register."""
    session = async_get_clientsession(hass)
    url = f"http://{host}/v1/states/{register_id}"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "text/plain",
    }
    started = time.monotonic()
    _LOGGER.debug("Chameleon API PUT %s value=%s", url, value)
    async with session.put(url, headers=headers, data=str(value)) as response:
        elapsed = time.monotonic() - started
        _LOGGER.debug(
            "Chameleon API PUT %s value=%s -> HTTP %s in %.3fs",
            url, value, response.status, elapsed,
        )
        response.raise_for_status()


def register_handler(
    hass: HomeAssistant,
    register_id: int,
    handler: Callable[[float], None],
) -> None:
    hass.data[DOMAIN]["handlers"][register_id] = handler


def unregister_handlers(
    hass: HomeAssistant,
    register_ids: list[int],
) -> None:
    handlers = hass.data[DOMAIN]["handlers"]
    for register_id in register_ids:
        handlers.pop(register_id, None)


def register_zone_handler(
    hass: HomeAssistant,
    source: str,
    zone: str,
    handler: Callable[[object], None],
) -> None:
    hass.data[DOMAIN]["zone_handlers"][(source, zone)] = handler


def unregister_zone_handlers(
    hass: HomeAssistant,
    keys: list[tuple[str, str]],
) -> None:
    handlers = hass.data[DOMAIN]["zone_handlers"]
    for key in keys:
        handlers.pop(key, None)


def register_zone_snapshot_handler(
    hass: HomeAssistant,
    zone: str,
    handler: Callable[[object], None],
) -> None:
    """Register a callback for periodic zone snapshots."""
    hass.data[DOMAIN].setdefault("zone_snapshot_handlers", {}).setdefault(zone, []).append(handler)


def unregister_zone_snapshot_handler(
    hass: HomeAssistant,
    zone: str,
    handler: Callable[[object], None],
) -> None:
    """Unregister a periodic zone snapshot callback."""
    handlers = hass.data[DOMAIN].setdefault("zone_snapshot_handlers", {})
    zone_handlers = handlers.get(zone, [])
    if handler in zone_handlers:
        zone_handlers.remove(handler)
    if not zone_handlers:
        handlers.pop(zone, None)


def dispatch_zone_snapshot(
    hass: HomeAssistant,
    zone: str,
    payload: object,
) -> None:
    """Dispatch a freshly-read zone snapshot to all local entities."""
    handlers = hass.data[DOMAIN].setdefault("zone_snapshot_handlers", {}).get(zone, [])
    for handler in list(handlers):
        try:
            handler(payload)
        except Exception:  # noqa: BLE001
            import logging
            logging.getLogger(__name__).exception(
                "Error dispatching Chameleon zone snapshot for %s", zone
            )


async def get_heating_cooling_mode(
    hass: HomeAssistant,
    host: str,
    api_key: str,
) -> str:
    """Read the global heating/cooling mode."""
    session = async_get_clientsession(hass)
    url = f"http://{host}/v1/heating-cooling"
    headers = {"Authorization": f"Bearer {api_key}"}
    started = time.monotonic()
    _LOGGER.debug("Chameleon API GET %s", url)
    async with session.get(url, headers=headers) as response:
        payload = await response.json(content_type=None)
        elapsed = time.monotonic() - started
        _LOGGER.debug(
            "Chameleon API GET %s -> HTTP %s in %.3fs, response=%r",
            url, response.status, elapsed, payload,
        )
        response.raise_for_status()

    if isinstance(payload, dict):
        mode = payload.get("mode")
        if mode is not None:
            return str(mode).strip().lower()

    raise ValueError(f"Unexpected heating/cooling response: {payload!r}")


async def set_heating_cooling_mode(
    hass: HomeAssistant,
    host: str,
    api_key: str,
    mode: str,
) -> None:
    """Set the global heating/cooling mode."""
    session = async_get_clientsession(hass)
    url = f"http://{host}/v1/heating-cooling"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    started = time.monotonic()
    _LOGGER.debug("Chameleon API PUT %s payload=%r", url, {"mode": mode})
    async with session.put(
        url,
        headers=headers,
        json={"mode": mode},
    ) as response:
        elapsed = time.monotonic() - started
        _LOGGER.debug(
            "Chameleon API PUT %s payload=%r -> HTTP %s in %.3fs",
            url, {"mode": mode}, response.status, elapsed,
        )
        response.raise_for_status()


async def get_zone(
    hass: HomeAssistant,
    host: str,
    api_key: str,
    zone_id: int,
) -> object:
    """Read a heating/cooling zone."""
    session = async_get_clientsession(hass)
    url = f"http://{host}/v1/heating-cooling/zone/{zone_id}"
    headers = {"Authorization": f"Bearer {api_key}"}
    started = time.monotonic()
    _LOGGER.debug("Chameleon API GET %s", url)
    async with session.get(url, headers=headers) as response:
        payload = await response.json(content_type=None)
        elapsed = time.monotonic() - started
        _LOGGER.debug(
            "Chameleon API GET %s -> HTTP %s in %.3fs, response=%r",
            url, response.status, elapsed, payload,
        )
        response.raise_for_status()
        return payload


async def set_zone_parameters(
    hass: HomeAssistant,
    host: str,
    api_key: str,
    zone_id: int,
    parameters: dict[str, object],
) -> None:
    """Set one or more properties on a heating/cooling zone."""
    session = async_get_clientsession(hass)
    url = f"http://{host}/v1/heating-cooling/zone"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    # Chameleon expects ONE parameter object per request, not an array.
    # Example: {"id": 1, "parameter": "ecomode", "value": true}
    for parameter, value in parameters.items():
        payload = {
            "id": zone_id,
            "parameter": parameter,
            "value": value,
        }
        started = time.monotonic()
        _LOGGER.debug("Chameleon API PUT %s payload=%r", url, payload)
        async with session.put(
            url,
            headers=headers,
            json=payload,
        ) as response:
            elapsed = time.monotonic() - started
            _LOGGER.debug(
                "Chameleon API PUT %s payload=%r -> HTTP %s in %.3fs",
                url, payload, response.status, elapsed,
            )
            response.raise_for_status()
