"""Protocole MCZ Maestro (1re génération) : trames, paquets socket.io, décodage.

Module pur (aucune dépendance Home Assistant) pour pouvoir être testé seul
et réutilisé plus tard par un transport websocket local (192.168.120.1:81),
qui parle exactement les mêmes trames.

Sources : Chibald/maestrogateway (table des index), Alardware/mcz-maestro
(enveloppe socket.io cloud).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# --- Requêtes autorisées --------------------------------------------------
# Lectures, plus une liste blanche de commandes aux valeurs bornées
# (voir WRITE_RULES). Toute autre requête est refusée avant connexion.
REQUEST_INFO = "C|RecuperoInfo"
REQUEST_PARAMETERS = "RecuperoParametri"
READ_ONLY_REQUESTS = frozenset({REQUEST_INFO, REQUEST_PARAMETERS})

FRAME_PARAMETERS = "00"
FRAME_INFO = "01"


class MaestroProtocolError(ValueError):
    """Trame, paquet ou commande invalide."""


# --- Commandes (liste blanche) ---------------------------------------------
PARAM_POWER = 34
POWER_ON = 1
POWER_OFF = 40
PARAM_SETPOINT = 42  # valeur = consigne °C × 2 (pas de 0,5 °C)
PARAM_ECO = 41  # « Eco stop » : le poêle s'arrête/rallume seul autour de la consigne
# Puissance de chauffe (mode manuel) : 1 à 5. Validée en réel le 05/12/2026,
# mais retirée de la liste blanche en 0.2.1 : la puissance est laissée au
# mode dynamique du poêle, l'intégration ne l'écrit jamais.
PARAM_POWER_LEVEL = 36
# Profil du poêle : 1 = mode dynamique (le poêle choisit sa puissance).
# Écrit par l'appli MCZ pour repasser en dynamique ; validé en réel le
# 06/12/2026 (trame suivante : profil et mode dynamique à 1). Seul le
# passage en dynamique est autorisé.
PARAM_PROFILE = 149
PROFILE_DYNAMIC = 1
# Acquittement d'alarme (« Reset_Alarm », valeur 255 d'après maestrogateway).
# Pas encore validé en réel : bouton désactivé par défaut.
PARAM_RESET_ALARM = 1
RESET_ALARM_VALUE = 255
POWER_LEVEL_MIN = 1
POWER_LEVEL_MAX = 5
SETPOINT_MIN = 10.0
SETPOINT_MAX = 30.0

WRITE_RULES: dict[int, frozenset[int]] = {
    PARAM_POWER: frozenset({POWER_ON, POWER_OFF}),
    PARAM_SETPOINT: frozenset(range(int(SETPOINT_MIN * 2), int(SETPOINT_MAX * 2) + 1)),
    PARAM_ECO: frozenset({0, 1}),
    PARAM_RESET_ALARM: frozenset({RESET_ALARM_VALUE}),
    PARAM_PROFILE: frozenset({PROFILE_DYNAMIC}),
}


def write_request(param: int, value: int) -> str:
    """Construit « C|WriteParametri|param|valeur » si autorisé, sinon lève."""
    allowed = WRITE_RULES.get(param)
    if allowed is None or value not in allowed:
        raise MaestroProtocolError(f"commande non autorisée : {param}={value}")
    return f"C|WriteParametri|{param}|{value}"


def setpoint_value(temperature: float) -> int:
    """°C → valeur du paramètre 42, arrondie au demi-degré."""
    value = round(temperature * 2)
    write_request(PARAM_SETPOINT, value)  # valide la plage
    return value


def _is_allowed_write(request: str) -> bool:
    parts = request.split("|")
    if len(parts) != 4 or parts[:2] != ["C", "WriteParametri"]:
        return False
    try:
        return write_request(int(parts[2]), int(parts[3])) == request
    except (ValueError, MaestroProtocolError):
        return False


# --- Identifiants -----------------------------------------------------------

def normalize_serial(serial: str) -> str:
    """Numéro de série : sans espaces, en majuscules, 6 à 20 caractères."""
    value = re.sub(r"\s", "", serial).upper()
    if not re.fullmatch(r"[0-9A-Z]{6,20}", value):
        raise MaestroProtocolError("numéro de série invalide")
    return value


def normalize_mac(mac: str) -> str:
    """MAC de l'étiquette « REMOTE » : 12 hexadécimaux majuscules sans séparateur."""
    value = re.sub(r"[\s:.\-]", "", mac).upper()
    if not re.fullmatch(r"[0-9A-F]{12}", value):
        raise MaestroProtocolError("adresse MAC invalide")
    return value


