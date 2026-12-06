"""Intégration MCZ Maestro (1re génération)."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_MAC, CONF_SERIAL
from .coordinator import MaestroConfigEntry, MaestroCoordinator
from .transport import CloudTransport

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: MaestroConfigEntry) -> bool:
    transport = CloudTransport(
        async_get_clientsession(hass), entry.data[CONF_SERIAL], entry.data[CONF_MAC]
    )
    coordinator = MaestroCoordinator(hass, entry, transport)
    # Lève ConfigEntryNotReady si le cloud ou le poêle ne répond pas.
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: MaestroConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MaestroConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
