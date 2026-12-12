# MCZ Maestro (1re génération) pour Home Assistant

> [!WARNING]
> Je partage ce projet parce qu'il fonctionne chez moi et qu'il peut en
> inspirer d'autres, mais il n'est pas encore prévu pour être facilement
> installé et configuré.
>
> *I share this project because it works at home and may inspire others, but
> it is not yet meant to be easy to install and configure.*

[English below](#english)

Intégration Home Assistant **non officielle** pour les poêles à granulés MCZ
équipés du **premier module Wi-Fi Maestro** (appli « MCZ Maestro » /
« Maestro Upgrade », serveur `app.mcz.it:9000`). Les poêles Maestro+ (2e
génération) ne sont pas concernés : utilisez plutôt l'intégration `maestro_mcz`.

Testée sur un MCZ Loop Air (Maestro 1).

> ⚠️ **Avertissement.** Projet personnel, sans lien avec MCZ. Le protocole a été
> reconstitué par la communauté (merci à
> [Chibald/maestrogateway](https://github.com/Chibald/maestrogateway) et
> [Alardware/mcz-maestro](https://github.com/Alardware/mcz-maestro)). Un poêle à
> granulés est un appareil de combustion : utilisez cette intégration à vos
> risques, ne laissez pas le poêle sans surveillance d'une manière que la notice
> interdit, et en cas d'alarme de sécurité, suivez la notice et votre technicien.

## Fonctionnalités

- **Lecture** de l'état (allumage, puissance, extinction, veille, alarmes),
  températures (pièce, fumées, carte), ventilateurs, vis, compteurs (heures,
  allumages, heures avant entretien), modes (éco, silence, chrono, été…).
- **Thermostat** `climate` :
  - Chauffe / Arrêt (Arrêt = interrupteur général : le poêle est coupé et les
    plannings qui envoient une consigne sont ignorés) ;
  - consigne 10–30 °C (pas de 0,5), 16–26 °C avec la régulation de zone
    (la plage que le poêle peut recevoir) ;
  - presets **Éco** (mode éco du poêle : il se met en veille à la consigne),
    **Confort** (chauffe continue) et **Boost** (1 h avec consigne relevée,
    puis retour à l'état précédent) ;
  - **régulation de zone** optionnelle : choisissez un ou plusieurs thermomètres
    Home Assistant, le thermostat régule sur leur moyenne en corrigeant
    lentement la consigne envoyée au poêle. La puissance n'est jamais
    pilotée : c'est le **mode dynamique** du poêle qui la choisit, et
    l'intégration l'impose quand elle pilote (un poêle repassé en manuel est
    remis en dynamique, avec un avertissement s'il refuse) ;
  - en **Éco avec régulation de zone** (0.3.0), ce sont les thermomètres qui
    décident : arrêt quand la zone atteint la consigne, chauffe quand elle est
    descendue de 1 °C en dessous ; la consigne envoyée passe au-dessus ou en
    dessous de la sonde du poêle, qui exécute (Eco stop). Pas d'allumage si la
    zone est déjà chaude, arrêt de secours si le poêle chauffe encore 45 min
    après une décision d'arrêt ;
  - rallumage automatique quand un planning envoie une consigne (thermostat
    sur Chauffe), avec un délai minimal après une extinction normale (pas
    après un arrêt sur alarme), conservé aux redémarrages de HA. N'envoyez pas
    `hvac_mode` dans les créneaux : Scheduler en fait un `set_hvac_mode`
    qui annulerait un Arrêt volontaire ;
  - correction de consigne plafonnée à ±2 °C et remise à zéro à chaque
    nouvelle consigne.
- Interrupteur **« Pilotage par Home Assistant »** (coupe-circuit) : coupé,
  l'intégration n'envoie plus **aucune** commande au poêle (planning,
  régulation, boost, rallumage) et se contente d'afficher l'état ; on reprend
  la main avec l'appli MCZ ou le panneau. Rallumé, HA reprend la main tout de
  suite : consigne renvoyée et poêle rallumé si le thermostat est sur Chauffe
  (délai minimal après extinction respecté). Exemple d'automatisation qui
  rejoue aussi le créneau en cours du planning :
  [`examples/automation_resume_schedule.yaml`](examples/automation_resume_schedule.yaml).
- Avertissement au journal quand la relecture ne montre pas l'effet d'une
  commande (consigne, éco, marche/arrêt).
- **Alarmes** : capteur « Alarme en cours » avec code (A01…A23), libellé, cause
  probable et action conseillée (attributs `cause`, `action`, `pellets`…).
  Le thermostat passe sur Arrêt à chaque alarme.
- Bouton **Acquitter l'alarme** (A01/A02 seulement), **désactivé par défaut** :
  la commande n'a pas encore été validée sur un vrai poêle.

## Commandes envoyées au poêle

L'intégration n'écrit que des paramètres d'une liste blanche (`protocol.py`) :

| Paramètre | Rôle | Valeurs |
|---|---|---|
| 34 | marche / arrêt | 1 / 40 |
| 41 | mode éco (preset Éco seulement ; observé : active aussi le mode dynamique) | 0 / 1 |
| 42 | consigne | 20–60 (°C × 2) |
| 149 | profil : mode dynamique (observé : écrit par l'appli MCZ) | 1 |
| 1 | acquittement d'alarme (non validé) | 255 |

Toute autre écriture est refusée avant l'envoi.

## Règles métier

Le comportement attendu est décrit règle par règle, en **Étant donné / Quand
/ Alors**, dans [`docs/regles_metier.md`](docs/regles_metier.md). Chaque règle
cite les tests qui la vérifient, et la CI échoue si une règle n'a pas de test
ou si un test ne correspond à aucune règle.

## Installation

**HACS** : ajoutez ce dépôt comme dépôt personnalisé (type « Intégration »),
installez « MCZ Maestro (1st generation) », puis redémarrez Home Assistant.

**Manuel** : copiez `custom_components/mcz_maestro_gen1` dans
`/config/custom_components/` et redémarrez.

## Configuration

Paramètres → Appareils et services → Ajouter → « MCZ Maestro ». Il faut :

- le **numéro de série** (S/N) du poêle ;
- la **MAC de la section « REMOTE »** de l'étiquette du module Wi-Fi (12
  caractères hexadécimaux). Attention : ce n'est **pas** la MAC réseau que
  voit votre box.

Options (Configurer) : intervalles de lecture (300 s allumé, 1800 s éteint),
thermomètres de la zone, délai minimal avant rallumage, degrés ajoutés
pendant le boost.

Exemples de carte et d'automatisation de notification : dossier
[`examples/`](examples/).

## Limites

- Passe par le **cloud MCZ** (`app.mcz.it:9000`, socket.io) : sans Internet ou
  si MCZ coupe ce serveur, plus de lecture ni de commande.
- Pas de capteur de niveau de granulés sur la plupart des modèles : un réservoir
  vide se traduit par une alarme A02 (ou A01 à l'allumage).
- Libellés des entités en français ; traduction anglaise partielle.

## Développement

```bash
python -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest -q
```

**Débogage** : « Activer la journalisation de débogage » sur l'intégration
détaille les échanges avec le cloud, chaque lecture, chaque pas de
régulation et chaque décision de rallumage (sans numéro de série ni MAC).

`read_info.py` : test de connexion en **lecture seule** (`MCZ_SERIAL` et
`MCZ_MAC` dans l'environnement ou un fichier `.env`, ignoré par git).

Licence MIT.

---

## English

**Unofficial** Home Assistant integration for MCZ pellet stoves fitted with the
**first-generation Maestro Wi-Fi module** ("MCZ Maestro" app, server
`app.mcz.it:9000`). Maestro+ (2nd generation) stoves are not supported: use
`maestro_mcz` instead. Tested on an MCZ Loop Air.

> ⚠️ **Disclaimer.** Personal project, not affiliated with MCZ. The protocol
> was reverse-engineered by the community (thanks to Chibald/maestrogateway and
> Alardware/mcz-maestro). A pellet stove is a combustion appliance: use at your
> own risk and follow your stove's manual and technician for safety alarms.

**Features**: full status reading; a `climate` thermostat with Heat/Off (Off
is a master switch), 10–30 °C setpoint, Eco / Comfort / Boost
presets (Boost = 1 h raised setpoint), optional zone regulation from Home
Assistant thermometers (setpoint correction only; keep the stove in dynamic
mode, power is never set: the integration enforces the stove's dynamic mode
while in control), 16–26 °C in zone mode,
automatic relight when a schedule sends a setpoint (do not send `hvac_mode`
from Scheduler), setpoint correction capped at ±2 °C; in Eco with zone
regulation (0.3.0) the thermometers decide: stop at the target, heat again
1 °C below, the stove setpoint being moved above or below its own probe (no
useless ignition, safety shutdown after 45 min);
an **"HA control" kill switch** (off = the integration sends nothing at
all, read-only, the MCZ app is in charge; back on = control resumes at once:
target re-sent, stove relit if the thermostat is on Heat);
an alarm sensor with code, label, likely cause and advice; an alarm
acknowledge button (A01/A02 only, **disabled by default, not yet validated**).

**Commands sent**: only whitelisted parameters — 34 on/off (1/40), 41 eco
(0/1), 42 setpoint (20–60, °C × 2), 149 dynamic mode (1), 1 alarm reset (255,
unvalidated). Anything else is rejected before sending.

**Business rules**: every expected behaviour is written as Given / When /
Then (in French) in [`docs/regles_metier.md`](docs/regles_metier.md), each
rule listing the tests that check it.

**Install**: HACS custom repository (type Integration), or copy
`custom_components/mcz_maestro_gen1` to `/config/custom_components/`, then
restart.

**Setup**: you need the stove **serial number** and the **MAC printed in the
"REMOTE" section** of the Wi-Fi module label (not the network MAC).

**Limits**: relies on the MCZ cloud; most models have no pellet level sensor
(an empty hopper shows up as alarm A02/A01); entity names are mainly French.

MIT licence.