# --- Paquets socket.io (Engine.IO v3) --------------------------------------

def build_event(event: str, data: dict[str, Any]) -> str:
    """Construit un paquet « 42[event, data] »."""
    return "42" + json.dumps([event, data], separators=(",", ":"))


def parse_event(packet: str) -> tuple[str, Any] | None:
    """Décode un paquet « 42[...] » ; None pour les autres paquets."""
    if not packet.startswith("42"):
        return None
    try:
        payload = json.loads(packet[2:])
    except json.JSONDecodeError as err:
        raise MaestroProtocolError("paquet socket.io illisible") from err
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], str):
        raise MaestroProtocolError("paquet socket.io inattendu")
    return payload[0], payload[1] if len(payload) > 1 else None


def join_payload(serial: str, mac: str) -> dict[str, Any]:
    return {"serialNumber": serial, "macAddress": mac, "type": "Android-App"}


def request_payload(serial: str, mac: str, request: str) -> dict[str, Any]:
    if request not in READ_ONLY_REQUESTS and not _is_allowed_write(request):
        raise MaestroProtocolError(f"requête non autorisée : {request!r}")
    return {
        "serialNumber": serial,
        "macAddress": mac,
        "tipoChiamata": 0 if request == REQUEST_PARAMETERS else 1,
        "richiesta": request,
    }


# --- Décodage de la trame d'info (type 01) ----------------------------------

STATE_KEYS: dict[int, str] = {
    0: "off",
    1: "checking",
    2: "cleaning_cold",
    3: "loading_pellets_cold",
    4: "ignition_1_cold",
    5: "ignition_2_cold",
    6: "cleaning_hot",
    7: "loading_pellets_hot",
    8: "ignition_1_hot",
    9: "ignition_2_hot",
    10: "stabilising",
    11: "power_1",
    12: "power_2",
    13: "power_3",
    14: "power_4",
    15: "power_5",
    30: "diagnostics",
    31: "on",
    40: "extinguishing",
    41: "cooling",
    42: "cleaning_low",
    43: "cleaning_high",
    44: "unlocking_screw",
    45: "auto_eco",
    46: "standby",
    48: "diagnostics",
    49: "loading_auger",
    50: "alarm_a01",
    51: "alarm_a02",
    52: "alarm_a03",
    53: "alarm_a04",
    54: "alarm_a05",
    55: "alarm_a06",
    56: "alarm_a09",
    57: "alarm_a11",
    58: "alarm_a13",
    59: "alarm_a14",
    60: "alarm_a18",
    61: "alarm_a19",
    62: "alarm_a20",
    63: "alarm_a21",
    64: "alarm_a22",
    65: "alarm_a23",
    66: "alarm_a12",
    67: "alarm_a17",
    69: "waiting_safety_alarms",
}
STATE_UNKNOWN = "unknown"
STATE_OPTIONS: list[str] = sorted(set(STATE_KEYS.values()) | {STATE_UNKNOWN})

