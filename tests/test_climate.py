"""Tests de l'entité thermostat (aucune commande réelle : transport simulé)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.climate import (
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mcz_maestro_gen1.const import DOMAIN
from custom_components.mcz_maestro_gen1.protocol import decode_info
from custom_components.mcz_maestro_gen1.transport import MaestroConnectionError

from .conftest import ENTRY_DATA, FAKE_SERIAL

WRITE = "custom_components.mcz_maestro_gen1.transport.CloudTransport.async_write"


def _with_state(frame: str, code: int, setpoint2: int | None = None):
    parts = frame.split("|")
    parts[1] = f"{code:02x}"
    if setpoint2 is not None:
        parts[26] = f"{setpoint2:02x}"
    return decode_info("|".join(parts))


@pytest.fixture
async def climate_id(hass: HomeAssistant, mock_get_info) -> str:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=FAKE_SERIAL)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.command_settle_delay = 0
    entity_id = er.async_get(hass).async_get_entity_id(
        "climate", DOMAIN, f"{FAKE_SERIAL}_climate"
    )
    assert entity_id
    return entity_id


async def _call(hass, service, entity_id, **data):
    await hass.services.async_call(
        CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )


async def test_state_when_heating(hass: HomeAssistant, climate_id):
    state = hass.states.get(climate_id)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ATTR_HVAC_ACTION] == HVACAction.HEATING
    assert state.attributes["current_temperature"] == 20.0
    assert state.attributes[ATTR_TEMPERATURE] == 21.0
    assert state.attributes["min_temp"] == 10.0
    assert state.attributes["max_temp"] == 30.0
    assert state.attributes["target_temp_step"] == 0.5


@pytest.mark.parametrize(
    ("code", "mode", "action"),
    [
        # Le mode est l'interrupteur général (resté en Chauffe) ; l'action
        # reflète ce que fait le poêle.
        (0, HVACMode.HEAT, HVACAction.OFF),
        (40, HVACMode.HEAT, HVACAction.OFF),  # extinction
        (3, HVACMode.HEAT, HVACAction.HEATING),  # allumage
        (46, HVACMode.HEAT, HVACAction.IDLE),  # veille
        (50, HVACMode.OFF, HVACAction.OFF),  # alarme : thermostat mis sur Arrêt
    ],
)
async def test_state_mapping(
    hass: HomeAssistant, climate_id, mock_get_info, info_frame, code, mode, action
):
    mock_get_info.return_value = _with_state(info_frame, code)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(climate_id)
    assert state.state == mode
    assert state.attributes[ATTR_HVAC_ACTION] == action


async def test_set_temperature_sends_setpoint_and_refreshes(
    hass: HomeAssistant, climate_id, mock_get_info, info_frame
):
    calls_before = mock_get_info.call_count
    mock_get_info.return_value = _with_state(info_frame, 15, setpoint2=39)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, SERVICE_SET_TEMPERATURE, climate_id, temperature=19.5)
    write.assert_awaited_once()
    assert write.await_args.args == (42, 39)
    assert mock_get_info.call_count == calls_before + 1  # relecture immédiate
    assert hass.states.get(climate_id).attributes[ATTR_TEMPERATURE] == 19.5


async def test_same_temperature_sends_nothing(hass: HomeAssistant, climate_id):
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, SERVICE_SET_TEMPERATURE, climate_id, temperature=21)
    write.assert_not_awaited()


async def test_temperature_out_of_range_is_rejected(hass: HomeAssistant, climate_id):
    with patch(WRITE, new_callable=AsyncMock) as write:
        with pytest.raises(ServiceValidationError):
            await _call(hass, SERVICE_SET_TEMPERATURE, climate_id, temperature=35)
    write.assert_not_awaited()


async def test_turn_off_and_on(hass: HomeAssistant, climate_id, mock_get_info, info_frame):
    mock_get_info.return_value = _with_state(info_frame, 40)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, SERVICE_TURN_OFF, climate_id)
    assert write.await_args.args == (34, 40)
    assert hass.states.get(climate_id).state == HVACMode.OFF

    # Rallumage immédiat refusé (60 min minimum après une extinction)…
    with patch(WRITE, new_callable=AsyncMock) as write:
        with pytest.raises(HomeAssistantError, match="bloqué"):
            await _call(hass, SERVICE_SET_HVAC_MODE, climate_id, hvac_mode=HVACMode.HEAT)
    write.assert_not_awaited()
    assert "restart_blocked_until" in hass.states.get(climate_id).attributes

    # …autorisé une fois le délai écoulé.
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    entry.runtime_data.last_shutdown -= timedelta(minutes=61)
    mock_get_info.return_value = _with_state(info_frame, 0)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, SERVICE_SET_HVAC_MODE, climate_id, hvac_mode=HVACMode.HEAT)
    assert write.await_args.args == (34, 1)
    assert hass.states.get(climate_id).state == HVACMode.HEAT


async def test_turn_on_when_already_on_sends_nothing(hass: HomeAssistant, climate_id):
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, SERVICE_TURN_ON, climate_id)
    write.assert_not_awaited()


async def test_set_temperature_with_mode(
    hass: HomeAssistant, climate_id, mock_get_info, info_frame
):
    mock_get_info.return_value = _with_state(info_frame, 0)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.async_refresh()
    entry.runtime_data.last_shutdown = None  # pas d'extinction récente
    mock_get_info.return_value = _with_state(info_frame, 0, setpoint2=40)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(
            hass, SERVICE_SET_TEMPERATURE, climate_id, temperature=20, hvac_mode=HVACMode.HEAT
        )
    assert [c.args for c in write.await_args_list] == [(42, 40), (34, 1)]


async def test_command_failure_raises(hass: HomeAssistant, climate_id):
    with patch(WRITE, side_effect=MaestroConnectionError("down")):
        with pytest.raises(HomeAssistantError):
            await _call(hass, SERVICE_TURN_OFF, climate_id)


async def test_preset_follows_eco_flag(hass: HomeAssistant, climate_id, mock_get_info, info_frame):
    assert hass.states.get(climate_id).attributes["preset_mode"] == "comfort"
    parts = info_frame.split("|")
    parts[23] = "01"  # Eco activé
    mock_get_info.return_value = decode_info("|".join(parts))
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(climate_id).attributes["preset_mode"] == "eco"


async def test_set_preset_sends_eco_command(hass: HomeAssistant, climate_id):
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, "set_preset_mode", climate_id, preset_mode="eco")
    assert write.await_args.args == (41, 1)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, "set_preset_mode", climate_id, preset_mode="comfort")
    write.assert_not_awaited()  # déjà en confort


async def test_observed_shutdown_blocks_restart(
    hass: HomeAssistant, climate_id, mock_get_info, info_frame
):
    """Extinction faite depuis le panneau ou l'appli : le garde-fou s'applique aussi."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    mock_get_info.return_value = _with_state(info_frame, 40)
    await entry.runtime_data.async_refresh()
    mock_get_info.return_value = _with_state(info_frame, 0)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.restart_allowed_at() is not None
    with patch(WRITE, new_callable=AsyncMock) as write:
        with pytest.raises(HomeAssistantError, match="automatiquement"):
            await _call(hass, SERVICE_TURN_ON, climate_id)
    write.assert_not_awaited()


async def test_restart_guard_can_be_disabled(
    hass: HomeAssistant, climate_id, mock_get_info, info_frame
):
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    mock_get_info.return_value = _with_state(info_frame, 0)
    await entry.runtime_data.async_refresh()
    entry.runtime_data.min_restart_delay = timedelta(0)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _call(hass, SERVICE_TURN_ON, climate_id)
    assert write.await_args.args == (34, 1)
