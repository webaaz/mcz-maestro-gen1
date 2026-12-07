"""Coupe-circuit « Pilotage par Home Assistant » : coupé, plus rien n'est écrit."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.mcz_maestro_gen1.const import DOMAIN

from .conftest import ENTRY_DATA, FAKE_SERIAL
from .test_boost import WRITE, ZONE, FakeStove, _ids, _info


def _switch_id(hass):
    return er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{FAKE_SERIAL}_ha_control"
    )


async def _setup(hass, mock_get_info, info_frame, code=11):
    hass.states.async_set(ZONE[0], "20.0")
    hass.states.async_set(ZONE[1], "20.0")
    mock_get_info.return_value = _info(info_frame, code=code)
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, unique_id=FAKE_SERIAL,
        options={"temperature_sensors": ZONE},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.command_settle_delay = 0
    return entry, _ids(hass), _switch_id(hass)


async def _switch(hass, switch_id, on):
    await hass.services.async_call(
        "switch", "turn_on" if on else "turn_off", {"entity_id": switch_id},
        blocking=True,
    )


async def test_switch_on_by_default(hass: HomeAssistant, mock_get_info, info_frame):
    _, ids, sw = await _setup(hass, mock_get_info, info_frame)
    assert hass.states.get(sw).state == "on"
    assert hass.states.get(ids["climate"]).attributes["ha_control"] is True


async def test_off_blocks_every_user_command(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, eco=False)
    await _switch(hass, sw, False)
    calls = [
        ("climate", "set_temperature", {"entity_id": ids["climate"], "temperature": 22}),
        ("climate", "set_hvac_mode", {"entity_id": ids["climate"], "hvac_mode": "off"}),
        ("climate", "set_preset_mode", {"entity_id": ids["climate"], "preset_mode": "eco"}),
        ("climate", "set_preset_mode", {"entity_id": ids["climate"], "preset_mode": "boost"}),
        ("button", "press", {"entity_id": ids["boost"]}),
    ]
    with patch(WRITE, side_effect=stove.write):
        for domain, service, data in calls:
            with pytest.raises(HomeAssistantError, match="Pilotage par Home Assistant coupé"):
                await hass.services.async_call(domain, service, data, blocking=True)
        # Dernier filet : même un appel direct n'atteint pas le poêle.
        with pytest.raises(HomeAssistantError):
            await entry.runtime_data.async_send_command(34, 40)
    assert stove.sent == []
    assert hass.states.get(ids["climate"]).attributes["ha_control"] is False


async def test_off_stops_regulation_and_relight(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, eco=False)
    await _switch(hass, sw, False)
    hass.states.async_set(ZONE[0], "17.0")
    hass.states.async_set(ZONE[1], "17.0")
    stove.set(code=0)  # poêle éteint depuis l'appli
    with patch(WRITE, side_effect=stove.write):
        for _ in range(8):  # 2 h : régulation et timers auraient agi
            freezer.tick(timedelta(minutes=15))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
    assert stove.sent == []


async def test_off_cancels_running_boost_without_sending(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    _, ids, sw = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, eco=False)
    with patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "button", "press", {"entity_id": ids["boost"]}, blocking=True
        )
    assert hass.states.get(ids["climate"]).attributes["preset_mode"] == "boost"
    stove.sent.clear()
    await _switch(hass, sw, False)
    state = hass.states.get(ids["climate"])
    assert state.attributes["preset_mode"] != "boost"
    assert state.attributes["temperature"] == 21.0  # consigne d'avant le boost
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(hours=2))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert stove.sent == []


async def test_back_on_relights_and_resends_target_immediately(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    entry.runtime_data.min_restart_delay = timedelta(0)
    stove = FakeStove(info_frame, mock_get_info, eco=False)
    await _switch(hass, sw, False)
    target = hass.states.get(ids["climate"]).attributes["temperature"]
    # Pendant la coupure : poêle éteint et consigne changée depuis l'appli.
    stove.set(code=0, setpoint2=40)
    await entry.runtime_data.async_refresh()
    with patch(WRITE, side_effect=stove.write):
        await _switch(hass, sw, True)
    assert (34, 1) in stove.sent  # rallumé tout de suite
    assert any(p == 42 and v == round(target * 2) for p, v in stove.sent)
    # Et les commandes refonctionnent.
    with patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "climate", "set_preset_mode",
            {"entity_id": ids["climate"], "preset_mode": "eco"}, blocking=True,
        )
    assert (41, 1) in stove.sent


async def test_back_on_with_thermostat_off_sends_nothing(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, eco=False)
    with patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "climate", "set_hvac_mode",
            {"entity_id": ids["climate"], "hvac_mode": "off"}, blocking=True,
        )
    await _switch(hass, sw, False)
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        await _switch(hass, sw, True)
    assert stove.sent == []


async def test_back_on_respects_restart_delay(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, eco=False)
    await _switch(hass, sw, False)
    stove.set(code=0)
    await entry.runtime_data.async_refresh()  # extinction vue à l'instant
    with patch(WRITE, side_effect=stove.write):
        await _switch(hass, sw, True)
    assert (34, 1) not in stove.sent
    assert "relight_scheduled_at" in hass.states.get(ids["climate"]).attributes


async def test_off_state_survives_restart(
    hass: HomeAssistant, mock_get_info, info_frame
):
    mock_restore_cache(hass, [State("switch.poele_mcz_ha_control", "off")])
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    assert sw == "switch.poele_mcz_ha_control"
    assert hass.states.get(sw).state == "off"
    assert entry.runtime_data.control_enabled is False


async def test_restored_offset_is_capped(hass: HomeAssistant, mock_get_info, info_frame):
    mock_restore_cache(hass, [State("climate.poele_mcz", "heat", {"temperature": 21, "regulation_offset": 3.0})])
    await _setup(hass, mock_get_info, info_frame)
    assert hass.states.get("climate.poele_mcz").attributes["regulation_offset"] == 2.0


async def test_slot_refused_during_cut_is_not_replayed_by_the_integration(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """Un créneau pendant la coupure est refusé ; à la reprise, HA renvoie sa
    consigne d'avant la coupure. Rejouer le créneau en cours est le rôle de
    l'automatisation de reprise (examples/)."""
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, eco=False)
    before = hass.states.get(ids["climate"]).attributes["temperature"]
    await _switch(hass, sw, False)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "climate", "set_temperature",
            {"entity_id": ids["climate"], "temperature": before - 2}, blocking=True,
        )
    assert hass.states.get(ids["climate"]).attributes["temperature"] == before
    stove.set(setpoint2=36)  # Emilia a mis 18 °C dans l'appli
    await entry.runtime_data.async_refresh()
    with patch(WRITE, side_effect=stove.write):
        await _switch(hass, sw, True)
    assert (42, round(before * 2)) in stove.sent
