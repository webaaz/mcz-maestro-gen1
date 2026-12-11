"""Mode éco piloté par la zone (0.3.0) : HA décide de chauffer ou d'arrêter
d'après les thermomètres des pièces, le poêle exécute (RM-66 à RM-71).

Analyse du 07/12 : la sonde du poêle, au ras du sol derrière lui, plafonne vers
20,5 °C quand les pièces montent à 23 °C. On ne la laisse plus décider : la
consigne envoyée la place simplement au-dessus (chauffe) ou en dessous (arrêt)
de sa sonde.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.mcz_maestro_gen1.const import DOMAIN

from .conftest import ENTRY_DATA, FAKE_SERIAL
from .test_boost import WRITE, ZONE, FakeStove, _ids

HEAT, STOP = "heat", "stop"
POWER_ON, POWER_OFF = (34, 1), (34, 40)


class ZoneStove(FakeStove):
    """Poêle simulé dont on règle aussi la sonde (champ 6, °C × 2)."""

    def __init__(self, *args, probe: float = 20.0, **kwargs):
        self.probe = probe
        super().__init__(*args, **kwargs)

    def _publish(self):
        parts = self.frame.split("|")
        parts[6] = f"{round(self.probe * 2):02x}"
        self.frame = "|".join(parts)
        super()._publish()


async def _setup(
    hass: HomeAssistant,
    mock_get_info,
    info_frame,
    *,
    zone=("22.0", "22.0"),
    probe=20.0,
    code=11,
    setpoint2=42,
    eco=True,
):
    """Consigne de zone 21 °C (reprise de la consigne du poêle, 42 = 21 °C)."""
    hass.states.async_set(ZONE[0], zone[0], {"device_class": "temperature"})
    hass.states.async_set(ZONE[1], zone[1], {"device_class": "temperature"})
    stove = ZoneStove(
        info_frame, mock_get_info, code=code, eco=eco, setpoint2=setpoint2, probe=probe
    )
    options = {"temperature_sensors": ZONE}
    entry = MockConfigEntry(
        domain=DOMAIN, data=ENTRY_DATA, unique_id=FAKE_SERIAL, options=options
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.command_settle_delay = 0
    return entry, stove, _ids(hass)["climate"]


async def _zone(hass, first: str, second: str | None = None):
    hass.states.async_set(ZONE[0], first)
    hass.states.async_set(ZONE[1], second if second is not None else first)
    await hass.async_block_till_done()


def _demand(hass, cid):
    return hass.states.get(cid).attributes.get("zone_demand")


def _climate(hass, cid):
    return hass.data["climate"].get_entity(cid)


async def _call(hass, service, cid, **data):
    await hass.services.async_call(
        "climate", service, {"entity_id": cid, **data}, blocking=True
    )


# --- RM-66 / RM-67 : décision et consigne ------------------------------------


async def test_cold_zone_asks_for_heat(hass: HomeAssistant, mock_get_info, info_frame):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=46)  # veille
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "20.0")  # 21 − 1 : chauffe
        await _climate(hass, cid)._async_regulate()
        await hass.async_block_till_done()
    assert (42, 46) in stove.sent  # max(21 + 2 ; 20 + 1,5) = 23 °C
    assert POWER_ON not in stove.sent  # en veille : la consigne suffit
    assert _demand(hass, cid) == HEAT


async def test_warm_zone_asks_for_stop(hass: HomeAssistant, mock_get_info, info_frame):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, zone=("19.5", "19.5"))
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "21.0")
    assert stove.sent[-1] == (42, 32)  # 16 °C : sous la sonde → Eco stop
    assert _demand(hass, cid) == STOP
    assert POWER_OFF not in stove.sent  # le poêle s'arrête seul


async def test_between_thresholds_keeps_decision(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "19.0")
        assert _demand(hass, cid) == HEAT
        sent = len(stove.sent)
        await _zone(hass, "20.5")  # entre consigne − 1 et consigne
        assert _demand(hass, cid) == HEAT
        assert len(stove.sent) == sent
        await _zone(hass, "21.5")
        assert _demand(hass, cid) == STOP
        sent = len(stove.sent)
        await _zone(hass, "20.5")
        assert _demand(hass, cid) == STOP
        assert len(stove.sent) == sent


@pytest.mark.parametrize(("code", "expected"), [(11, HEAT), (46, STOP)])
async def test_first_decision_follows_stove(
    hass: HomeAssistant, mock_get_info, info_frame, code, expected
):
    """Au démarrage de HA, zone entre les deux seuils : on garde ce que fait
    le poêle (en chauffe → chauffe, en veille → arrêt)."""
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("20.5", "20.5"), code=code
    )
    with patch(WRITE, side_effect=stove.write):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert _demand(hass, cid) == expected


async def test_high_setpoint_stays_above_probe(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """Chauffe : si la sonde rattrape la consigne haute, le poêle s'arrêterait
    seul ; la consigne est remontée au-dessus de la sonde."""
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "19.0")
        assert stove.sent[-1] == (42, 46)  # 23 °C
        stove.set(code=15, probe=23.0)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert stove.sent[-1] == (42, 49)  # 23 + 1,5 = 24,5 °C


# --- RM-68 : réévaluation à chaque mesure --------------------------------------


async def test_sensor_change_triggers_decision(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """Pas besoin d'attendre le pas de 15 min : un thermomètre qui change suffit."""
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("21.0", "20.0"), code=46
    )
    with patch(WRITE, side_effect=stove.write):
        hass.states.async_set(ZONE[1], "19.0")  # moyenne 20,5 → 20
        await hass.async_block_till_done()
    assert stove.sent == [(42, 46)]


