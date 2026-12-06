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


# --- Puissance (poêle en mode manuel) ----------------------------------------
from custom_components.mcz_maestro_gen1.regulation import next_power, wanted_power  # noqa: E402


@pytest.mark.parametrize(
    ("zone", "wanted"),
    [(18.0, 4), (19.4, 4), (19.6, 3), (20.1, 3), (20.5, 2), (20.8, 1), (21.0, 1), (23.0, 1)],
)
def test_wanted_power(zone, wanted):
    assert wanted_power(21.0, zone) == wanted


@pytest.mark.parametrize(
    ("current", "zone", "expected"),
    [
        (1, 18.0, 2),  # un cran à la fois, même s'il manque beaucoup
        (3, 18.0, 4),
        (4, 18.0, 4),  # plafond 4
        (5, 18.0, 4),  # 5 (réglé à la main) ramené à 4
        (4, 21.0, 3),  # zone atteinte : on redescend doucement
        (1, 22.0, 1),  # plancher 1
        (2, 20.5, 2),  # stable
    ],
)
def test_next_power(current, zone, expected):
    assert next_power(current, 21.0, zone) == expected
