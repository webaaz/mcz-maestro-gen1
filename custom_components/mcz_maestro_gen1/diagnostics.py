"""Diagnostics (numéro de série et MAC masqués)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_MAC, CONF_SERIAL
from .coordinator import MaestroConfigEntry

TO_REDACT = {CONF_SERIAL, CONF_MAC}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MaestroConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    info = coordinator.data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "last_update_success": coordinator.last_update_success,
        "info": asdict(info) if info else None,
        "state": info.state if info else None,
    }
