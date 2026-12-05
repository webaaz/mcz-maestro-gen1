"""Alarmes du poêle : libellé, cause probable, action conseillée.

Codes d'état 50 à 69 de la trame d'info (table communautaire Chibald/
maestrogateway, libellés MCZ). Les causes et actions sont des indications
générales issues des notices MCZ : en cas de doute, la notice du poêle et
le technicien font foi.

Acquittement à distance (commande « Reset_Alarm ») : seulement pour les
alarmes sans enjeu de sécurité (A01, A02), et jamais automatiquement. Il
remet le poêle à l'arrêt ; le rallumage reste une action volontaire.

Module pur, sans dépendance Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

ALARM_MIN_CODE: Final = 50


@dataclass(frozen=True, slots=True)
class AlarmInfo:
    code: str  # « A01 »…
    label: str
    cause: str
    action: str
    remote_reset: bool = False  # acquittement à distance autorisé
    pellets: bool = False  # signe probable d'un réservoir vide


_CHECK_BRAZIER = "vider et nettoyer le brasero avant de rallumer"

ALARMS: Final[dict[int, AlarmInfo]] = {
    50: AlarmInfo(
        "A01",
        "Échec d'allumage",
        "Réservoir de granulés vide, brasero encrassé ou mal en place, bougie d'allumage.",
        f"Remettre des granulés, {_CHECK_BRAZIER}, puis acquitter l'alarme.",
        remote_reset=True,
        pellets=True,
    ),
    51: AlarmInfo(
        "A02",
        "Pas de flamme",
        "Le feu s'est éteint en chauffe : le plus souvent, plus de granulés dans le réservoir.",
        f"Remettre des granulés, {_CHECK_BRAZIER}, puis acquitter l'alarme.",
        remote_reset=True,
        pellets=True,
    ),
    52: AlarmInfo(
        "A03",
        "Surchauffe du réservoir",
        "Température excessive du réservoir (sécurité thermique).",
        "Ne pas rallumer : laisser refroidir, vérifier la ventilation, appeler le technicien si ça revient.",
    ),
    53: AlarmInfo(
        "A04",
        "Fumées trop chaudes",
        "Température des fumées trop élevée (encrassement, puissance trop forte, mauvais granulés).",
        "Laisser refroidir, faire nettoyer le poêle et le conduit, vérifier les granulés.",
    ),
    54: AlarmInfo(
        "A05",
        "Conduit obstrué / vent",
        "Pressostat : conduit de fumées bouché ou vent violent qui refoule.",
        "Vérifier et faire ramoner le conduit ; sécurité : ne pas acquitter à distance.",
    ),
    55: AlarmInfo(
        "A06",
        "Tirage insuffisant",
        "Débit d'air insuffisant (porte, joint, conduit ou entrée d'air encrassés).",
        "Vérifier la fermeture de la porte, nettoyer le brasero et le conduit.",
    ),
    56: AlarmInfo(
        "A09",
        "Sonde de fumées",
        "Sonde de température des fumées en panne ou débranchée.",
        "Appeler le technicien.",
    ),
    57: AlarmInfo(
        "A11",
        "Motoréducteur",
        "Défaut du moteur de la vis d'alimentation.",
        "Appeler le technicien.",
    ),
    58: AlarmInfo(
        "A13",
        "Température de la carte",
        "Carte électronique trop chaude.",
        "Laisser refroidir, vérifier la ventilation autour du poêle ; technicien si ça revient.",
    ),
    59: AlarmInfo(
        "A14",
        "Défaut Active",
        "Défaut du capteur de débit d'air (système Active).",
        "Appeler le technicien.",
    ),
    60: AlarmInfo(
        "A18",
        "Température de l'eau",
        "Surchauffe de l'eau (modèles hydro).",
        "Appeler le technicien.",
    ),
    61: AlarmInfo(
        "A19",
        "Sonde d'eau",
        "Sonde d'eau en panne (modèles hydro).",
        "Appeler le technicien.",
    ),
    62: AlarmInfo(
        "A20",
        "Sonde auxiliaire",
        "Sonde auxiliaire en panne.",
        "Appeler le technicien.",
    ),
    63: AlarmInfo(
        "A21",
        "Pressostat",
        "Défaut du pressostat (dépression dans le foyer).",
        "Vérifier le conduit ; sécurité : appeler le technicien.",
    ),
    64: AlarmInfo(
        "A22",
        "Sonde d'ambiance",
        "Sonde de température ambiante du poêle en panne.",
        "Appeler le technicien.",
    ),
    65: AlarmInfo(
        "A23",
        "Fermeture du brasero",
        "Brasero mal fermé ou mal positionné.",
        "Remettre le brasero en place ; technicien si ça revient.",
    ),
    66: AlarmInfo(
        "A12",
        "Commande du motoréducteur",
        "Défaut de la commande du moteur de la vis.",
        "Appeler le technicien.",
    ),
    67: AlarmInfo(
        "A17",
        "Vis sans fin bloquée",
        "Vis d'alimentation bloquée (granulé coincé, corps étranger, sciure).",
        "Vider le réservoir, débloquer la vis ; technicien si nécessaire.",
    ),
    69: AlarmInfo(
        "—",
        "Attente des alarmes de sécurité",
        "Le poêle attend la fin d'une sécurité avant de continuer.",
        "Attendre ; si ça dure, regarder l'écran du poêle.",
    ),
}


def is_alarm(state_code: int) -> bool:
    return state_code >= ALARM_MIN_CODE


def alarm_info(state_code: int) -> AlarmInfo | None:
    """Alarme correspondant à l'état ; code inconnu → fiche « à identifier »."""
    if not is_alarm(state_code):
        return None
    if (info := ALARMS.get(state_code)) is not None:
        return info
    return AlarmInfo(
        f"état {state_code}",
        f"Alarme inconnue (état {state_code})",
        "Code absent de la table : à identifier.",
        "Regarder le code affiché sur l'écran du poêle et le noter.",
    )
