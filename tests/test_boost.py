"""Boost : consigne relevée pour une durée limitée, retour automatique ensuite."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.mcz_maestro_gen1.const import DOMAIN
from custom_components.mcz_maestro_gen1.protocol import decode_info

from .conftest import ENTRY_DATA, FAKE_SERIAL

WRITE = "custom_components.mcz_maestro_gen1.transport.CloudTransport.async_write"
ZONE = ["sensor.temperature_piece_1", "sensor.temperature_piece_2"]


def _info(
    frame: str,
    code: int = 11,
    eco: bool = False,
    setpoint2: int | None = None,
    power: int | None = None,
    dynamic: bool = True,
):
    parts = frame.split("|")
    parts[18] = parts[22] = "01" if dynamic else "00"
    parts[1] = f"{code:02x}"
    if power is not None:
        parts[29] = f"{10 + power:02x}"
    parts[23] = "01" if eco else "00"
    if setpoint2 is not None:
        parts[26] = f"{setpoint2:02x}"
    return decode_info("|".join(parts))


class FakeStove:
    """Poêle simulé : les commandes modifient l'état renvoyé par les lectures."""

    def __init__(
        self, frame: str, mock_get_info, code=11, eco=True, setpoint2=42, power=1,
        dynamic=True, accepts_dynamic=True, ignores=(),
    ):
        self.ignores = set(ignores)  # paramètres acceptés mais sans effet
        self.frame, self.mock = frame, mock_get_info
        self.code, self.eco, self.setpoint2, self.power = code, eco, setpoint2, power
        self.dynamic, self.accepts_dynamic = dynamic, accepts_dynamic
        self.sent: list[tuple[int, int]] = []
        self._publish()

    def _publish(self):
        self.mock.side_effect = None
        self.mock.return_value = _info(
            self.frame, self.code, self.eco, self.setpoint2, power=self.power,
            dynamic=self.dynamic,
        )

    async def write(self, param: int, value: int):
        self.sent.append((param, value))
        if param in self.ignores:
            return
        if param == 42:
            self.setpoint2 = value
        elif param == 41:
            self.eco = bool(value)
            if value:  # observé : l'Eco stop active aussi le mode dynamique
                self.dynamic = True
        elif param == 149:
            self.dynamic = self.dynamic or self.accepts_dynamic
        elif param == 34:
            self.code = 3 if value == 1 else 40
        elif param == 36:
            self.power = value
            if 11 <= self.code <= 15:
                self.code = 10 + value
        self._publish()

    def set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self._publish()


def _ids(hass):
    reg = er.async_get(hass)
    return {
        key: reg.async_get_entity_id(platform, DOMAIN, f"{FAKE_SERIAL}_{key}")
        for platform, key in [
            ("climate", "climate"),
            ("button", "boost"),
            ("sensor", "boost_until"),
        ]
    }


@pytest.fixture
async def setup(hass: HomeAssistant, mock_get_info, info_frame):
    hass.states.async_set(ZONE[0], "20.0")
    hass.states.async_set(ZONE[1], "20.0")
    mock_get_info.return_value = _info(info_frame, eco=True)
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
    return entry, _ids(hass)


async def _press(hass, button_id):
    await hass.services.async_call(
        "button", "press", {"entity_id": button_id}, blocking=True
    )


async def test_boost_button_starts_then_ends_automatically(
    hass: HomeAssistant, setup, mock_get_info, info_frame, freezer
):
    _, ids = setup
    stove = FakeStove(info_frame, mock_get_info, eco=True)
    with patch(WRITE, side_effect=stove.write):
        await _press(hass, ids["boost"])
    assert (42, 48) in stove.sent  # zone 21 + 2 = 23, + correction 1 = 24 °C
    assert (41, 0) in stove.sent  # Eco stop coupé
    assert not any(a[0] == 34 for a in stove.sent)  # déjà allumé : pas d'allumage
    climate = hass.states.get(ids["climate"])
    assert climate.attributes["preset_mode"] == "boost"
    assert climate.attributes["temperature"] == 23.0
    assert hass.states.get(ids["boost_until"]).state not in ("unknown", "unavailable")

    # Toujours 1 h : encore en boost à 50 min, fini à 61 min.
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=50))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(ids["climate"]).attributes["preset_mode"] == "boost"
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=11))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    # Retour vers 21 + correction (la correction a pu avancer pendant l'heure).
    assert any(p == 42 and v in (44, 45) for p, v in stove.sent)
    assert (41, 1) in stove.sent
    climate = hass.states.get(ids["climate"])
    assert climate.attributes["preset_mode"] == "eco"
    assert climate.attributes["temperature"] == 21.0
    assert hass.states.get(ids["boost_until"]).state == "unknown"


async def test_second_press_stops_boost(hass: HomeAssistant, setup, mock_get_info, info_frame):
    _, ids = setup
    stove = FakeStove(info_frame, mock_get_info, eco=True)
    with patch(WRITE, side_effect=stove.write):
        await _press(hass, ids["boost"])
        assert hass.states.get(ids["climate"]).attributes["preset_mode"] == "boost"
        await _press(hass, ids["boost"])
    assert hass.states.get(ids["climate"]).attributes["preset_mode"] == "eco"