async def test_new_target_triggers_decision(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("20.5", "20.5"), code=46
    )
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_temperature", cid, temperature=22)  # 20,5 ≤ 22 − 1
        await hass.async_block_till_done()
    assert stove.sent == [(42, 48)]  # max(22 + 2 ; 20 + 1,5) = 24 °C
    assert _demand(hass, cid) == HEAT


async def test_no_write_when_nothing_changes(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "19.0")
        sent = len(stove.sent)
        stove.set(code=15)
        for value in ("19.1", "19.3", "19.2"):
            await _zone(hass, value)
            await entry.runtime_data.async_refresh()
            await _climate(hass, cid)._async_regulate()
            await hass.async_block_till_done()
    assert len(stove.sent) == sent


# --- RM-69 : pas d'allumage inutile -------------------------------------------


async def test_no_ignition_when_zone_warm(hass: HomeAssistant, mock_get_info, info_frame):
    """Allumage gaspillé du 07/12 à 01:06 : poêle éteint, zone à 22 °C, le
    thermostat remis sur Chauffe ne doit pas l'allumer."""
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=0)
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_hvac_mode", cid, hvac_mode="heat")
        await _call(hass, "set_temperature", cid, temperature=21)
        await hass.async_block_till_done()
    assert POWER_ON not in stove.sent
    assert _demand(hass, cid) == STOP


async def test_delayed_relight_skipped_when_zone_warm(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("19.0", "19.0"), code=0
    )
    entry.runtime_data.last_shutdown = dt_util.utcnow() - timedelta(minutes=10)
    with patch(WRITE, side_effect=stove.write):
        with pytest.raises(Exception):  # rallumage différé : message d'attente
            await _call(hass, "set_hvac_mode", cid, hvac_mode="heat")
        assert hass.states.get(cid).attributes.get("relight_scheduled_at")
        await _zone(hass, "22.0")  # la maison s'est réchauffée entre-temps
        freezer.tick(timedelta(minutes=55))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert POWER_ON not in stove.sent


async def test_cold_zone_lights_stove_that_is_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=0)
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_hvac_mode", cid, hvac_mode="heat")  # zone chaude
        assert POWER_ON not in stove.sent
        await _zone(hass, "19.5")
    assert POWER_ON in stove.sent
    assert (42, 46) in stove.sent


async def test_cold_zone_respects_restart_delay(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=0)
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_hvac_mode", cid, hvac_mode="heat")
        entry.runtime_data.last_shutdown = dt_util.utcnow() - timedelta(minutes=10)
        await _zone(hass, "19.5")
        assert POWER_ON not in stove.sent
        assert hass.states.get(cid).attributes.get("relight_scheduled_at")
        freezer.tick(timedelta(minutes=51))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert POWER_ON in stove.sent


# --- RM-70 : arrêt de secours ---------------------------------------------------


async def test_stove_still_burning_is_turned_off(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("19.5", "19.5"), probe=15.0
    )
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "21.0")  # arrêt : 16 °C envoyé, sonde à 15 → il continue
        freezer.tick(timedelta(minutes=30))
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert POWER_OFF not in stove.sent
        freezer.tick(timedelta(minutes=16))
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert POWER_OFF in stove.sent
    assert entry.runtime_data.last_shutdown is not None


async def test_stove_stopping_in_time_is_left_alone(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, zone=("19.5", "19.5"))
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "21.0")
        freezer.tick(timedelta(minutes=30))
        stove.set(code=46)  # Eco stop fait : veille
        await entry.runtime_data.async_refresh()
        freezer.tick(timedelta(minutes=30))
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert POWER_OFF not in stove.sent


