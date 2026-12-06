"""Tests de la boucle de correction de consigne (module pur)."""

from __future__ import annotations

import pytest

from custom_components.mcz_maestro_gen1.regulation import (
    next_offset,
    stove_setpoint,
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


def test_zone_mean():
    assert zone_mean([22.99, 21.32]) == 22.16
    assert zone_mean([]) is None
