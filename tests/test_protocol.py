"""Tests du protocole sur une trame réelle enregistrée le 2026-12-05."""

from __future__ import annotations

import json

import pytest

from custom_components.mcz_maestro_gen1.protocol import (
    STATE_KEYS,
    MaestroProtocolError,
    build_event,
    decode_info,
    normalize_mac,
    normalize_serial,
    parse_event,
    request_payload,
    setpoint_value,
    write_request,
)

from .conftest import FAKE_MAC, FAKE_SERIAL, load_frame


def test_decode_real_info_frame():
    info = decode_info(load_frame("frame_info_power5.txt"))
    assert info.state_code == 15
    assert info.state == "power_5"
    assert info.is_heating and not info.has_alarm
    assert info.ambient_temperature == 20.0
    assert info.target_temperature == 21.0
    assert info.fume_temperature == 214
    assert info.board_temperature == 28.5
    assert info.power_level == 5
    assert info.fan == 6
    assert info.fume_fan_rpm == 1499
    assert (info.auger_rpm_set, info.auger_rpm_live) == (474, 469)
    assert not any((info.eco_mode, info.silent_mode, info.chrono, info.dynamic_mode))
    assert not info.summer_mode
    assert info.firmware == 68353
    assert info.stove_clock == "2026-12-05 10:11"
    assert info.operating_hours == 376.4
    assert info.hours_to_service == 1623
    assert info.ignitions == 158
    assert info.remote_probe_temperature == 20.5  # sonde sans fil n°1


def test_decode_rejects_parameters_frame():
    with pytest.raises(MaestroProtocolError):
        decode_info(load_frame("frame_parameters.txt"))


def test_decode_rejects_short_or_garbage():
    with pytest.raises(MaestroProtocolError):
        decode_info("01|0f|06")
    with pytest.raises(MaestroProtocolError):
        decode_info("01|" + "|".join(["zz"] * 60))


@pytest.mark.parametrize(("code", "key"), [(0, "off"), (31, "on"), (50, "alarm_a01"), (99, "unknown")])
def test_state_keys(info_frame, code, key):
    parts = info_frame.split("|")
    parts[1] = f"{code:02x}"
    info = decode_info("|".join(parts))
    assert info.state == key
    assert info.has_alarm == (code >= 50)  # code inconnu ≥ 50 : alarme aussi


def test_normalize_identifiers():
    assert normalize_mac("aa:bb:cc:dd:ee:ff") == FAKE_MAC
    assert normalize_serial(" 1234567890123 ") == FAKE_SERIAL
    with pytest.raises(MaestroProtocolError):
        normalize_mac("AABBCC")
    with pytest.raises(MaestroProtocolError):
        normalize_serial("12")


def test_events_roundtrip():
    packet = build_event("chiedo", request_payload(FAKE_SERIAL, FAKE_MAC, "C|RecuperoInfo"))
    event, data = parse_event(packet)
    assert event == "chiedo"
    assert data["tipoChiamata"] == 1
    assert parse_event("40") is None


@pytest.mark.parametrize(
    "request_str",
    [
        "C|WriteParametri|34|5",  # marche/arrêt : seulement 1 ou 40
        "C|WriteParametri|42|200",  # consigne 100 °C
        "C|WriteParametri|42|10",  # consigne 5 °C
        "C|WriteParametri|36|3",  # puissance : jamais écrite (mode dynamique)
        "C|WriteParametri|36|1",
        "C|WriteParametri|1|0",  # reset alarme : seule la valeur 255 est permise
        "C|WriteParametri|41|2",  # Eco : 0 ou 1
        "C|WriteParametri|149|0",  # profil : seul le passage en dynamique (1)
        "C|WriteParametri|149|2",
        "C|WriteParametri|34|01",  # forme non canonique
        "C|SalvaDataOra|051220261000",
        "anything",
    ],
)
def test_unlisted_requests_are_refused(request_str):
    with pytest.raises(MaestroProtocolError):
        request_payload(FAKE_SERIAL, FAKE_MAC, request_str)


def test_parse_event_rejects_garbage():
    with pytest.raises(MaestroProtocolError):
        parse_event("42{not json")
    with pytest.raises(MaestroProtocolError):
        parse_event("42" + json.dumps({"a": 1}))


@pytest.mark.parametrize(
    ("param", "value", "expected"),
    [
        (34, 1, "C|WriteParametri|34|1"),
        (34, 40, "C|WriteParametri|34|40"),
        (42, 20, "C|WriteParametri|42|20"),
        (42, 60, "C|WriteParametri|42|60"),
        (42, 41, "C|WriteParametri|42|41"),
        (41, 1, "C|WriteParametri|41|1"),
        (41, 0, "C|WriteParametri|41|0"),
        (149, 1, "C|WriteParametri|149|1"),
    ],
)
def test_whitelisted_writes(param, value, expected):
    assert write_request(param, value) == expected
    assert request_payload(FAKE_SERIAL, FAKE_MAC, expected)["tipoChiamata"] == 1


def test_setpoint_value():
    assert setpoint_value(21) == 42
    assert setpoint_value(20.5) == 41
    assert setpoint_value(19.74) == 39
    with pytest.raises(MaestroProtocolError):
        setpoint_value(31)
    with pytest.raises(MaestroProtocolError):
        setpoint_value(9.5)