# --- RM-71 : hors pilotage -----------------------------------------------------------


@pytest.mark.parametrize("case", ["control_off", "thermostat_off", "boost", "no_sensor"])
async def test_nothing_sent_when_not_driving(
    hass: HomeAssistant, mock_get_info, info_frame, case
):
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        if case == "control_off":
            entry.runtime_data.control_enabled = False
        elif case == "thermostat_off":
            await _call(hass, "set_hvac_mode", cid, hvac_mode="off")
        elif case == "boost":
            await _climate(hass, cid).async_start_boost(60)
            stove.set(eco=True)  # même si le poêle repasse en éco
        elif case == "no_sensor":
            await _zone(hass, "unavailable")
        await hass.async_block_till_done()
        stove.sent.clear()
        if case != "no_sensor":
            await _zone(hass, "18.0")
        await entry.runtime_data.async_refresh()
        await _climate(hass, cid)._async_regulate()
        await hass.async_block_till_done()
    assert stove.sent == []


# --- RM-72 : la zone reprend la main après un boost ----------------------------


def _setpoints(stove, since=0):
    return [value for param, value in stove.sent[since:] if param == 42]


async def test_stop_decision_applied_after_boost(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """07/12 15:10 : fin de boost, décision « arrêt » déjà envoyée avant le
    boost, consigne restée à 23 °C → arrêt de secours au lieu de l'Eco stop."""
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, zone=("19.5", "19.5"))
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "21.0")
        assert stove.sent[-1] == (42, 32)  # arrêt : 16 °C
        await _climate(hass, cid).async_start_boost(60)
        await hass.async_block_till_done()
        assert stove.setpoint2 > 32  # le boost a relevé la consigne
        since = len(stove.sent)
        await _climate(hass, cid).async_stop_boost()
        await hass.async_block_till_done()
    assert stove.eco
    assert _demand(hass, cid) == STOP
    assert _setpoints(stove, since)[-1] == 32  # 16 °C renvoyé : Eco stop


async def test_heat_decision_applied_after_comfort(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """Passage par le confort (qui écrit sa propre consigne) puis retour en
    éco : la consigne haute de la zone est renvoyée."""
    entry, stove, cid = await _setup(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        await _zone(hass, "19.0")
        assert stove.sent[-1] == (42, 46)  # chauffe : 23 °C
        await _call(hass, "set_preset_mode", cid, preset_mode="comfort")
        stove.set(setpoint2=40, code=11)  # le confort a écrit 20 °C
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        since = len(stove.sent)
        await _call(hass, "set_preset_mode", cid, preset_mode="eco")
        await hass.async_block_till_done()
    assert _demand(hass, cid) == HEAT
    assert _setpoints(stove, since)[-1] == 46


# --- RM-73 : éco rétabli après une relance hors de HA -----------------------------


async def test_external_relight_restores_eco(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """08/12 : A01 (réservoir vide), relance au panneau, poêle resté en confort."""
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("19.0", "19.0"), code=0, eco=False
    )
    with patch(WRITE, side_effect=stove.write):
        stove.set(code=3)  # rallumé au panneau
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert (41, 1) in stove.sent
    assert stove.eco


async def test_ha_ignition_keeps_chosen_mode(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """Confort choisi dans HA, poêle allumé par HA : le confort reste."""
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("19.0", "19.0"), code=0, eco=False
    )
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_hvac_mode", cid, hvac_mode="heat")
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert POWER_ON in stove.sent
    assert (41, 1) not in stove.sent


async def test_external_relight_left_alone_when_control_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("19.0", "19.0"), code=0, eco=False
    )
    entry.runtime_data.control_enabled = False
    with patch(WRITE, side_effect=stove.write):
        stove.set(code=3)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert stove.sent == []


async def test_external_relight_restores_comfort_chosen_in_ha(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """11/12 : soirée en Confort (créneau), poêle relancé au panneau en éco :
    HA remet le Confort, pas l'Eco stop."""
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("20.5", "20.5"), code=46
    )
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_preset_mode", cid, preset_mode="comfort")
        stove.set(code=0)  # arrêt (alarme acquittée, panne…)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        stove.set(code=3, eco=True)  # relancé au panneau, revenu en éco
        since = len(stove.sent)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert (41, 0) in stove.sent[since:]
    assert (41, 1) not in stove.sent[since:]
    assert not stove.eco


async def test_ha_preset_survives_restart(
    hass: HomeAssistant, mock_get_info, info_frame
):
    mock_restore_cache(
        hass,
        [State("climate.poele_mcz", "heat", {"temperature": 21.0, "ha_preset": "comfort"})],
    )
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("20.5", "20.5"), code=0, eco=True
    )
    assert hass.states.get(cid).attributes.get("ha_preset") == "comfort"
    with patch(WRITE, side_effect=stove.write):
        stove.set(code=3)  # relancé au panneau
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert (41, 0) in stove.sent
    assert (41, 1) not in stove.sent


