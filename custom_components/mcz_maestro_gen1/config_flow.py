"""Config flow : numéro de série + MAC de l'étiquette « REMOTE »."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig

from .const import (
    CONF_BOOST_DELTA,
    CONF_MAC,
    CONF_MIN_RESTART_DELAY,
    CONF_OVERHEAT_DELAY,
    CONF_OVERHEAT_MARGIN,
    CONF_SCAN_INTERVAL,
    CONF_SCAN_INTERVAL_OFF,
    CONF_SERIAL,
    CONF_TEMPERATURE_SENSORS,
    DEFAULT_BOOST_DELTA,
    DEFAULT_MIN_RESTART_DELAY,
    DEFAULT_OVERHEAT_DELAY,
    DEFAULT_OVERHEAT_MARGIN,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_OFF,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .protocol import MaestroProtocolError, normalize_mac, normalize_serial
from .transport import (
    CloudTransport,
    MaestroConnectionError,
    MaestroError,
    MaestroNoResponseError,
)

SCHEMA = vol.Schema({vol.Required(CONF_SERIAL): str, vol.Required(CONF_MAC): str})


class MaestroConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> MaestroOptionsFlow:
        return MaestroOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                serial = normalize_serial(user_input[CONF_SERIAL])
                mac = normalize_mac(user_input[CONF_MAC])
            except MaestroProtocolError:
                errors["base"] = "invalid_format"
            else:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured()
                transport = CloudTransport(async_get_clientsession(self.hass), serial, mac)
                try:
                    await transport.async_get_info()
                except MaestroConnectionError:
                    errors["base"] = "cannot_connect"
                except MaestroNoResponseError:
                    errors["base"] = "no_response"
                except MaestroError:
                    errors["base"] = "unknown"
                else:
                    return self.async_create_entry(
                        title="Poêle MCZ", data={CONF_SERIAL: serial, CONF_MAC: mac}
                    )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input),
            errors=errors,
        )


class MaestroOptionsFlow(OptionsFlow):
    """Intervalles de lecture et thermomètres de la zone chauffée."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        interval = vol.All(
            vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): interval,
                vol.Required(
                    CONF_SCAN_INTERVAL_OFF,
                    default=opts.get(CONF_SCAN_INTERVAL_OFF, DEFAULT_SCAN_INTERVAL_OFF),
                ): interval,
                vol.Required(
                    CONF_MIN_RESTART_DELAY,
                    default=opts.get(CONF_MIN_RESTART_DELAY, DEFAULT_MIN_RESTART_DELAY),
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=240)),
                vol.Required(
                    CONF_OVERHEAT_MARGIN,
                    default=opts.get(CONF_OVERHEAT_MARGIN, DEFAULT_OVERHEAT_MARGIN),
                ): vol.All(vol.Coerce(float), vol.Range(min=0, max=5)),
                vol.Required(
                    CONF_OVERHEAT_DELAY,
                    default=opts.get(CONF_OVERHEAT_DELAY, DEFAULT_OVERHEAT_DELAY),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=180)),
                vol.Required(
                    CONF_BOOST_DELTA,
                    default=opts.get(CONF_BOOST_DELTA, DEFAULT_BOOST_DELTA),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=5)),
                vol.Optional(
                    CONF_TEMPERATURE_SENSORS,
                    default=opts.get(CONF_TEMPERATURE_SENSORS, []),
                ): EntitySelector(
                    EntitySelectorConfig(
                        domain="sensor", device_class="temperature", multiple=True
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
