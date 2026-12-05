"""Test de connexion LECTURE SEULE au cloud MCZ Maestro (1re génération).

Envoie uniquement : join, RecuperoParametri, C|RecuperoInfo.
Aucune commande WriteParametri n'est envoyée.

Usage :
    MCZ_SERIAL=... MCZ_MAC=... .venv/bin/python read_info.py
(ou un fichier .env, ignoré par git, avec ces deux variables)
"""

import asyncio
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import websockets

URL = "ws://app.mcz.it:9000/socket.io/?EIO=3&transport=websocket"
ALLOWED_REQUESTS = {"RecuperoParametri", "C|RecuperoInfo"}

STATES = {
    0: "Éteint", 1: "Contrôle chaud/froid", 2: "Nettoyage à froid",
    3: "Chargement pellets à froid", 4: "Allumage 1 à froid", 5: "Allumage 2 à froid",
    6: "Nettoyage à chaud", 7: "Chargement pellets à chaud", 8: "Allumage 1 à chaud",
    9: "Allumage 2 à chaud", 10: "Stabilisation", 11: "Puissance 1", 12: "Puissance 2",
    13: "Puissance 3", 14: "Puissance 4", 15: "Puissance 5", 30: "Diagnostic",
    31: "Allumé", 40: "Extinction", 41: "Refroidissement", 42: "Nettoyage bas",
    43: "Nettoyage haut", 44: "Déblocage vis", 45: "Auto Eco", 46: "Veille",
    48: "Diagnostic", 49: "Chargement vis sans fin", 69: "Attente alarmes sécurité",
}

# index (1-based après le type de trame) -> (nom, conversion)
INFO_FIELDS = {
    1: ("etat", "state"), 2: ("ventilateur", "int"), 5: ("temp_fumees_C", "int"),
    6: ("temp_ambiante_C", "half"), 10: ("bougie_allumage", "int"),
    12: ("rpm_extracteur_fumees", "int"), 13: ("rpm_vis_consigne", "int"),
    14: ("rpm_vis_reel", "int"), 17: ("brasero", "int"), 18: ("profil", "int"),
    22: ("mode_dynamique", "int"), 23: ("eco", "int"), 24: ("silence", "int"),
    25: ("chrono", "int"), 26: ("consigne_C", "half"), 28: ("temp_carte_C", "half"),
    29: ("niveau_puissance", "int"), 30: ("firmware", "int"),
    32: ("heure", "int"), 33: ("minute", "int"), 34: ("jour", "int"),
    35: ("mois", "int"), 36: ("annee", "int"), 37: ("heures_fonctionnement", "hours"),
    43: ("heures_avant_entretien", "int"), 45: ("nb_allumages", "int"),
    47: ("capteur_pellets", "int"), 51: ("mode_ete", "int"),
}


def load_env():
    env_file = Path(__file__).with_name(".env")
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def decode_info(frame: str) -> dict:
    f = frame.split("|")
    out = {}
    for idx, (name, conv) in INFO_FIELDS.items():
        if idx >= len(f):
            continue
        v = int(f[idx], 16)
        if conv == "half":
            v = v / 2
        elif conv == "hours":
            v = round(v / 3600, 1)
        elif conv == "state":
            v = f"{v} ({STATES.get(v, 'Alarme/erreur' if 50 <= v <= 69 else 'inconnu')})"
        out[name] = v
    return out


async def main():
    load_env()
    serial = re.sub(r"\s", "", os.environ.get("MCZ_SERIAL", "")).upper()
    mac = re.sub(r"[\s:.\-]", "", os.environ.get("MCZ_MAC", "")).upper()
    if not serial or not re.fullmatch(r"[0-9A-F]{12}", mac):
        sys.exit("Définir MCZ_SERIAL et MCZ_MAC (env ou .env)")

    log = Path(__file__).with_name("frames.log").open("a")

    def record(direction, text):
        line = f"{datetime.now().isoformat(timespec='seconds')} {direction} {text}"
        log.write(line + "\n"); log.flush()
        print(line.replace(serial, "<SERIE>").replace(mac, "<MAC>"))

    async with websockets.connect(URL, open_timeout=15) as ws:
        async def emit(event, data):
            if event == "chiedo":
                assert data["richiesta"] in ALLOWED_REQUESTS, "commande interdite"
            pkt = "42" + json.dumps([event, data], separators=(",", ":"))
            record(">>", pkt)
            await ws.send(pkt)

        opening = await asyncio.wait_for(ws.recv(), 15)
        record("<<", opening)
        ping_interval = json.loads(opening[1:]).get("pingInterval", 25000) / 1000

        # Attendre la confirmation de connexion au namespace ("40") avant d'émettre
        while True:
            m = await asyncio.wait_for(ws.recv(), 15)
            record("<<", m)
            if m.startswith("40"):
                break

        base = {"serialNumber": serial, "macAddress": mac}
        await emit("join", {**base, "type": "Android-App"})
        await emit("chiedo", {**base, "tipoChiamata": 0, "richiesta": "RecuperoParametri"})
        await emit("chiedo", {**base, "tipoChiamata": 1, "richiesta": "C|RecuperoInfo"})

        info = None
        deadline = asyncio.get_running_loop().time() + 40
        next_ping = asyncio.get_running_loop().time() + ping_interval
        while asyncio.get_running_loop().time() < deadline and info is None:
            try:
                msg = await asyncio.wait_for(ws.recv(), 2)
            except asyncio.TimeoutError:
                msg = None
            now = asyncio.get_running_loop().time()
            if now >= next_ping:
                await ws.send("2"); next_ping = now + ping_interval
            if msg is None or msg == "3":
                continue
            record("<<", msg)
            if msg.startswith("42"):
                event, data = json.loads(msg[2:])[:2]
                if event == "rispondo" and isinstance(data, dict):
                    raw = data.get("stringaRicevuta", "")
                    if raw.startswith("01|"):
                        info = decode_info(raw)

    if info:
        print("\n=== Infos décodées ===")
        for k, v in info.items():
            print(f"  {k}: {v}")
    else:
        print("\nAucune trame d'info (01|...) reçue en 30 s.")


if __name__ == "__main__":
    asyncio.run(main())