# --- RM-74 : passage en Confort, consigne de la zone renvoyée --------------------


async def _eco_stop(hass, mock_get_info, info_frame, **kwargs):
    """Poêle en veille Eco stop, zone chaude : la zone a envoyé 16 °C."""
    entry, stove, cid = await _setup(
        hass, mock_get_info, info_frame, zone=("20.5", "20.5"), **kwargs
    )
    with patch(WRITE, side_effect=stove.write):
        if stove.code == 0:  # éteint : thermostat remis sur Chauffe
            await _call(hass, "set_hvac_mode", cid, hvac_mode="heat")
        await _zone(hass, "21.5")
    assert _demand(hass, cid) == STOP
    assert stove.setpoint2 == 32  # 16 °C
    return entry, stove, cid


async def test_comfort_resends_zone_target_from_eco_stop(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _eco_stop(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        since = len(stove.sent)
        await _call(hass, "set_preset_mode", cid, preset_mode="comfort")
        await hass.async_block_till_done()
    assert _setpoints(stove, since)[-1] == 42  # 21 °C, correction à zéro
    assert POWER_ON not in stove.sent  # en veille : la consigne suffit


async def test_comfort_and_same_target_sent_together(
    hass: HomeAssistant, mock_get_info, info_frame
):
    """Créneau Scheduler « Confort + 21 °C » : actions lancées sans attendre,
    consigne 21 °C identique à celle affichée."""
    entry, stove, cid = await _eco_stop(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        since = len(stove.sent)
        await hass.services.async_call(
            "climate", "set_preset_mode", {"entity_id": cid, "preset_mode": "comfort"}
        )
        await hass.services.async_call(
            "climate", "set_temperature", {"entity_id": cid, "temperature": 21.0}
        )
        await hass.async_block_till_done()
    assert not stove.eco
    assert stove.setpoint2 == 42
    assert _setpoints(stove, since)[-1] == 42


async def test_comfort_lights_stove_that_is_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _eco_stop(hass, mock_get_info, info_frame, code=0)
    assert POWER_ON not in stove.sent  # zone chaude : pas d'allumage en éco
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_preset_mode", cid, preset_mode="comfort")
        await hass.async_block_till_done()
    assert stove.setpoint2 == 42
    assert POWER_ON in stove.sent


async def test_comfort_respects_restart_delay(
    hass: HomeAssistant, mock_get_info, info_frame, freezer
):
    entry, stove, cid = await _eco_stop(hass, mock_get_info, info_frame, code=0)
    entry.runtime_data.last_shutdown = dt_util.utcnow() - timedelta(minutes=10)
    with patch(WRITE, side_effect=stove.write):
        await _call(hass, "set_preset_mode", cid, preset_mode="comfort")
        await hass.async_block_till_done()
        assert POWER_ON not in stove.sent
        assert hass.states.get(cid).attributes.get("relight_scheduled_at")
        freezer.tick(timedelta(minutes=51))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert POWER_ON in stove.sent


async def test_boost_keeps_its_setpoint_when_leaving_eco(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, stove, cid = await _eco_stop(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        since = len(stove.sent)
        await _call(hass, "set_preset_mode", cid, preset_mode="boost")
        await hass.async_block_till_done()
    assert not stove.eco
    assert _setpoints(stove, since)[-1] == 48  # 21 + 2 °C + correction 1 : boost
    assert 42 not in _setpoints(stove, since)


@pytest.mark.parametrize("why", ["control_off", "thermostat_off"])
async def test_leaving_eco_sends_nothing_when_not_driving(
    hass: HomeAssistant, mock_get_info, info_frame, why
):
    entry, stove, cid = await _eco_stop(hass, mock_get_info, info_frame, code=46)
    with patch(WRITE, side_effect=stove.write):
        if why == "thermostat_off":
            await _call(hass, "set_hvac_mode", cid, hvac_mode="off")
        else:
            entry.runtime_data.control_enabled = False
        since = len(stove.sent)
        stove.set(eco=False)  # confort choisi dans l'appli MCZ
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert stove.sent[since:] == []
