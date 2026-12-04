from __future__ import annotations

import voluptuous as vol
from homeassistant import config_entries

from .const import CONF_API_KEY, CONF_HOST, DEFAULT_PORT, DOMAIN


class ChameleonConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle Chameleon setup."""

    VERSION = 2

    async def async_step_user(self, user_input=None):
        """Handle initial setup."""
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            if ":" not in host:
                host = f"{host}:{DEFAULT_PORT}"
            return self.async_create_entry(
                title="Chameleon Smart Home",
                data={
                    CONF_HOST: host,
                    CONF_API_KEY: user_input[CONF_API_KEY].strip(),
                },
            )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Required(CONF_API_KEY): str,
                }
            ),
        )
