"""Le thermostat comme interrupteur général ; le planning rallume le poêle."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.components.climate import HVACAction, HVACMode
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.mcz_maestro_gen1.const import DOMAIN

from .conftest import ENTRY_DATA, FAKE_SERIAL
from .test_boost import WRITE, ZONE, FakeStove, _ids, _info


async def _setup(hass, mock_get_info, info_frame, code=11, eco=False):
    hass.states.async_set(ZONE[0], "20.0")
    hass.states.async_set(ZONE[1], "20.0")
    mock_get_info.return_value = _info(info_frame, code=code, eco=eco)
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, unique_id=FAKE_SERIAL,
        options={"temperature_sensors": ZONE},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.command_settle_delay = 0
    return entry, _ids(hass)["climate"]


async def _schedule_slot(hass, climate_id, temperature):
    """Ce qu'envoie un créneau Scheduler (sans hvac_mode depuis la 0.2.1 :
    Scheduler en ferait un set_hvac_mode qui annulerait l'Arrêt)."""
    await hass.services.async_call(
        "climate", "set_temperature",
        {"entity_id": climate_id, "temperature": temperature},
        blocking=True,
    )


async def _set_mode(hass, climate_id, mode):
    await hass.services.async_call(
        "climate", "set_hvac_mode", {"entity_id": climate_id, "hvac_mode": mode},
        blocking=True,
    )


async def _observe(entry, stove, code):
    stove.set(code=code)
    await entry.runtime_data.async_refresh()


async def test_schedule_relights_stove_turned_off_from_panel(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    await _observe(entry, stove, 40)  # éteint depuis le panneau
    await _observe(entry, stove, 0)
    state = hass.states.get(cid)
    assert state.state == HVACMode.HEAT  # le thermostat reste en Chauffe
    assert state.attributes["hvac_action"] == HVACAction.OFF
    entry.runtime_data.last_shutdown -= timedelta(minutes=61)
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    assert (34, 1) in stove.sent


async def test_schedule_ignored_when_thermostat_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    with patch(WRITE, side_effect=stove.write):
        await _set_mode(hass, cid, HVACMode.OFF)
    assert (34, 40) in stove.sent
    await _observe(entry, stove, 0)
    entry.runtime_data.last_shutdown -= timedelta(minutes=61)
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 17)
    assert not any(p == 34 for p, _ in stove.sent)  # pas de rallumage
    state = hass.states.get(cid)
    assert state.state == HVACMode.OFF
    assert state.attributes["temperature"] == 17  # la consigne suit quand même


async def test_schedule_relight_waits_for_restart_delay(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    await _observe(entry, stove, 40)
    await _observe(entry, stove, 0)  # extinction il y a quelques instants
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    assert not any(p == 34 for p, _ in stove.sent)
    assert "relight_scheduled_at" in hass.states.get(cid).attributes
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert (34, 1) in stove.sent
    assert "relight_scheduled_at" not in hass.states.get(cid).attributes


async def test_schedule_never_interrupts_shutdown(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    entry.runtime_data.min_restart_delay = timedelta(0)
    await _observe(entry, stove, 41)  # refroidissement
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    assert not any(p == 34 for p, _ in stove.sent)
    stove.set(code=0)  # extinction terminée
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=16))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert (34, 1) in stove.sent


@pytest.mark.parametrize("code", [45, 46])
async def test_eco_stop_standby_is_left_alone(
    hass: HomeAssistant, mock_get_info, info_frame, code
):
    entry, cid = await _setup(hass, mock_get_info, info_frame, eco=True)
    stove = FakeStove(info_frame, mock_get_info, code=code, eco=True)
    await entry.runtime_data.async_refresh()
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    assert not any(p == 34 for p, _ in stove.sent)


