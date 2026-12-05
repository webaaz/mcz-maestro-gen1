"""Constantes de l'intégration MCZ Maestro (1re génération)."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "mcz_maestro_gen1"
MANUFACTURER: Final = "MCZ"

CONF_SERIAL: Final = "serial"
CONF_MAC: Final = "mac"

DEFAULT_CLOUD_URL: Final = "ws://app.mcz.it:9000"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_SCAN_INTERVAL_OFF: Final = "scan_interval_off"
# Intervalles en secondes : 5 min quand le poêle est allumé ou en transition,
# 30 min quand il est éteint (pour ménager l'API MCZ tout en voyant un
# allumage fait depuis le panneau, l'appli ou le chrono).
DEFAULT_SCAN_INTERVAL: Final = 300
DEFAULT_SCAN_INTERVAL_OFF: Final = 1800
MIN_SCAN_INTERVAL: Final = 60
MAX_SCAN_INTERVAL: Final = 7200
REQUEST_TIMEOUT: Final = 20  # secondes
WRITE_ACK_WAIT: Final = 3  # secondes d'attente d'un accusé après une commande
COMMAND_SETTLE_DELAY: Final = 3  # secondes avant la relecture qui suit une commande
CONF_TEMPERATURE_SENSORS: Final = "temperature_sensors"
CONF_MIN_RESTART_DELAY: Final = "min_restart_delay"
DEFAULT_MIN_RESTART_DELAY: Final = 60  # minutes entre une extinction et un rallumage
CONF_OVERHEAT_MARGIN: Final = "overheat_margin"
DEFAULT_OVERHEAT_MARGIN: Final = 1.5  # °C au-dessus de la consigne (0 = désactivé)
CONF_OVERHEAT_DELAY: Final = "overheat_delay"
DEFAULT_OVERHEAT_DELAY: Final = 20  # minutes de dépassement avant coupure
OVERHEAT_MAX_POWER: Final = 2  # coupure seulement si le poêle est déjà au ralenti
CONF_BOOST_DELTA: Final = "boost_delta"
DEFAULT_BOOST_DELTA: Final = 2.0  # °C ajoutés à la consigne pendant un boost
BOOST_MIN_OFFSET: Final = 1.0  # correction minimale pendant un boost (mode zone)
BOOST_MINUTES: Final = 60  # durée fixe d'un boost
BOOST_POWER: Final = 4  # puissance pendant un boost
# Démarrage du matin (créneau du planning qui remonte la consigne).
MORNING_RAISE_MIN: Final = 1.0  # °C : hausse de consigne qui signale le matin
MORNING_POWER: Final = 3
MORNING_POWER_COLD: Final = 4  # si la zone est à plus de MORNING_COLD_GAP sous la consigne
MORNING_COLD_GAP: Final = 1.5
MORNING_POWER_HOLD: Final = 30  # minutes avant que la régulation reprenne (Confort)
REMOTE_PROBE_STALE_AFTER: Final = 6  # heures sans variation avant alerte (piles ?)
