"""Thermostat en mode zone : régulation sur les thermomètres des pièces."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

from custom_components.mcz_maestro_gen1.const import DOMAIN
from custom_components.mcz_maestro_gen1.protocol import decode_info

from .conftest import ENTRY_DATA, FAKE_SERIAL

WRITE = "custom_components.mcz_maestro_gen1.transport.CloudTransport.async_write"
ZONE = ["sensor.temperature_piece_1", "sensor.temperature_piece_2"]


def _info(frame: str, code: int = 15, setpoint2: int | None = None):
    parts = frame.split("|")
    parts[1] = f"{code:02x}"
    if setpoint2 is not None:
        parts[26] = f"{setpoint2:02x}"
    return decode_info("|".join(parts))


async def _setup(hass: HomeAssistant) -> tuple[MockConfigEntry, str]:
    hass.states.async_set(ZONE[0], "23.0", {"device_class": "temperature"})
    hass.states.async_set(ZONE[1], "21.0", {"device_class": "temperature"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=ENTRY_DATA,
        unique_id=FAKE_SERIAL,
        options={"temperature_sensors": ZONE},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.command_settle_delay = 0
    entity_id = er.async_get(hass).async_get_entity_id(
        "climate", DOMAIN, f"{FAKE_SERIAL}_climate"
    )
    return entry, entity_id


def _entity(hass, entity_id):
    return hass.data["climate"].get_entity(entity_id)


async def test_zone_temperature_and_initial_target(hass: HomeAssistant, mock_get_info):
    _, entity_id = await _setup(hass)
    state = hass.states.get(entity_id)
    assert state.attributes["current_temperature"] == 22.0  # moyenne 23 / 21
    assert state.attributes[ATTR_TEMPERATURE] == 21.0  # reprise de la consigne poêle
    assert state.attributes["stove_setpoint"] == 21.0
    assert state.attributes["stove_probe_temperature"] == 20.0
    assert state.attributes["regulation_offset"] == 0.0


async def test_zone_temperature_follows_sensors(hass: HomeAssistant, mock_get_info):
    _, entity_id = await _setup(hass)
    hass.states.async_set(ZONE[1], "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).attributes["current_temperature"] == 23.0


async def test_set_target_sends_target_plus_offset(
    hass: HomeAssistant, mock_get_info, info_frame
):
    _, entity_id = await _setup(hass)
    mock_get_info.return_value = _info(info_frame, setpoint2=39)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_TEMPERATURE,
            {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 19.5},
            blocking=True,
        )
    assert write.await_args.args == (42, 39)
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_TEMPERATURE] == 19.5
    assert state.attributes["stove_setpoint"] == 19.5


async def test_regulation_step_raises_stove_setpoint_when_zone_cold(
    hass: HomeAssistant, mock_get_info, info_frame
):
    _, entity_id = await _setup(hass)
    hass.states.async_set(ZONE[0], "19.0")
    hass.states.async_set(ZONE[1], "19.0")  # zone à 19, voulu 21
    mock_get_info.return_value = _info(info_frame, setpoint2=43)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    assert (42, 43) in [c.args for c in write.await_args_list]  # 21 + 0,5
    assert hass.states.get(entity_id).attributes["regulation_offset"] == 0.5


async def test_regulation_inside_deadband_sends_nothing(
    hass: HomeAssistant, mock_get_info
):
    _, entity_id = await _setup(hass)
    hass.states.async_set(ZONE[0], "21.1")
    hass.states.async_set(ZONE[1], "20.9")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    assert not any(c.args[0] == 42 for c in write.await_args_list)


async def test_no_regulation_when_stove_off(hass: HomeAssistant, mock_get_info, info_frame):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _info(info_frame, code=0)
    await entry.runtime_data.async_refresh()
    hass.states.async_set(ZONE[0], "15.0")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    write.assert_not_awaited()
    assert hass.states.get(entity_id).attributes["hvac_action"] == "off"


async def test_no_regulation_without_sensors(hass: HomeAssistant, mock_get_info):
    _, entity_id = await _setup(hass)
    hass.states.async_set(ZONE[0], "unavailable")
    hass.states.async_set(ZONE[1], "unknown")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    write.assert_not_awaited()


async def test_regulation_never_turns_stove_on_or_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    _, entity_id = await _setup(hass)
    hass.states.async_set(ZONE[0], "28.0")
    hass.states.async_set(ZONE[1], "28.0")
    mock_get_info.return_value = _info(info_frame, setpoint2=41)
    with patch(WRITE, new_callable=AsyncMock) as write:
        for _ in range(3):
            await _entity(hass, entity_id)._async_regulate()
    assert all(call.args[0] in (42, 36) for call in write.await_args_list)


async def test_restores_target_and_offset(hass: HomeAssistant, mock_get_info):
    mock_restore_cache(
        hass,
        [State("climate.poele_mcz", "heat", {ATTR_TEMPERATURE: 20.0, "regulation_offset": 1.5})],
    )
    _, entity_id = await _setup(hass)
    assert entity_id == "climate.poele_mcz"
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_TEMPERATURE] == 20.0
    assert state.attributes["regulation_offset"] == 1.5


@pytest.mark.parametrize("value", ["19.0", "not a number"])
async def test_bad_sensor_values_are_ignored(hass: HomeAssistant, mock_get_info, value):
    _, entity_id = await _setup(hass)
    hass.states.async_set(ZONE[0], value)
    await hass.async_block_till_done()
    expected = 20.0 if value == "19.0" else 21.0
    assert hass.states.get(entity_id).attributes["current_temperature"] == expected


@pytest.mark.parametrize("code", [3, 10, 46, 40])  # allumage, stabilisation, veille, extinction
async def test_no_regulation_unless_actually_heating(
    hass: HomeAssistant, mock_get_info, info_frame, code
):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _info(info_frame, code=code)
    await entry.runtime_data.async_refresh()
    hass.states.async_set(ZONE[0], "15.0")
    hass.states.async_set(ZONE[1], "15.0")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    write.assert_not_awaited()
    assert hass.states.get(entity_id).attributes["regulation_offset"] == 0.0


async def test_correction_frozen_in_eco_mode(hass: HomeAssistant, mock_get_info, info_frame):
    entry, entity_id = await _setup(hass)
    parts = info_frame.split("|")
    parts[23] = "01"  # Eco stop actif, poêle en puissance 5
    mock_get_info.return_value = decode_info("|".join(parts))
    await entry.runtime_data.async_refresh()
    hass.states.async_set(ZONE[0], "15.0")
    hass.states.async_set(ZONE[1], "15.0")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    write.assert_not_awaited()


def _burning(frame: str, power: int = 11, eco: bool = False, code: int | None = None):
    parts = frame.split("|")
    parts[1] = f"{code if code is not None else power:02x}"
    parts[29] = f"{power:02x}"
    parts[23] = "01" if eco else "00"
    return decode_info("|".join(parts))


async def _hot_zone(hass, value: str = "23.0"):
    hass.states.async_set(ZONE[0], value)
    hass.states.async_set(ZONE[1], value)
    await hass.async_block_till_done()


async def test_overheat_cut_after_delay_then_back_to_comfort(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, entity_id = await _setup(hass)  # consigne zone 21 °C
    coordinator = entry.runtime_data
    mock_get_info.return_value = _burning(info_frame, power=11)  # puissance 1
    await coordinator.async_refresh()
    await _hot_zone(hass, "23.0")  # +2 °C > seuil 1,5
    climate = _entity(hass, entity_id)
    logbook = []
    hass.bus.async_listen("logbook_entry", lambda e: logbook.append(e.data["message"]))

    with patch(WRITE, new_callable=AsyncMock) as write:
        await climate._async_regulate()  # début du dépassement
        assert not any(c.args[0] == 41 for c in write.await_args_list)
        freezer.tick(timedelta(minutes=21))
        mock_get_info.return_value = _burning(info_frame, power=11, eco=True)
        await climate._async_regulate()
    assert (41, 1) in [c.args for c in write.await_args_list]
    state = hass.states.get(entity_id)
    assert state.attributes["overheat_cut"] is True
    assert state.attributes["preset_mode"] == "comfort"  # le choix reste Confort
    await hass.async_block_till_done()
    assert any("coupure de sécurité" in m for m in logbook)

    # Le poêle s'est éteint puis rallumé, la zone est redescendue sous la consigne.
    await _hot_zone(hass, "20.5")
    mock_get_info.return_value = _burning(info_frame, power=11, eco=False)
    with patch(WRITE, new_callable=AsyncMock) as write:
        coordinator.data = _burning(info_frame, power=11, eco=True)
        await climate._async_regulate()
    assert (41, 0) in [c.args for c in write.await_args_list]
    assert hass.states.get(entity_id).attributes["overheat_cut"] is False
    await hass.async_block_till_done()
    assert any("retour en Confort" in m for m in logbook)


async def test_no_overheat_cut_when_stove_not_at_low_power(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _burning(info_frame, power=14)  # puissance 4
    await entry.runtime_data.async_refresh()
    await _hot_zone(hass, "24.0")
    climate = _entity(hass, entity_id)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await climate._async_regulate()
        freezer.tick(timedelta(minutes=40))
        await climate._async_regulate()
    assert not any(c.args[0] == 41 for c in write.await_args_list)


async def test_short_overshoot_does_not_cut(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _burning(info_frame, power=11)
    await entry.runtime_data.async_refresh()
    climate = _entity(hass, entity_id)
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _hot_zone(hass, "23.0")
        await climate._async_regulate()
        freezer.tick(timedelta(minutes=15))
        await _hot_zone(hass, "21.5")  # redescendu sous le seuil : compteur remis à zéro
        await climate._async_regulate()
        freezer.tick(timedelta(minutes=15))
        await _hot_zone(hass, "23.0")
        await climate._async_regulate()
    assert not any(c.args[0] == 41 for c in write.await_args_list)


async def test_overheat_cut_disabled_with_zero_margin(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _burning(info_frame, power=11)
    await entry.runtime_data.async_refresh()
    climate = _entity(hass, entity_id)
    climate.overheat_margin = 0
    await _hot_zone(hass, "26.0")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await climate._async_regulate()
        freezer.tick(timedelta(minutes=60))
        await climate._async_regulate()
    assert not any(c.args[0] == 41 for c in write.await_args_list)


async def test_manual_preset_clears_overheat_cut(
    hass: HomeAssistant, mock_get_info, info_frame
):
    _, entity_id = await _setup(hass)
    climate = _entity(hass, entity_id)
    climate._overheat_cut = True
    with patch(WRITE, new_callable=AsyncMock):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_preset_mode",
            {ATTR_ENTITY_ID: entity_id, "preset_mode": "eco"},
            blocking=True,
        )
    assert hass.states.get(entity_id).attributes["overheat_cut"] is False


# --- Puissance pilotée par la zone (Confort) ----------------------------------


async def test_comfort_power_steps_up_when_zone_cold(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _burning(info_frame, power=11)  # puissance 1, Confort
    await entry.runtime_data.async_refresh()
    hass.states.async_set(ZONE[0], "19.0")
    hass.states.async_set(ZONE[1], "19.0")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    assert (36, 2) in [c.args for c in write.await_args_list]


async def test_eco_power_is_left_alone(hass: HomeAssistant, mock_get_info, info_frame):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _burning(info_frame, power=11, eco=True)
    await entry.runtime_data.async_refresh()
    hass.states.async_set(ZONE[0], "18.0")
    hass.states.async_set(ZONE[1], "18.0")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    assert not any(c.args[0] == 36 for c in write.await_args_list)


async def test_power_steps_down_when_zone_reached(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, entity_id = await _setup(hass)
    mock_get_info.return_value = _burning(info_frame, power=14)  # puissance 4
    await entry.runtime_data.async_refresh()
    hass.states.async_set(ZONE[0], "21.0")
    hass.states.async_set(ZONE[1], "21.0")
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _entity(hass, entity_id)._async_regulate()
    assert (36, 3) in [c.args for c in write.await_args_list]
