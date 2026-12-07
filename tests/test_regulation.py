"""Tests de la boucle de correction de consigne (module pur)."""

from __future__ import annotations

import pytest

from custom_components.mcz_maestro_gen1.regulation import (
    eco_stove_setpoint,
    next_offset,
    stove_setpoint,
    zone_demand,
    zone_mean,
)


@pytest.mark.parametrize(
    ("offset", "target", "zone", "expected"),
    [
        (0.0, 20.0, 19.0, 0.5),  # trop froid : +0,5
        (0.0, 20.0, 21.0, -0.5),  # trop chaud : -0,5
        (1.0, 20.0, 19.8, 1.0),  # dans la zone morte : inchangé
        (1.0, 20.0, 20.25, 1.0),
        (2.0, 20.0, 15.0, 2.0),  # borne haute de la correction
        (-2.0, 20.0, 25.0, -2.0),  # borne basse
        (2.0, 24.5, 18.0, 1.5),  # anti-emballement : 24,5 + 1,5 = 26 max
        (0.0, 24.0, 20.0, 0.5),
        (2.0, 24.0, 20.0, 2.0),  # 24 + 2 = 26 : on n'accumule plus
    ],
)
def test_next_offset(offset, target, zone, expected):
    assert next_offset(offset, target, zone) == expected


@pytest.mark.parametrize(
    ("target", "offset", "expected"),
    [
        (20.0, 0.0, 20.0),
        (20.0, 1.5, 21.5),
        (20.0, -5.0, 16.0),  # borne basse du poêle
        (25.0, 3.0, 26.0),  # borne haute du poêle
        (20.2, 0.0, 20.0),  # arrondi au demi-degré
    ],
)
def test_stove_setpoint(target, offset, expected):
    assert stove_setpoint(target, offset) == expected


@pytest.mark.parametrize(
    ("previous", "target", "zone", "expected"),
    [
        (False, 21.0, 20.0, True),  # consigne − 1 °C : chauffe
        (False, 21.0, 19.2, True),
        (True, 21.0, 21.0, False),  # consigne atteinte : arrêt
        (True, 21.0, 22.5, False),
        (True, 21.0, 20.5, True),  # entre les deux : décision gardée
        (False, 21.0, 20.5, False),
        (False, 21.0, 20.01, False),
    ],
)
def test_zone_demand(previous, target, zone, expected):
    assert zone_demand(previous, target, zone) is expected


@pytest.mark.parametrize(
    ("demand", "target", "probe", "expected"),
    [
        (True, 21.0, 20.0, 23.0),  # consigne + 2
        (True, 21.0, 22.0, 23.5),  # sonde + 1,5 si plus haut
        (True, 21.0, 22.2, 24.0),  # au demi-degré supérieur
        (True, 25.0, 20.0, 26.0),  # au plus 26 °C
        (False, 21.0, 20.0, 16.0),  # arrêt : 16 °C
        (False, 17.0, 15.0, 16.0),
    ],
)
def test_eco_stove_setpoint(demand, target, probe, expected):
    assert eco_stove_setpoint(demand, target, probe) == expected


def test_zone_mean():
    assert zone_mean([22.99, 21.32]) == 22.16
    assert zone_mean([]) is None
