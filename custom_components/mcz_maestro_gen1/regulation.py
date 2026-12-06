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

La puissance n'est pas pilotée : le poêle est en mode dynamique et la
choisit lui-même selon l'écart entre sa sonde et la consigne corrigée.

Module pur, sans dépendance Home Assistant.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Final

REGULATION_INTERVAL: Final = timedelta(minutes=15)
DEADBAND: Final = 0.3  # °C
STEP: Final = 0.5  # °C, pas de consigne du poêle
OFFSET_MIN: Final = -2.0
OFFSET_MAX: Final = 2.0  # +3,5 °C le 06/12 : trop, plafonné
STOVE_SETPOINT_MIN: Final = 16.0
STOVE_SETPOINT_MAX: Final = 26.0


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


def zone_mean(values: list[float]) -> float | None:
    """Moyenne des thermomètres disponibles (None s'il n'y en a aucun)."""
    return round(sum(values) / len(values), 2) if values else None