async def test_panel_ignition_switches_thermostat_back_on(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    with patch(WRITE, side_effect=stove.write):
        await _set_mode(hass, cid, HVACMode.OFF)
    await _observe(entry, stove, 0)
    assert hass.states.get(cid).state == HVACMode.OFF
    await _observe(entry, stove, 3)  # allumé depuis le panneau
    assert hass.states.get(cid).state == HVACMode.HEAT


async def test_turning_on_in_ha_during_delay_schedules_relight(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    with patch(WRITE, side_effect=stove.write):
        await _set_mode(hass, cid, HVACMode.OFF)
        await _observe(entry, stove, 0)
        with pytest.raises(HomeAssistantError, match="automatiquement"):
            await _set_mode(hass, cid, HVACMode.HEAT)
    assert hass.states.get(cid).state == HVACMode.HEAT
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert (34, 1) in stove.sent


async def test_thermostat_off_is_restored_after_restart(
    hass: HomeAssistant, mock_get_info, info_frame
):
    mock_restore_cache(hass, [State("climate.poele_mcz", HVACMode.OFF, {})])
    entry, cid = await _setup(hass, mock_get_info, info_frame, code=0)
    assert cid == "climate.poele_mcz"
    assert hass.states.get(cid).state == HVACMode.OFF
    stove = FakeStove(info_frame, mock_get_info, code=0, eco=False)
    entry.runtime_data.last_shutdown = None
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    assert not any(p == 34 for p, _ in stove.sent)


async def test_boost_from_thermostat_off_restores_off(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    with patch(WRITE, side_effect=stove.write):
        await _set_mode(hass, cid, HVACMode.OFF)
    await _observe(entry, stove, 0)
    entry.runtime_data.last_shutdown = None
    with patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "button", "press", {"entity_id": _ids(hass)["boost"]}, blocking=True
        )
    assert (34, 1) in stove.sent
    assert hass.states.get(cid).state == HVACMode.HEAT
    await _observe(entry, stove, 11)
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert (34, 40) in stove.sent
    assert hass.states.get(cid).state == HVACMode.OFF


# --- Démarrage du matin ---------------------------------------------------------


async def _night(hass, entry, cid, stove):
    """Consigne de nuit 17 °C, poêle en puissance 1."""
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 17)
    stove.sent.clear()


@pytest.mark.parametrize(("zone", "power"), [("18.0", 4), ("20.0", 3)])
async def test_morning_slot_starts_at_power_3_or_4(
    hass: HomeAssistant, mock_get_info, info_frame, zone, power
):
    entry, cid = await _setup(hass, mock_get_info, info_frame, eco=True)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=True, power=1)
    await entry.runtime_data.async_refresh()
    await _night(hass, entry, cid, stove)
    hass.states.async_set(ZONE[0], zone)
    hass.states.async_set(ZONE[1], zone)
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    assert (36, power) in stove.sent


async def test_small_change_is_not_a_morning_start(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False, power=1)
    await entry.runtime_data.async_refresh()
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21.5)  # 21 -> 21,5
        await _schedule_slot(hass, cid, 17)  # baisse du soir
    assert not any(p == 36 for p, _ in stove.sent)


async def test_morning_power_held_30_min_in_comfort(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False, power=1)
    await entry.runtime_data.async_refresh()
    await _night(hass, entry, cid, stove)
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)  # zone 20 : puissance 3
    assert stove.power == 3
    hass.states.async_set(ZONE[0], "21.0")  # zone atteinte très vite
    hass.states.async_set(ZONE[1], "21.0")
    climate = hass.data["climate"].get_entity(cid)
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        await climate._async_regulate()
    assert not any(p == 36 for p, _ in stove.sent)  # tenue pendant 30 min
    freezer.tick(timedelta(minutes=31))
    with patch(WRITE, side_effect=stove.write):
        await climate._async_regulate()
    assert (36, 2) in stove.sent  # puis la régulation redescend d'un cran


async def test_morning_power_skipped_when_thermostat_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False, power=1)
    await entry.runtime_data.async_refresh()
    await _night(hass, entry, cid, stove)
    with patch(WRITE, side_effect=stove.write):
        await _set_mode(hass, cid, HVACMode.OFF)
        await _schedule_slot(hass, cid, 21)
    assert not any(p == 36 for p, _ in stove.sent)


async def test_slot_with_hvac_mode_heat_still_relights(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """Compatibilité : un créneau qui envoie encore hvac_mode heat rallume aussi."""
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    await _observe(entry, stove, 0)
    entry.runtime_data.last_shutdown -= timedelta(minutes=61)
    with patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "climate", "set_temperature",
            {"entity_id": cid, "temperature": 21, "hvac_mode": "heat"},
            blocking=True,
        )
    assert (34, 1) in stove.sent
