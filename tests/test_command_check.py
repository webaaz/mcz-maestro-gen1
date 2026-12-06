"""Effet d'une commande vérifié à la relecture.

Une commande sans accusé est considérée comme partie (RM-12) : la relecture
qui suit dit si le poêle l'a vraiment appliquée. Sinon, avertissement.
"""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from .test_boost import WRITE, FakeStove
from .test_ha_control import _setup

WARNING = "sans effet"


def _logbook(hass):
    messages: list[str] = []
    hass.bus.async_listen("logbook_entry", lambda e: messages.append(e.data["message"]))
    return messages


async def _set_temperature(hass, climate_id, temperature):
    await hass.services.async_call(
        "climate", "set_temperature",
        {"entity_id": climate_id, "temperature": temperature}, blocking=True,
    )


async def test_applied_command_gives_no_warning(
    hass: HomeAssistant, mock_get_info, info_frame, caplog
):
    entry, ids, _ = await _setup(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info)
    with caplog.at_level(logging.WARNING), patch(WRITE, side_effect=stove.write):
        await _set_temperature(hass, ids["climate"], 19.0)
        await hass.async_block_till_done()
    assert (42, 38) in stove.sent
    assert WARNING not in caplog.text


@pytest.mark.parametrize(
    ("service", "data", "param"),
    [
        ("set_temperature", {"temperature": 19.0}, 42),
        ("set_preset_mode", {"preset_mode": "comfort"}, 41),
        ("set_hvac_mode", {"hvac_mode": "off"}, 34),
    ],
)
async def test_command_without_effect_is_reported(
    hass: HomeAssistant, mock_get_info, info_frame, caplog, service, data, param
):
    entry, ids, _ = await _setup(hass, mock_get_info, info_frame)
    logbook = _logbook(hass)
    stove = FakeStove(info_frame, mock_get_info, eco=True, ignores={param})
    await entry.runtime_data.async_refresh()
    with caplog.at_level(logging.WARNING), patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "climate", service, {"entity_id": ids["climate"], **data}, blocking=True,
        )
        await hass.async_block_till_done()
    assert any(p == param for p, _ in stove.sent)
    assert WARNING in caplog.text
    assert any(WARNING in m for m in logbook)


async def test_ignition_without_effect_is_reported(
    hass: HomeAssistant, mock_get_info, info_frame, caplog
):
    entry, ids, _ = await _setup(hass, mock_get_info, info_frame, code=0)
    entry.runtime_data.last_shutdown = None
    stove = FakeStove(info_frame, mock_get_info, code=0, ignores={34})
    with caplog.at_level(logging.WARNING), patch(WRITE, side_effect=stove.write):
        await hass.services.async_call(
            "climate", "set_hvac_mode",
            {"entity_id": ids["climate"], "hvac_mode": "off"}, blocking=True,
        )
        await hass.services.async_call(
            "climate", "set_hvac_mode",
            {"entity_id": ids["climate"], "hvac_mode": "heat"}, blocking=True,
        )
        await hass.async_block_till_done()
    assert (34, 1) in stove.sent
    assert WARNING in caplog.text
