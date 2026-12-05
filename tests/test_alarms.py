"""Alarmes : table, capteur en clair, acquittement, planning suspendu."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.climate import HVACMode
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.mcz_maestro_gen1.alarms import ALARMS, alarm_info
from custom_components.mcz_maestro_gen1.const import DOMAIN
from custom_components.mcz_maestro_gen1.protocol import STATE_KEYS

from .conftest import FAKE_SERIAL
from .test_boost import WRITE, FakeStove
from .test_master_switch import _observe, _schedule_slot, _setup


def test_every_alarm_state_has_a_sheet():
    for code, key in STATE_KEYS.items():
        if key.startswith("alarm_"):
            info = ALARMS[code]
            assert info.code.lower() == key.removeprefix("alarm_")
            assert info.label and info.cause and info.action


def test_only_pellet_alarms_are_remotely_resettable():
    assert {i.code for i in ALARMS.values() if i.remote_reset} == {"A01", "A02"}
    assert {i.code for i in ALARMS.values() if i.pellets} == {"A01", "A02"}


def test_unknown_alarm_code():
    info = alarm_info(68)
    assert info is not None and "68" in info.label
    assert not info.remote_reset
    assert alarm_info(31) is None


def _id(hass, platform, key):
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{FAKE_SERIAL}_{key}")


async def test_alarm_sensor_and_planning_suspended(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, cid = await _setup(hass, mock_get_info, info_frame)
    sensor = _id(hass, "sensor", "alarm_detail")
    assert hass.states.get(sensor).state == "Aucune"
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    await _observe(entry, stove, 51)  # A02 : plus de flamme
    state = hass.states.get(sensor)
    assert state.state == "A02 – Pas de flamme"
    assert state.attributes["pellets"] is True
    assert "granulés" in state.attributes["action"]
    assert hass.states.get(cid).state == HVACMode.OFF  # planning suspendu
    await _observe(entry, stove, 0)  # alarme acquittée sur le poêle
    entry.runtime_data.last_shutdown = None
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    assert not any(p == 34 for p, _ in stove.sent)  # pas de rallumage automatique


async def test_unknown_alarm_is_logged(hass: HomeAssistant, mock_get_info, info_frame, caplog):
    entry, _ = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    await _observe(entry, stove, 72)
    assert hass.states.get(_id(hass, "sensor", "alarm_detail")).state == "Alarme inconnue (état 72)"
    assert "Alarme inconnue du poêle : état 72" in caplog.text


async def _enable_reset_button(hass, entry):
    reg = er.async_get(hass)
    bid = _id(hass, "button", "reset_alarm")
    assert reg.async_get(bid).disabled_by is not None  # désactivé par défaut
    reg.async_update_entity(bid, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.command_settle_delay = 0
    return bid


async def _press(hass, bid):
    await hass.services.async_call("button", "press", {"entity_id": bid}, blocking=True)


async def test_reset_allowed_for_pellet_alarm(hass: HomeAssistant, mock_get_info, info_frame):
    entry, _ = await _setup(hass, mock_get_info, info_frame)
    bid = await _enable_reset_button(hass, entry)
    stove = FakeStove(info_frame, mock_get_info, code=50, eco=False)
    await entry.runtime_data.async_refresh()
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _press(hass, bid)
    assert write.await_args.args == (1, 255)
    del stove


@pytest.mark.parametrize("code", [52, 53, 54, 63, 67])
async def test_reset_refused_for_safety_alarms(
    hass: HomeAssistant, mock_get_info, info_frame, code
):
    entry, _ = await _setup(hass, mock_get_info, info_frame)
    bid = await _enable_reset_button(hass, entry)
    FakeStove(info_frame, mock_get_info, code=code, eco=False)
    await entry.runtime_data.async_refresh()
    with patch(WRITE, new_callable=AsyncMock) as write:
        with pytest.raises(HomeAssistantError, match="interdit"):
            await _press(hass, bid)
    write.assert_not_awaited()


async def test_reset_refused_without_alarm(hass: HomeAssistant, mock_get_info, info_frame):
    entry, _ = await _setup(hass, mock_get_info, info_frame)
    bid = await _enable_reset_button(hass, entry)
    with patch(WRITE, new_callable=AsyncMock) as write:
        with pytest.raises(HomeAssistantError, match="Aucune alarme"):
            await _press(hass, bid)
    write.assert_not_awaited()