async def test_boost_relights_stove_and_keeps_it_on_when_thermostat_heats(
    hass: HomeAssistant, setup, mock_get_info, info_frame, freezer
):
    entry, ids = setup
    stove = FakeStove(info_frame, mock_get_info, code=0, eco=False)
    await entry.runtime_data.async_refresh()
    entry.runtime_data.last_shutdown = None
    with patch(WRITE, side_effect=stove.write):
        await _press(hass, ids["boost"])
    assert (34, 1) in stove.sent

    stove.set(code=11)  # allumage terminé
    await entry.runtime_data.async_refresh()
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    # Éteint avant le boost (alarme, délai…) mais thermostat sur Chauffe : il
    # reste allumé (incident du 06/12 : le boost de relance l'avait rééteint).
    assert (34, 40) not in stove.sent


async def test_boost_refused_during_shutdown(
    hass: HomeAssistant, setup, mock_get_info, info_frame
):
    entry, ids = setup
    mock_get_info.return_value = _info(info_frame, code=41)  # refroidissement
    await entry.runtime_data.async_refresh()
    with patch(WRITE, new_callable=AsyncMock) as write:
        with pytest.raises(HomeAssistantError, match="Extinction en cours"):
            await _press(hass, ids["boost"])
    write.assert_not_awaited()


async def test_boost_overrides_restart_guard_with_warning(
    hass: HomeAssistant, setup, mock_get_info, info_frame
):
    entry, ids = setup
    mock_get_info.return_value = _info(info_frame, code=40)
    await entry.runtime_data.async_refresh()
    mock_get_info.return_value = _info(info_frame, code=0)
    await entry.runtime_data.async_refresh()  # extinction récente : garde-fou actif
    assert entry.runtime_data.restart_allowed_at() is not None
    logbook = []
    hass.bus.async_listen("logbook_entry", lambda e: logbook.append(e.data["message"]))
    with patch(WRITE, new_callable=AsyncMock) as write:
        await _press(hass, ids["boost"])
    await hass.async_block_till_done()
    assert (34, 1) in [c.args for c in write.await_args_list]
    assert any("rallumage forcé" in m for m in logbook)


async def test_schedule_change_during_boost_becomes_return_target(
    hass: HomeAssistant, setup, mock_get_info, info_frame
):
    _, ids = setup
    with patch(WRITE, new_callable=AsyncMock):
        await _press(hass, ids["boost"])
        await hass.services.async_call(
            "climate", "set_temperature",
            {"entity_id": ids["climate"], "temperature": 19.0}, blocking=True,
        )
        assert hass.states.get(ids["climate"]).attributes["temperature"] == 21.0  # 19 + 2
        await _press(hass, ids["boost"])
    assert hass.states.get(ids["climate"]).attributes["temperature"] == 19.0


async def test_choosing_comfort_ends_boost_in_comfort(
    hass: HomeAssistant, setup, mock_get_info, info_frame
):
    _, ids = setup
    mock_get_info.return_value = _info(info_frame, eco=False)
    with patch(WRITE, new_callable=AsyncMock):
        await _press(hass, ids["boost"])
    with patch(WRITE, new_callable=AsyncMock) as write:
        await hass.services.async_call(
            "climate", "set_preset_mode",
            {"entity_id": ids["climate"], "preset_mode": "comfort"}, blocking=True,
        )
    assert not any(c.args == (41, 1) for c in write.await_args_list)
    assert hass.states.get(ids["climate"]).attributes["preset_mode"] == "comfort"


async def test_boost_sends_no_power(
    hass: HomeAssistant, setup, mock_get_info, info_frame, freezer
):
    entry, ids = setup
    stove = FakeStove(info_frame, mock_get_info, eco=True, power=1)
    with patch(WRITE, side_effect=stove.write):
        await entry.runtime_data.async_refresh()  # éco + zone : la zone décide
        await _press(hass, ids["boost"])
        freezer.tick(timedelta(minutes=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert not any(p == 36 for p, _ in stove.sent)


async def test_alarm_during_boost_cancels_it(
    hass: HomeAssistant, setup, mock_get_info, info_frame, freezer
):
    entry, ids = setup
    stove = FakeStove(info_frame, mock_get_info, eco=True)
    with patch(WRITE, side_effect=stove.write):
        await _press(hass, ids["boost"])
    assert hass.states.get(ids["climate"]).attributes["preset_mode"] == "boost"

    stove.set(code=51)  # A02 pendant le boost
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    climate = hass.states.get(ids["climate"])
    assert climate.state == "off"
    assert climate.attributes["preset_mode"] != "boost"
    assert climate.attributes["temperature"] == 21.0  # consigne d'avant le boost
    assert hass.states.get(ids["boost_until"]).state == "unknown"

    # La fin prévue du boost n'envoie plus rien.
    stove.sent.clear()
    with patch(WRITE, side_effect=stove.write):
        freezer.tick(timedelta(minutes=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert stove.sent == []
