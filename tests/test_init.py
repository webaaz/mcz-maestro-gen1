"""Tests de mise en place, entités et diagnostics."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mcz_maestro_gen1.const import DOMAIN
from custom_components.mcz_maestro_gen1.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.mcz_maestro_gen1.transport import MaestroConnectionError

from .conftest import ENTRY_DATA, FAKE_MAC, FAKE_SERIAL

GET_INFO = "custom_components.mcz_maestro_gen1.transport.CloudTransport.async_get_info"


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=FAKE_SERIAL)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _state(hass: HomeAssistant, platform: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{FAKE_SERIAL}_{key}")
    assert entity_id, key
    return hass.states.get(entity_id)


async def test_setup_and_entities(hass: HomeAssistant, mock_get_info):
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED

    assert _state(hass, "sensor", "stove_state").state == "power_5"
    assert _state(hass, "sensor", "ambient_temperature").state == "20.0"
    assert _state(hass, "sensor", "target_temperature").state == "21.0"
    assert _state(hass, "sensor", "fume_temperature").state == "214"
    assert _state(hass, "sensor", "power_level").state == "5"
    assert _state(hass, "sensor", "fan").state == "auto"
    assert _state(hass, "sensor", "ignitions").state == "158"
    assert _state(hass, "binary_sensor", "heating").state == "on"
    assert _state(hass, "binary_sensor", "alarm").state == "off"
    assert _state(hass, "binary_sensor", "eco_mode").state == "off"
    assert _state(hass, "binary_sensor", "connectivity").state == "on"

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_retry_when_cloud_down(hass: HomeAssistant):
    with patch(GET_INFO, side_effect=MaestroConnectionError("down")):
        entry = await _setup(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_connectivity_goes_off_on_failure(hass: HomeAssistant, mock_get_info):
    entry = await _setup(hass)
    mock_get_info.side_effect = MaestroConnectionError("down")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", "connectivity").state == "off"
    assert _state(hass, "sensor", "ambient_temperature").state == "unavailable"


async def test_diagnostics_redacts_identifiers(hass: HomeAssistant, mock_get_info):
    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = str(diag)
    assert FAKE_SERIAL not in text and FAKE_MAC not in text
    assert diag["entry"] == {"serial": "**REDACTED**", "mac": "**REDACTED**"}
    assert diag["state"] == "power_5"


async def test_default_intervals(hass: HomeAssistant, mock_get_info):
    entry = await _setup(hass)
    assert entry.runtime_data.update_interval.total_seconds() == 300
    assert entry.runtime_data.off_interval.total_seconds() == 1800


async def test_options_change_interval(hass: HomeAssistant, mock_get_info):
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 120, "scan_interval_off": 3600}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.active_interval.total_seconds() == 120
    assert coordinator.off_interval.total_seconds() == 3600
    assert coordinator.update_interval.total_seconds() == 120  # poêle allumé


@pytest.mark.parametrize(
    "intervals",
    [
        {"scan_interval": 30, "scan_interval_off": 1800},  # sous 60 s
        {"scan_interval": 300, "scan_interval_off": 7300},  # au-delà de 2 h
    ],
)
async def test_options_refuse_out_of_range_intervals(hass: HomeAssistant, mock_get_info, intervals):
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(result["flow_id"], intervals)


def _with_state(frame: str, code: int):
    from custom_components.mcz_maestro_gen1.protocol import decode_info

    parts = frame.split("|")
    parts[1] = f"{code:02x}"
    return decode_info("|".join(parts))


async def test_adaptive_interval(hass: HomeAssistant, mock_get_info, info_frame):
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    assert coordinator.update_interval.total_seconds() == 300  # puissance 5

    mock_get_info.return_value = _with_state(info_frame, 0)  # éteint
    await coordinator.async_refresh()
    assert coordinator.update_interval.total_seconds() == 1800

    for code in (40, 41, 3, 50):  # extinction, refroidissement, allumage, alarme
        mock_get_info.return_value = _with_state(info_frame, code)
        await coordinator.async_refresh()
        assert coordinator.update_interval.total_seconds() == 300, code


async def test_failure_keeps_current_interval(hass: HomeAssistant, mock_get_info, info_frame):
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    mock_get_info.return_value = _with_state(info_frame, 0)
    await coordinator.async_refresh()
    mock_get_info.side_effect = MaestroConnectionError("down")
    await coordinator.async_refresh()
    assert coordinator.update_interval.total_seconds() == 1800


async def test_refresh_after_command_goes_active(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    mock_get_info.return_value = _with_state(info_frame, 0)
    await coordinator.async_refresh()
    calls = mock_get_info.call_count
    mock_get_info.return_value = _with_state(info_frame, 3)  # allumage lancé
    await coordinator.async_refresh_after_command()
    assert mock_get_info.call_count == calls + 1
    assert coordinator.update_interval.total_seconds() == 300


async def test_remote_probe_alert(hass: HomeAssistant, mock_get_info, info_frame, freezer):
    from custom_components.mcz_maestro_gen1.protocol import decode_info

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    assert _state(hass, "binary_sensor", "remote_probe_problem").state == "off"

    # Valeur figée pendant plus de 6 h : alerte.
    freezer.tick(timedelta(hours=7))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", "remote_probe_problem").state == "on"

    # La valeur bouge à nouveau : plus d'alerte.
    parts = info_frame.split("|")
    parts[52] = "2a"
    mock_get_info.return_value = decode_info("|".join(parts))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", "remote_probe_problem").state == "off"

    # Sonde absente (255) : alerte immédiate.
    parts[52] = "ff"
    mock_get_info.return_value = decode_info("|".join(parts))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = _state(hass, "binary_sensor", "remote_probe_problem")
    assert state.state == "on"
    assert state.attributes["reason"] == "absente"


async def test_frozen_probe_alert_only_while_stove_on(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    """Pièce stable la nuit, poêle éteint : sonde immobile, ce n'est pas une
    panne. Les 6 h ne comptent que poêle allumé."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    mock_get_info.return_value = _with_state(info_frame, 0)
    for _ in range(4):  # 8 h éteint, valeur figée
        freezer.tick(timedelta(hours=2))
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", "remote_probe_problem").state == "off"

    # Allumé : il faut 6 h figées en chauffe, pas les 8 h de la nuit.
    mock_get_info.return_value = _with_state(info_frame, 15)
    freezer.tick(timedelta(hours=1))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", "remote_probe_problem").state == "off"
    freezer.tick(timedelta(hours=6))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", "remote_probe_problem").state == "on"

    # Éteint de nouveau : plus d'alerte.
    mock_get_info.return_value = _with_state(info_frame, 0)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", "remote_probe_problem").state == "off"