HEATING_CODES = frozenset({*range(1, 16), 31})
ALARM_CODES = frozenset({*range(50, 68), 69})
# Combustion établie (puissance 1 à 5 ou « allumé ») : hors allumage/extinction.
BURNING_CODES = frozenset({*range(11, 16), 31})
# Extinction en cours ou éteint.
SHUTDOWN_CODES = frozenset({0, 40, 41})

FAN_AUTO = 6


@dataclass(frozen=True, slots=True)
class MaestroInfo:
    """État du poêle décodé d'une trame « 01|… »."""

    raw: str
    state_code: int
    fan: int
    fume_temperature: int
    ambient_temperature: float
    igniter_on: bool
    fume_fan_rpm: int
    auger_rpm_set: int
    auger_rpm_live: int
    profile: int
    dynamic_mode: bool
    eco_mode: bool
    silent_mode: bool
    chrono: bool
    target_temperature: float
    board_temperature: float
    power_level: int
    firmware: int
    stove_clock: str
    operating_hours: float
    hours_to_service: int
    ignitions: int
    pellet_sensor: int
    summer_mode: bool
    remote_probe_temperature: float | None
    extra: dict[str, int] = field(default_factory=dict)

    @property
    def state(self) -> str:
        return STATE_KEYS.get(self.state_code, STATE_UNKNOWN)

    @property
    def is_off(self) -> bool:
        """Éteint et stable (code 0). Les transitions et alarmes ne comptent pas."""
        return self.state_code == 0

    @property
    def is_burning(self) -> bool:
        return self.state_code in BURNING_CODES

    @property
    def is_shutting_down_or_off(self) -> bool:
        return self.state_code in SHUTDOWN_CODES

    @property
    def is_heating(self) -> bool:
        return self.state_code in HEATING_CODES

    @property
    def has_alarm(self) -> bool:
        # Tout état ≥ 50 est une alarme, y compris un code absent de la table.
        return self.state_code >= 50


def _fields(frame: str, expected_type: str, minimum: int) -> list[str]:
    parts = frame.strip().split("|")
    if parts[0] != expected_type:
        raise MaestroProtocolError(f"trame de type {parts[0]!r}, attendu {expected_type!r}")
    if len(parts) <= minimum:
        raise MaestroProtocolError("trame trop courte")
    return parts


def decode_info(frame: str) -> MaestroInfo:
    """Décode une trame d'info. Index 1-based après le type (table Chibald)."""
    f = _fields(frame, FRAME_INFO, 52)
    try:
        h = [0] + [int(x, 16) for x in f[1:]]
    except ValueError as err:
        raise MaestroProtocolError("valeur non hexadécimale dans la trame") from err

    power = h[29] - 10 if 11 <= h[29] <= 15 else h[29]
    year = h[36] + 2000 if h[36] < 100 else h[36]
    return MaestroInfo(
        raw=frame.strip(),
        state_code=h[1],
        fan=h[2],
        fume_temperature=h[5],
        ambient_temperature=h[6] / 2,
        igniter_on=h[10] != 0,
        fume_fan_rpm=h[12],
        auger_rpm_set=h[13],
        auger_rpm_live=h[14],
        profile=h[18],
        dynamic_mode=h[22] != 0,
        eco_mode=h[23] != 0,
        silent_mode=h[24] != 0,
        chrono=h[25] != 0,
        target_temperature=h[26] / 2,
        board_temperature=h[28] / 2,
        power_level=power,
        firmware=h[30],
        stove_clock=f"{year:04d}-{h[35]:02d}-{h[34]:02d} {h[32]:02d}:{h[33]:02d}",
        operating_hours=round(h[37] / 3600, 1),
        hours_to_service=h[43],
        ignitions=h[45],
        pellet_sensor=h[47],
        summer_mode=h[51] != 0,
        # Sonde sans fil n°1 (vraisemblablement la télécommande) ; 255 = absente.
        remote_probe_temperature=None if h[52] == 255 else h[52] / 2,
        extra={"brazier": h[17], "active_set": h[11]},
    )
