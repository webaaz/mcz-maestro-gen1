"""Régulation sur la température de la zone (thermomètres des pièces).

Le poêle régule sur une sonde qu'on ne maîtrise pas (sur le poêle ou sur la
télécommande). Plutôt que de le piloter en tout-ou-rien, on corrige
lentement la consigne qu'on lui envoie :

    consigne poêle = consigne voulue dans la zone + correction

La correction est une action intégrale lente : à chaque pas de régulation
(au plus une écriture toutes les 15 min), elle monte de 0,5 °C si la zone
est trop froide, baisse de 0,5 °C si elle est trop chaude, et ne bouge pas
dans la zone morte. Elle est bornée à ±2 °C (anti-emballement) et la consigne
envoyée reste dans [16 ; 26] °C. Aucun allumage/extinction automatique.

En mode éco (0.3.0), pas de correction : la zone décide de chauffer ou
d'arrêter, avec une hystérésis de 1 °C (zone_demand), et la consigne envoyée
place simplement la sonde du poêle sous la consigne (chauffe) ou au-dessus
(arrêt, Eco stop) : eco_stove_setpoint.

La puissance n'est pas pilotée : le poêle est en mode dynamique et la
choisit lui-même selon l'écart entre sa sonde et la consigne envoyée.

Module pur, sans dépendance Home Assistant.
"""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Final

REGULATION_INTERVAL: Final = timedelta(minutes=15)
DEADBAND: Final = 0.3  # °C
STEP: Final = 0.5  # °C, pas de consigne du poêle
OFFSET_MIN: Final = -2.0
OFFSET_MAX: Final = 2.0  # +3,5 °C le 06/12 : trop, plafonné
STOVE_SETPOINT_MIN: Final = 16.0
STOVE_SETPOINT_MAX: Final = 26.0

# Mode éco piloté par la zone.
HYSTERESIS: Final = 1.0  # °C : arrêt à la consigne, chauffe à consigne − 1
ECO_HEAT_ABOVE_TARGET: Final = 2.0  # consigne haute ≥ consigne + 2
ECO_HEAT_ABOVE_PROBE: Final = 1.5  # … et ≥ sonde du poêle + 1,5
ECO_STOP_TIMEOUT: Final = timedelta(minutes=45)  # Eco stop observé ~25 min


def _round_half(value: float) -> float:
    return round(value * 2) / 2


def stove_setpoint(target: float, offset: float) -> float:
    """Consigne à envoyer au poêle, au demi-degré, bornée."""
    return min(STOVE_SETPOINT_MAX, max(STOVE_SETPOINT_MIN, _round_half(target + offset)))


def next_offset(offset: float, target: float, zone_temperature: float) -> float:
    """Nouvelle correction après un pas de régulation."""
    error = target - zone_temperature
    if error > DEADBAND:
        offset += STEP
    elif error < -DEADBAND:
        offset -= STEP
    offset = min(OFFSET_MAX, max(OFFSET_MIN, offset))
    # Anti-emballement : inutile d'accumuler au-delà de ce que les bornes de
    # la consigne du poêle permettent d'appliquer.
    offset = min(offset, STOVE_SETPOINT_MAX - target)
    offset = max(offset, STOVE_SETPOINT_MIN - target)
    return _round_half(offset)


def zone_demand(previous: bool, target: float, zone_temperature: float) -> bool:
    """Mode éco : faut-il chauffer ? Arrêt dès que la zone atteint la
    consigne, chauffe quand elle est descendue de HYSTERESIS en dessous,
    décision précédente gardée entre les deux."""
    if zone_temperature >= target:
        return False
    if zone_temperature <= target - HYSTERESIS:
        return True
    return previous


def eco_stove_setpoint(demand: bool, target: float, probe_temperature: float) -> float:
    """Consigne envoyée au poêle en mode éco.

    Chauffe : nettement au-dessus de sa sonde (le mode dynamique chauffe à
    fond), au demi-degré supérieur, au plus 26 °C. Arrêt : 16 °C, sous sa
    sonde (puissance 1 puis Eco stop).
    """
    if not demand:
        return STOVE_SETPOINT_MIN
    wanted = max(target + ECO_HEAT_ABOVE_TARGET, probe_temperature + ECO_HEAT_ABOVE_PROBE)
    return min(STOVE_SETPOINT_MAX, math.ceil(wanted * 2) / 2)


def zone_mean(values: list[float]) -> float | None:
    """Moyenne des thermomètres disponibles (None s'il n'y en a aucun)."""
    return round(sum(values) / len(values), 2) if values else None
