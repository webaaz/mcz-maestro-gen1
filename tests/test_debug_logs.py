"""Journalisation de débogage (alpha).

Activée depuis HA (« Activer la journalisation de débogage » sur
l'intégration), elle doit permettre de comprendre chaque décision sans
jamais exposer le numéro de série ni la MAC.
"""

from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.mcz_maestro_gen1.transport import CloudTransport

from .conftest import FAKE_MAC, FAKE_SERIAL
from .test_boost import FakeStove
from .test_climate_zone import WRITE, ZONE, _entity, _info
from .test_climate_zone import _setup as _setup_zone
from .test_master_switch import _observe, _schedule_slot
from .test_master_switch import _setup as _setup_master
from .test_transport import OPEN, FakeSession, FakeWS, _text

LOGGER = "custom_components.mcz_maestro_gen1"


@pytest.fixture
def debug(caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    return caplog


def _ours(caplog) -> str:
    return "\n".join(r.getMessage() for r in caplog.records if r.name.startswith(LOGGER))


def _no_identifiers(caplog) -> None:
    text = _ours(caplog)
    assert FAKE_SERIAL not in text
    assert FAKE_MAC not in text
    assert FAKE_MAC.lower() not in text


def _real_reply(frame: str):
    """Réponse comme le vrai poêle : avec numéro de série et MAC."""
    return _text("42" + json.dumps(["rispondo", {
        "serialNumber": FAKE_SERIAL, "macAddress": FAKE_MAC, "stringaRicevuta": frame,
    }]))


async def test_transport_traces_a_read_without_identifiers(debug, info_frame):
    ws = FakeWS([OPEN, _text("40")], [_real_reply(info_frame)])
    await CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC).async_get_info()
    text = _ours(debug)
    assert "Connexion au cloud MCZ" in text
    assert "Requête envoyée : C|RecuperoInfo" in text
    assert "Trame reçue : 01|" in text
    _no_identifiers(debug)


async def test_transport_traces_a_write_and_its_ack(debug, monkeypatch):
    ws = FakeWS([OPEN, _text("40")], [_real_reply("01|0f")])
    await CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC).async_write(42, 41)
    assert "Commande envoyée au poêle : C|WriteParametri|42|41" in _ours(debug)
    assert "Accusé de réception" in _ours(debug)

    monkeypatch.setattr("custom_components.mcz_maestro_gen1.transport.WRITE_ACK_WAIT", 0.05)
    ws = FakeWS([OPEN, _text("40")], hang=True)
    await CloudTransport(FakeSession(ws), FAKE_SERIAL, FAKE_MAC).async_write(34, 40)
    assert "sans accusé" in _ours(debug)
    _no_identifiers(debug)


async def test_each_read_is_summarised(hass: HomeAssistant, debug, mock_get_info):
    await _setup_zone(hass)
    text = _ours(debug)
    for word in (
        "Lecture :", "état 15", "consigne 21", "éco non", "dynamique oui",
        "puissance 5", "sonde", "prochaine lecture dans 300 s",
    ):
        assert word in text, word
    _no_identifiers(debug)


async def test_regulation_step_is_explained(hass: HomeAssistant, debug, mock_get_info, info_frame):
    _, entity_id = await _setup_zone(hass)
    hass.states.async_set(ZONE[0], "19.0")
    hass.states.async_set(ZONE[1], "19.0")
    mock_get_info.return_value = _info(info_frame, setpoint2=43)
    with patch(WRITE, new_callable=AsyncMock):
        await _entity(hass, entity_id)._async_regulate()
    text = _ours(debug)
    assert "Régulation : zone 19" in text
    assert "voulu 21" in text
    assert "correction 0.0 → 0.5" in text


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("off", "poêle pas en chauffe"),
        ("eco", "mode éco"),
        ("no_sensor", "aucun thermomètre"),
        ("control_off", "pilotage coupé"),
    ],
)
async def test_skipped_regulation_says_why(
    hass: HomeAssistant, debug, mock_get_info, info_frame, case, reason
):
    entry, entity_id = await _setup_zone(hass)
    if case == "off":
        mock_get_info.return_value = _info(info_frame, code=0)
    elif case == "eco":
        parts = info_frame.split("|")
        parts[23] = "01"
        from custom_components.mcz_maestro_gen1.protocol import decode_info

        mock_get_info.return_value = decode_info("|".join(parts))
    elif case == "no_sensor":
        hass.states.async_set(ZONE[0], "unavailable")
        hass.states.async_set(ZONE[1], "unknown")
    else:
        entry.runtime_data.control_enabled = False
    await entry.runtime_data.async_refresh()
    with patch(WRITE, new_callable=AsyncMock):
        await _entity(hass, entity_id)._async_regulate()
    assert f"Régulation ignorée : {reason}" in _ours(debug)


async def test_relight_decision_is_explained(
    hass: HomeAssistant, debug, mock_get_info, info_frame
):
    entry, cid = await _setup_master(hass, mock_get_info, info_frame)
    stove = FakeStove(info_frame, mock_get_info, code=11, eco=False)
    await _observe(entry, stove, 40)
    await _observe(entry, stove, 0)
    with patch(WRITE, side_effect=stove.write):
        await _schedule_slot(hass, cid, 21)
    text = _ours(debug)
    assert "Rallumage différé" in text
    assert "dernière extinction" in text
    assert "délai minimal 60 min" in text
    _no_identifiers(debug)
