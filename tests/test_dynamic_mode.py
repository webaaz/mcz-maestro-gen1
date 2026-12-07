"""Mode dynamique imposé et vérifié quand Home Assistant pilote le poêle.

La régulation ne touche qu'à la consigne : c'est le mode dynamique du poêle
qui choisit la puissance. Repassé en manuel (appli, panneau, commande de
puissance), le poêle resterait à une puissance fixe : HA le remet en
dynamique (paramètre 149 = 1, validé en réel le 06/12/2026).
"""

from __future__ import annotations

import logging
from unittest.mock import patch

from homeassistant.core import HomeAssistant

from .test_boost import WRITE, FakeStove
from .test_ha_control import _setup, _switch

DYNAMIC_ON = (149, 1)


def _logbook(hass):
    messages: list[str] = []
    hass.bus.async_listen("logbook_entry", lambda e: messages.append(e.data["message"]))
    return messages


async def _read(hass, entry, stove):
    with patch(WRITE, side_effect=stove.write):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


async def test_manual_mode_is_switched_back_to_dynamic(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, _ = await _setup(hass, mock_get_info, info_frame)
    logbook = _logbook(hass)
    stove = FakeStove(info_frame, mock_get_info, dynamic=False, eco=False)
    await _read(hass, entry, stove)
    assert stove.sent == [DYNAMIC_ON]
    assert stove.dynamic
    assert any("mode dynamique" in m for m in logbook)

    # Déjà en dynamique : plus rien n'est envoyé.
    stove.sent.clear()
    await _read(hass, entry, stove)
    assert stove.sent == []


async def test_dynamic_mode_imposed_even_with_thermostat_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, _ = await _setup(hass, mock_get_info, info_frame, code=0)
    stove = FakeStove(info_frame, mock_get_info, code=0, eco=False)
    with patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "climate", "set_hvac_mode",
            {"entity_id": ids["climate"], "hvac_mode": "off"}, blocking=True,
        )
    stove.set(dynamic=False)
    await _read(hass, entry, stove)
    assert stove.sent == [DYNAMIC_ON]


async def test_dynamic_mode_not_imposed_when_control_off(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    await _switch(hass, sw, False)
    stove = FakeStove(info_frame, mock_get_info, dynamic=False, power=3, eco=False)
    await _read(hass, entry, stove)
    assert stove.sent == []  # l'appli MCZ a la main : manuel respecté


async def test_dynamic_mode_imposed_when_control_back_on(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, sw = await _setup(hass, mock_get_info, info_frame)
    await _switch(hass, sw, False)
    stove = FakeStove(info_frame, mock_get_info, dynamic=False, power=3, eco=False)
    await _read(hass, entry, stove)
    with patch(WRITE, side_effect=stove.write):
        await _switch(hass, sw, True)
        await hass.async_block_till_done()
    assert DYNAMIC_ON in stove.sent
    assert stove.dynamic


async def test_dynamic_mode_not_imposed_during_alarm(
    hass: HomeAssistant, mock_get_info, info_frame
):
    entry, ids, _ = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=51, dynamic=False, eco=False)
    await _read(hass, entry, stove)
    assert stove.sent == []


async def test_stove_refusing_dynamic_mode_is_reported_once(
    hass: HomeAssistant, mock_get_info, info_frame, caplog
):
    entry, ids, _ = await _setup(hass, mock_get_info, info_frame)
    logbook = _logbook(hass)
    stove = FakeStove(info_frame, mock_get_info, dynamic=False, accepts_dynamic=False, eco=False)
    with caplog.at_level(logging.WARNING):
        await _read(hass, entry, stove)
    assert stove.sent == [DYNAMIC_ON]
    assert "refuse le mode dynamique" in caplog.text
    assert any("refuse le mode dynamique" in m for m in logbook)

    # Pas d'insistance à chaque lecture…
    stove.sent.clear()
    await _read(hass, entry, stove)
    await _read(hass, entry, stove)
    assert stove.sent == []

    # … jusqu'à ce que le poêle repasse en dynamique puis en ressorte.
    stove.set(dynamic=True)
    await _read(hass, entry, stove)
    stove.accepts_dynamic = True
    stove.set(dynamic=False)
    await _read(hass, entry, stove)
    assert stove.sent == [DYNAMIC_ON]
