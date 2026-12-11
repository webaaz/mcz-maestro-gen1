# Règles métier

Spécification fonctionnelle de l'intégration, écrite en **Étant donné /
Quand / Alors**. Chaque règle porte un identifiant (RM-xx) et la liste des
tests qui la vérifient.

Ce fichier est vérifié par `tests/test_regles_metier.py` :

- chaque règle doit citer au moins un test ;
- chaque test cité doit exister ;
- chaque test du dépôt doit être cité par au moins une règle.

Une règle ajoutée sans test, un test renommé ou un test ajouté sans règle font
échouer la CI. Les identifiants ne changent jamais : une nouvelle règle prend
le numéro suivant, même si elle est rangée au milieu d'une section.

Vocabulaire :

- **thermostat** : l'entité `climate` du poêle ;
- **créneau** : un changement de consigne envoyé par un planning (Scheduler…)
  ;
- **zone** : les thermomètres Home Assistant choisis dans les options ;
- **correction** : l'écart ajouté par la régulation de zone à la consigne
  envoyée au poêle ;
- **coupe-circuit** : l'interrupteur « Pilotage par Home Assistant ».

---

## 1. Commandes envoyées au poêle

### RM-01 — Liste blanche des écritures

- **Étant donné** une écriture vers un paramètre absent de la liste blanche
  (puissance 36 comprise), ou une valeur hors de la plage autorisée
- **Quand** l'intégration veut l'envoyer
- **Alors** elle est refusée avant toute connexion au cloud ; seuls passent 34
  marche/arrêt (1/40), 41 éco (0/1), 42 consigne (20–60), 149 profil (1 =
  mode dynamique, seule valeur permise) et 1 acquittement (255)

Tests : `test_protocol.py::test_unlisted_requests_are_refused`,
`test_protocol.py::test_whitelisted_writes`,
`test_transport.py::test_write_request_refused_before_connecting`

### RM-02 — Codage de la consigne

- **Étant donné** une consigne en °C au demi-degré
- **Quand** elle est envoyée au poêle
- **Alors** la valeur écrite dans le paramètre 42 est la consigne × 2

Tests : `test_protocol.py::test_setpoint_value`

### RM-03 — La puissance n'est jamais pilotée

- **Étant donné** le poêle en mode dynamique (il choisit sa puissance)
- **Quand** un créneau, un boost ou la régulation de zone agit
- **Alors** aucune commande de puissance (paramètre 36) n'est envoyée

Tests : `test_boost.py::test_boost_sends_no_power`,
`test_master_switch.py::test_morning_slot_sends_no_power`,
`test_climate_zone.py::test_dynamic_mode_keeps_setpoint_correction_without_power`

### RM-56 — Mode dynamique imposé quand HA pilote

- **Étant donné** le pilotage par Home Assistant actif et aucune alarme en
  cours, quel que soit l'état du thermostat
- **Quand** une lecture montre le poêle en mode manuel (puissance réglée
  depuis l'appli ou le panneau)
- **Alors** HA le remet en mode dynamique (paramètre 149 = 1) et l'inscrit au
  journal ; s'il est déjà en dynamique, rien n'est envoyé

Tests : `test_dynamic_mode.py::test_manual_mode_is_switched_back_to_dynamic`,
`test_dynamic_mode.py::test_dynamic_mode_imposed_even_with_thermostat_off`

### RM-57 — Mode dynamique vérifié

- **Étant donné** HA qui vient de demander le mode dynamique
- **Quand** la relecture montre le poêle toujours en manuel
- **Alors** un avertissement est écrit au journal et dans les logs, et HA
  n'insiste pas aux lectures suivantes, jusqu'à ce que le poêle soit revu en
  dynamique puis en ressorte

Tests : `test_dynamic_mode.py::test_stove_refusing_dynamic_mode_is_reported_once`

### RM-58 — Mode manuel respecté hors pilotage

- **Étant donné** le coupe-circuit coupé, ou une alarme en cours
- **Quand** une lecture montre le poêle en mode manuel
- **Alors** rien n'est envoyé ; à la réactivation du coupe-circuit, le mode
  dynamique est imposé de nouveau

Tests : `test_dynamic_mode.py::test_dynamic_mode_not_imposed_when_control_off`,
`test_dynamic_mode.py::test_dynamic_mode_not_imposed_during_alarm`,
`test_dynamic_mode.py::test_dynamic_mode_imposed_when_control_back_on`

### RM-04 — Échec d'une commande visible

- **Étant donné** le cloud MCZ qui refuse ou ne transmet pas une commande
- **Quand** l'utilisateur agit sur le thermostat
- **Alors** l'action échoue avec un message d'erreur (pas d'échec silencieux)

Tests : `test_climate.py::test_command_failure_raises`

### RM-62 — Effet d'une commande vérifié

- **Étant donné** une consigne, un preset (éco) ou une marche/arrêt envoyé au
  poêle
- **Quand** la relecture qui suit ne montre pas l'effet attendu (consigne
  différente, mode éco inchangé, poêle toujours éteint après un allumage ou
  toujours en marche après un arrêt)
- **Alors** un avertissement « commande sans effet » est écrit au journal et
  dans les logs ; la commande n'est pas renvoyée automatiquement

Tests : `test_command_check.py::test_command_without_effect_is_reported`,
`test_command_check.py::test_ignition_without_effect_is_reported`,
`test_command_check.py::test_applied_command_gives_no_warning`

### RM-05 — Relecture après une commande

- **Étant donné** une commande envoyée avec succès
- **Quand** le délai de stabilisation (3 s) est passé
- **Alors** l'état est relu aussitôt et la lecture repasse à l'intervalle
  « allumé »

Tests : `test_climate.py::test_set_temperature_sends_setpoint_and_refreshes`,
`test_init.py::test_refresh_after_command_goes_active`

## 2. Lecture de l'état

### RM-06 — Intervalle de lecture adaptatif

- **Étant donné** les options par défaut
- **Quand** le poêle est allumé ou en transition (allumage, extinction,
  alarme)
- **Alors** il est lu toutes les 5 min ; éteint (code 0), toutes les 30 min

Tests : `test_init.py::test_default_intervals`,
`test_init.py::test_adaptive_interval`

### RM-07 — Bornes des intervalles

- **Étant donné** l'écran d'options de l'intégration
- **Quand** l'utilisateur saisit des intervalles
- **Alors** ils sont pris en compte s'ils sont entre 60 s et 7200 s, et
  refusés sinon

Tests : `test_init.py::test_options_change_interval`,
`test_init.py::test_options_refuse_out_of_range_intervals`

### RM-08 — Échec de lecture

- **Étant donné** une lecture qui échoue (cloud injoignable, délai dépassé)
- **Quand** le cycle de lecture se termine
- **Alors** le capteur de connectivité passe à « déconnecté » et l'intervalle
  en cours est conservé

Tests : `test_init.py::test_connectivity_goes_off_on_failure`,
`test_init.py::test_failure_keeps_current_interval`

### RM-09 — Cloud indisponible au démarrage

- **Étant donné** le cloud MCZ injoignable
- **Quand** Home Assistant charge l'intégration
- **Alors** le chargement est reporté et retenté (pas d'erreur définitive)

Tests : `test_init.py::test_setup_retry_when_cloud_down`

### RM-10 — Décodage de la trame d'information

- **Étant donné** une trame `01|…` renvoyée par le poêle
- **Quand** elle est décodée
- **Alors** les entités affichent état, températures, puissance, ventilateur,
  compteurs et modes ; une trame d'un autre type, tronquée ou illisible est
  rejetée

Tests : `test_protocol.py::test_decode_real_info_frame`,
`test_protocol.py::test_decode_rejects_parameters_frame`,
`test_protocol.py::test_decode_rejects_short_or_garbage`,
`test_protocol.py::test_state_keys`,
`test_init.py::test_setup_and_entities`

### RM-11 — Dialogue socket.io avec le cloud

- **Étant donné** une connexion au serveur MCZ
- **Quand** l'intégration demande l'état
- **Alors** elle attend l'ouverture de l'espace de noms avant d'envoyer,
  répond aux pings du serveur, et signale une erreur si la réponse n'arrive
  pas ou si la connexion échoue ; les messages illisibles sont ignorés

Tests : `test_transport.py::test_fetch_info_ok`,
`test_transport.py::test_does_not_send_before_namespace_ack`,
`test_transport.py::test_answers_server_ping`,
`test_transport.py::test_no_response_times_out`,
`test_transport.py::test_connection_error`,
`test_protocol.py::test_events_roundtrip`,
`test_protocol.py::test_parse_event_rejects_garbage`

### RM-12 — Envoi d'une commande au cloud

- **Étant donné** une écriture autorisée
- **Quand** elle est envoyée
- **Alors** l'intégration s'annonce (`join`) puis envoie la commande ; sans
  accusé dans les 3 s, la commande est considérée comme partie ; si la
  connexion n'a jamais pu s'établir, c'est une erreur

Tests : `test_transport.py::test_write_sends_join_then_command_and_returns_on_ack`,
`test_transport.py::test_write_without_ack_is_considered_sent`,
`test_transport.py::test_write_fails_if_never_connected`

## 3. Configuration

### RM-13 — Ajout du poêle

- **Étant donné** le numéro de série et la MAC de la section « REMOTE »
- **Quand** l'utilisateur ajoute l'intégration
- **Alors** les identifiants sont normalisés, le poêle est interrogé et
  l'entrée est créée ; un numéro de série ou une MAC au mauvais format est
  refusé

Tests : `test_config_flow.py::test_flow_success`,
`test_config_flow.py::test_flow_invalid_format`,
`test_protocol.py::test_normalize_identifiers`

### RM-14 — Erreurs pendant l'ajout

- **Étant donné** un cloud injoignable ou un poêle qui ne répond pas
- **Quand** l'utilisateur valide le formulaire
- **Alors** une erreur explicite s'affiche et il peut réessayer avec succès

Tests : `test_config_flow.py::test_flow_errors_then_recover`

### RM-15 — Un poêle, une seule entrée

- **Étant donné** un poêle déjà configuré
- **Quand** on l'ajoute une deuxième fois
- **Alors** l'ajout est interrompu (« déjà configuré »)

Tests : `test_config_flow.py::test_flow_already_configured`

### RM-16 — Diagnostics sans identifiants

- **Étant donné** un utilisateur qui télécharge les diagnostics
- **Quand** le fichier est généré
- **Alors** le numéro de série et la MAC y sont masqués

Tests : `test_init.py::test_diagnostics_redacts_identifiers`

## 4. Thermostat

### RM-17 — État affiché

- **Étant donné** un code d'état du poêle
- **Quand** le thermostat est mis à jour
- **Alors** il affiche Chauffe/Arrêt et l'action en cours (chauffe, allumage,
  extinction, veille…) d'après ce code

Tests : `test_climate.py::test_state_when_heating`,
`test_climate.py::test_state_mapping`

### RM-18 — Changement de consigne

- **Étant donné** le thermostat sans zone configurée (avec zone : RM-63)
- **Quand** l'utilisateur ou un créneau change la consigne
- **Alors** elle est envoyée telle quelle si elle est dans 10–30 °C, refusée
  sinon, et rien n'est envoyé si elle ne change pas ; avec `hvac_mode: heat`,
  la consigne part d'abord, puis l'allumage

Tests : `test_climate.py::test_temperature_out_of_range_is_rejected`,
`test_climate.py::test_same_temperature_sends_nothing`,
`test_climate.py::test_set_temperature_with_mode`

### RM-19 — Le thermostat est l'interrupteur général

- **Étant donné** le poêle allumé
- **Quand** l'utilisateur met le thermostat sur Arrêt
- **Alors** le poêle est éteint ; remis sur Chauffe, il est rallumé, et rien
  n'est envoyé s'il tourne déjà ; tant que le thermostat est sur Arrêt, HA ne
  rallume jamais le poêle de lui-même (ni planning, ni régulation, ni reprise
  du pilotage), avec deux exceptions voulues :
  - un **boost** demandé explicitement allume le poêle, qui est rééteint à la
    fin du boost (RM-36) ;
  - un **allumage depuis le panneau ou l'appli** repasse le thermostat sur
    Chauffe (RM-28)

Tests : `test_climate.py::test_turn_off_and_on`,
`test_climate.py::test_turn_on_when_already_on_sends_nothing`,
`test_master_switch.py::test_schedule_ignored_when_thermostat_off`,
`test_ha_control.py::test_back_on_with_thermostat_off_sends_nothing`,
`test_master_switch.py::test_boost_from_thermostat_off_restores_off`,
`test_master_switch.py::test_panel_ignition_switches_thermostat_back_on`

### RM-20 — Arrêt conservé au redémarrage

- **Étant donné** le thermostat sur Arrêt
- **Quand** Home Assistant redémarre
- **Alors** le thermostat est toujours sur Arrêt

Tests : `test_master_switch.py::test_thermostat_off_is_restored_after_restart`

### RM-21 — Presets Éco et Confort

- **Étant donné** le mode éco du poêle
- **Quand** il change sur le poêle, ou que l'utilisateur choisit un preset
- **Alors** le preset affiché suit le poêle (Éco = mode éco actif, Confort
  sinon) et choisir un preset envoie le paramètre 41

Tests : `test_climate.py::test_preset_follows_eco_flag`,
`test_climate.py::test_set_preset_sends_eco_command`

## 5. Planning et rallumage

### RM-22 — Un créneau rallume le poêle

- **Étant donné** le thermostat sur Chauffe et le poêle éteint (y compris
  depuis le panneau ou l'appli)
- **Quand** un créneau envoie une consigne (avec ou sans `hvac_mode`)
- **Alors** la consigne est envoyée et le poêle est rallumé

Tests : `test_master_switch.py::test_schedule_relights_stove_turned_off_from_panel`,
`test_master_switch.py::test_slot_with_hvac_mode_heat_still_relights`

### RM-23 — Thermostat sur Arrêt : pas de rallumage

- **Étant donné** le thermostat mis sur Arrêt dans Home Assistant
- **Quand** un créneau envoie une consigne
- **Alors** la consigne suit, mais le poêle n'est pas rallumé et le
  thermostat reste sur Arrêt

Tests : `test_master_switch.py::test_schedule_ignored_when_thermostat_off`

### RM-24 — Délai minimal avant rallumage

- **Étant donné** une extinction normale (par HA, le panneau ou l'appli ; pas
  un arrêt sur alarme, voir RM-64) il y a moins que le délai minimal (60 min
  par défaut)
- **Quand** un créneau ou l'utilisateur demande la chauffe
- **Alors** le rallumage est différé à la fin du délai, avec un message
  indiquant l'heure, puis se fait automatiquement

Tests : `test_master_switch.py::test_schedule_relight_waits_for_restart_delay`,
`test_master_switch.py::test_turning_on_in_ha_during_delay_schedules_relight`,
`test_climate.py::test_observed_shutdown_blocks_restart`

### RM-64 — Pas de délai minimal après un arrêt sur alarme

- **Étant donné** un poêle arrêté par une alarme, y compris une alarme
  survenue pendant une extinction en cours
- **Quand** l'alarme est acquittée puis que la chauffe est demandée (thermostat
  remis sur Chauffe)
- **Alors** le poêle est rallumé tout de suite : seules les extinctions
  normales lancent le délai minimal

Tests : `test_master_switch.py::test_alarm_stop_does_not_start_restart_delay`,
`test_master_switch.py::test_alarm_during_shutdown_cancels_restart_delay`,
`test_master_switch.py::test_normal_shutdown_still_starts_restart_delay`

### RM-25 — Délai minimal désactivable

- **Étant donné** un délai minimal réglé à 0 dans les options
- **Quand** la chauffe est demandée juste après une extinction
- **Alors** le poêle est rallumé immédiatement

Tests : `test_climate.py::test_restart_guard_can_be_disabled`

### RM-26 — Une extinction en cours n'est jamais interrompue

- **Étant donné** le poêle en extinction ou en refroidissement
- **Quand** un créneau arrive ou qu'un boost est demandé
- **Alors** aucun allumage n'est envoyé (le boost est refusé avec un message)

Tests : `test_master_switch.py::test_schedule_never_interrupts_shutdown`,
`test_boost.py::test_boost_refused_during_shutdown`

### RM-27 — La veille éco n'est pas un arrêt

- **Étant donné** le poêle en veille du mode éco (consigne atteinte)
- **Quand** un créneau arrive
- **Alors** aucun allumage n'est forcé : le poêle se rallume seul

Tests : `test_master_switch.py::test_eco_stop_standby_is_left_alone`

### RM-28 — Allumage depuis le panneau

- **Étant donné** le thermostat sur Arrêt
- **Quand** le poêle est allumé depuis le panneau ou l'appli
- **Alors** le thermostat repasse sur Chauffe

Tests : `test_master_switch.py::test_panel_ignition_switches_thermostat_back_on`

### RM-59 — Rallumage différé conservé au redémarrage

- **Étant donné** un rallumage différé programmé (délai minimal)
- **Quand** Home Assistant redémarre
- **Alors** le rallumage est reprogrammé à la même heure ; si cette heure est
  passée pendant l'arrêt de HA, il se fait dès le redémarrage

Tests : `test_master_switch.py::test_delayed_relight_survives_restart`,
`test_master_switch.py::test_overdue_relight_happens_at_startup`

### RM-60 — Délai minimal conservé au redémarrage

- **Étant donné** une extinction il y a moins que le délai minimal
- **Quand** Home Assistant redémarre puis qu'un créneau demande la chauffe
- **Alors** le délai est toujours compté depuis cette extinction : pas de
  rallumage avant sa fin

Tests : `test_master_switch.py::test_restart_delay_survives_restart`

## 6. Alarmes

### RM-29 — Fiche d'alarme

- **Étant donné** un code d'état d'alarme (50 et au-delà) dans la trame
- **Quand** l'état est lu
- **Alors** le capteur « Alarme en cours » affiche le code A01…A23, le
  libellé, la cause probable et l'action conseillée ; un code inconnu reçoit
  une fiche générique et est journalisé

Tests : `test_alarms.py::test_every_alarm_state_has_a_sheet`,
`test_alarms.py::test_unknown_alarm_code`,
`test_alarms.py::test_unknown_alarm_is_logged`,
`test_alarms.py::test_alarm_sensor_and_planning_suspended`

### RM-30 — Une alarme suspend le planning

- **Étant donné** le thermostat sur Chauffe
- **Quand** une alarme apparaît
- **Alors** le thermostat passe sur Arrêt, et aucun créneau ne rallume le
  poêle tant que l'utilisateur ne l'a pas remis sur Chauffe

Tests : `test_alarms.py::test_alarm_sensor_and_planning_suspended`

### RM-31 — Une alarme annule le boost

- **Étant donné** un boost en cours
- **Quand** une alarme apparaît
- **Alors** le boost est annulé (le capteur « fin du boost » se vide), la
  consigne d'avant est rétablie, le thermostat passe sur Arrêt, et la fin
  prévue du boost n'envoie rien

Tests : `test_boost.py::test_alarm_during_boost_cancels_it`

### RM-32 — Acquittement à distance limité

- **Étant donné** le bouton « Acquitter l'alarme » (désactivé par défaut)
- **Quand** l'utilisateur l'active et l'appuie
- **Alors** l'acquittement n'est envoyé que pour A01/A02 (granulés) ; il est
  refusé pour les alarmes de sécurité et quand il n'y a pas d'alarme

Tests : `test_alarms.py::test_only_pellet_alarms_are_remotely_resettable`,
`test_alarms.py::test_reset_allowed_for_pellet_alarm`,
`test_alarms.py::test_reset_refused_for_safety_alarms`,
`test_alarms.py::test_reset_refused_without_alarm`

## 7. Boost

### RM-33 — Boost d'une heure

- **Étant donné** le poêle allumé en mode éco
- **Quand** l'utilisateur lance le boost
- **Alors** la consigne monte de `boost_delta` (2 °C par défaut, correction de
  zone d'au moins 1 °C), le mode éco est coupé ; au bout d'une heure, la
  consigne et le mode d'avant sont rétablis

Tests : `test_boost.py::test_boost_button_starts_then_ends_automatically`

### RM-34 — Deuxième appui

- **Étant donné** un boost en cours
- **Quand** l'utilisateur appuie de nouveau sur le bouton boost
- **Alors** le boost s'arrête et l'état d'avant est rétabli

Tests : `test_boost.py::test_second_press_stops_boost`

### RM-35 — Le boost allume le poêle

- **Étant donné** le poêle éteint, même pendant le délai minimal
- **Quand** l'utilisateur lance le boost
- **Alors** le poêle est allumé (demande explicite), avec un avertissement
  dans le journal si le délai minimal est passé outre

Tests : `test_boost.py::test_boost_relights_stove_and_keeps_it_on_when_thermostat_heats`,
`test_boost.py::test_boost_overrides_restart_guard_with_warning`

### RM-36 — Fin du boost et marche/arrêt

- **Étant donné** un boost lancé poêle éteint
- **Quand** le boost se termine
- **Alors** le poêle est rééteint seulement si le thermostat était sur Arrêt
  avant le boost ; sur Chauffe, il reste allumé

Tests : `test_master_switch.py::test_boost_from_thermostat_off_restores_off`,
`test_boost.py::test_boost_relights_stove_and_keeps_it_on_when_thermostat_heats`

### RM-37 — Créneau pendant un boost

- **Étant donné** un boost en cours
- **Quand** un créneau change la consigne
- **Alors** le boost s'applique à la nouvelle consigne, qui devient la
  consigne de retour en fin de boost

Tests : `test_boost.py::test_schedule_change_during_boost_becomes_return_target`

### RM-38 — Choisir un preset pendant un boost

- **Étant donné** un boost en cours
- **Quand** l'utilisateur choisit Éco ou Confort
- **Alors** le boost se termine et le poêle reste dans le mode choisi

Tests : `test_boost.py::test_choosing_comfort_ends_boost_in_comfort`

## 8. Régulation de zone

### RM-39 — Température de la zone

- **Étant donné** des thermomètres de zone configurés
- **Quand** leurs valeurs changent
- **Alors** le thermostat affiche leur moyenne ; les valeurs indisponibles ou
  non numériques sont ignorées

Tests : `test_climate_zone.py::test_zone_temperature_and_initial_target`,
`test_climate_zone.py::test_zone_temperature_follows_sensors`,
`test_climate_zone.py::test_bad_sensor_values_are_ignored`,
`test_regulation.py::test_zone_mean`

### RM-40 — Consigne envoyée au poêle

- **Étant donné** une consigne de zone et une correction
- **Quand** la consigne est envoyée au poêle
- **Alors** c'est consigne + correction, arrondie au demi-degré et bornée à
  16–26 °C

Tests : `test_climate_zone.py::test_set_target_sends_target_plus_offset`,
`test_regulation.py::test_stove_setpoint`

### RM-63 — Plage du thermostat en mode zone

- **Étant donné** des thermomètres de zone configurés
- **Quand** l'utilisateur, un créneau, un boost ou une restauration après
  redémarrage fixe la consigne
- **Alors** le thermostat n'accepte que 16–26 °C, la plage que le poêle peut
  recevoir : une consigne hors plage demandée est refusée sans rien envoyer
  (pas de « 12 °C » qui chaufferait en réalité à 16 °C) ; une consigne
  calculée (boost, restauration) est ramenée dans la plage ; sans zone, la
  plage reste 10–30 °C (RM-18)

Tests : `test_climate_zone.py::test_zone_thermostat_range_is_stove_range`,
`test_climate_zone.py::test_restored_zone_target_is_brought_into_range`,
`test_climate_zone.py::test_boost_target_capped_at_stove_maximum`

### RM-41 — Pas de régulation

- **Étant donné** le poêle en chauffe et une zone trop froide ou trop chaude
  de plus de 0,3 °C
- **Quand** le pas de régulation arrive (au plus une écriture toutes les
  15 min)
- **Alors** la correction monte ou baisse de 0,5 °C ; dans la zone morte,
  rien n'est envoyé

Tests : `test_climate_zone.py::test_regulation_step_raises_stove_setpoint_when_zone_cold`,
`test_climate_zone.py::test_regulation_inside_deadband_sends_nothing`,
`test_regulation.py::test_next_offset`

### RM-42 — Correction plafonnée

- **Étant donné** une zone qui reste froide (ou chaude) longtemps
- **Quand** la correction s'accumule
- **Alors** elle ne dépasse jamais ±2 °C, ni ce que les bornes 16–26 °C
  permettent d'appliquer

Tests : `test_climate_zone.py::test_offset_capped_at_two_degrees`,
`test_regulation.py::test_next_offset`

### RM-43 — Régulation seulement en chauffe réelle

- **Étant donné** le poêle éteint, en allumage, en veille, ou sans
  thermomètre disponible
- **Quand** le pas de régulation arrive
- **Alors** la correction ne bouge pas et rien n'est envoyé (en mode éco, la
  zone décide : RM-66)

Tests : `test_climate_zone.py::test_no_regulation_when_stove_off`,
`test_climate_zone.py::test_no_regulation_without_sensors`,
`test_climate_zone.py::test_no_regulation_unless_actually_heating`

### RM-44 — La régulation ne fait que corriger la consigne

- **Étant donné** une zone très froide ou très chaude, hors mode éco (en mode
  éco, la zone décide de chauffer ou d'arrêter : RM-66 à RM-70)
- **Quand** la régulation agit
- **Alors** elle n'allume pas, n'éteint pas et ne touche pas au mode éco

Tests : `test_climate_zone.py::test_regulation_never_turns_stove_on_or_off`,
`test_climate_zone.py::test_hot_zone_never_writes_eco`

### RM-45 — Nouvelle consigne, correction remise à zéro

- **Étant donné** une correction accumulée
- **Quand** l'utilisateur ou un créneau fixe une nouvelle consigne
- **Alors** la correction repart de zéro (en mode éco, pas de correction :
  RM-67)

Tests : `test_climate_zone.py::test_new_target_resets_offset`

### RM-46 — Reprise après redémarrage

- **Étant donné** une consigne de zone et une correction en cours
- **Quand** Home Assistant redémarre
- **Alors** elles sont restaurées, la correction restaurée étant ramenée dans
  ±2 °C

Tests : `test_climate_zone.py::test_restores_target_and_offset`,
`test_ha_control.py::test_restored_offset_is_capped`

### RM-66 — En mode éco, la zone décide de chauffer ou d'arrêter

- **Étant donné** des thermomètres de zone, le poêle en mode éco, le
  thermostat sur Chauffe et le pilotage par HA actif (analyse du 07/12 : la
  sonde du poêle, au ras du sol, plafonne vers 20,5 °C quand les pièces
  montent à 23 °C ; on ne peut pas la laisser décider)
- **Quand** la zone atteint la consigne, ou descend d'1 °C sous la consigne
- **Alors** HA décide « arrêt » (zone ≥ consigne) ou « chauffe » (zone ≤
  consigne − 1 °C) ; entre les deux, la dernière décision est gardée
  (hystérésis de 1 °C) ; sans décision connue (démarrage de
  HA), elle est déduite du poêle (en chauffe ou non)

Tests : `test_regulation.py::test_zone_demand`,
`test_zone_eco.py::test_cold_zone_asks_for_heat`,
`test_zone_eco.py::test_warm_zone_asks_for_stop`,
`test_zone_eco.py::test_between_thresholds_keeps_decision`,
`test_zone_eco.py::test_first_decision_follows_stove`

### RM-67 — Consigne envoyée au poêle en mode éco

- **Étant donné** la décision de RM-66
- **Quand** elle change
- **Alors** « chauffe » envoie une consigne haute, au-dessus de la sonde du
  poêle : max(consigne + 2 ; sonde + 1,5), au demi-degré, au plus 26 °C (le
  mode dynamique chauffe alors à fond ; si HA disparaît, le poêle finit par
  s'arrêter seul) ; « arrêt » envoie 16 °C, sous la sonde (puissance 1 puis
  Eco stop, environ 25 min plus tard) ; la correction de zone (RM-40 à RM-42)
  ne sert pas en mode éco

Tests : `test_regulation.py::test_eco_stove_setpoint`,
`test_zone_eco.py::test_cold_zone_asks_for_heat`,
`test_zone_eco.py::test_warm_zone_asks_for_stop`,
`test_zone_eco.py::test_high_setpoint_stays_above_probe`

### RM-68 — Décision réévaluée à chaque mesure

- **Étant donné** le mode éco piloté par la zone (RM-66)
- **Quand** un thermomètre ou une porte de la zone change, qu'une lecture du
  poêle arrive, ou qu'une nouvelle consigne est fixée
- **Alors** la décision est réévaluée tout de suite (pas toutes les 15 min) ;
  une consigne n'est écrite que si la décision change, ou si le poêle n'a pas
  la consigne de la décision en cours (« chauffe » avec une consigne qui
  n'est plus au-dessus de sa sonde, « arrêt » avec une consigne au-dessus de
  16 °C)

Tests : `test_zone_eco.py::test_sensor_change_triggers_decision`,
`test_zone_eco.py::test_new_target_triggers_decision`,
`test_zone_eco.py::test_no_write_when_nothing_changes`,
`test_zone_eco.py::test_high_setpoint_stays_above_probe`

### RM-69 — Pas d'allumage inutile

- **Étant donné** le mode éco piloté par la zone et le poêle éteint (pas en
  veille)
- **Quand** un créneau, le thermostat, la reprise du pilotage ou un
  rallumage différé demande la chauffe
- **Alors** le poêle n'est allumé que si la zone a besoin de chauffe (sinon
  il repartirait aussitôt en Eco stop : allumage gaspillé du 07/12 à 01:06) ;
  dès que la zone le demande, il est allumé, délai minimal compris (RM-24)

Tests : `test_zone_eco.py::test_no_ignition_when_zone_warm`,
`test_zone_eco.py::test_delayed_relight_skipped_when_zone_warm`,
`test_zone_eco.py::test_cold_zone_lights_stove_that_is_off`,
`test_zone_eco.py::test_cold_zone_respects_restart_delay`

### RM-70 — Arrêt de secours

- **Étant donné** la décision « arrêt » (RM-66)
- **Quand** le poêle est encore en chauffe 45 min après la décision, ou après
  être reparti seul pendant un « arrêt » (sonde descendue sous 16 °C)
- **Alors** HA l'éteint (commande d'extinction, délai minimal ensuite) et
  l'écrit dans le journal

Tests : `test_zone_eco.py::test_stove_still_burning_is_turned_off`,
`test_zone_eco.py::test_stove_stopping_in_time_is_left_alone`

### RM-71 — Hors du pilotage par la zone

- **Étant donné** le mode éco avec des thermomètres de zone
- **Quand** le pilotage par HA est coupé, le thermostat est sur Arrêt, un
  boost est en cours ou aucun thermomètre n'est disponible
- **Alors** la zone ne décide rien et rien n'est envoyé (le boost garde sa
  consigne, RM-33)

Tests : `test_zone_eco.py::test_nothing_sent_when_not_driving`

### RM-72 — La zone reprend la main après un boost

- **Étant donné** le mode éco piloté par la zone (RM-66) et une consigne
  écrite par autre chose que la zone (boost, mode confort)
- **Quand** la zone reprend le pilotage (fin du boost, retour en éco)
- **Alors** la consigne de la décision en cours est renvoyée si le poêle ne
  l'a pas, même si la zone l'avait déjà envoyée avant (07/12, fins de boost
  de 15:10 et 21:21 : décision « arrêt », consigne restée à 23 °C, poêle
  coupé par l'arrêt de secours 45 min plus tard au lieu de son Eco stop)

Tests : `test_zone_eco.py::test_stop_decision_applied_after_boost`,
`test_zone_eco.py::test_heat_decision_applied_after_comfort`

### RM-73 — Mode de HA rétabli après une relance hors de HA

- **Étant donné** le pilotage par HA actif, aucune alarme et aucun boost, et
  le dernier preset choisi dans HA (Éco ou Confort, par l'utilisateur ou un
  créneau ; conservé au redémarrage de HA)
- **Quand** le poêle repart sans que HA l'ait allumé (panneau, appli : relance
  après un échec d'allumage) et que son mode éco ne correspond pas à ce preset
- **Alors** HA rétablit le preset choisi dans HA et l'inscrit au journal ;
  sans preset connu, il remet l'éco (08/12 : relance au panneau après un A01
  réservoir vide, poêle resté en confort, zone sans effet ; 11/12 : le soir
  en Confort, une relance au panneau ne doit pas remettre l'Eco stop) ; un
  allumage demandé par HA garde le mode choisi dans HA ; pilotage coupé, rien
  n'est envoyé (l'appli MCZ garde la main)

Tests : `test_zone_eco.py::test_external_relight_restores_eco`,
`test_zone_eco.py::test_external_relight_restores_comfort_chosen_in_ha`,
`test_zone_eco.py::test_ha_preset_survives_restart`,
`test_zone_eco.py::test_ha_ignition_keeps_chosen_mode`,
`test_zone_eco.py::test_external_relight_left_alone_when_control_off`

### RM-74 — Passage en Confort : la consigne de la zone est renvoyée

- **Étant donné** des thermomètres de zone, le pilotage par HA actif, le
  thermostat sur Chauffe, aucun boost, et le poêle en éco (la zone a pu
  envoyer 16 °C pour un « arrêt »)
- **Quand** le poêle quitte le mode éco (preset Confort choisi dans HA ou par
  un créneau, appli, panneau), même si une consigne arrive en même temps ou
  est sautée par le planning parce qu'elle n'a pas changé (11/12 : Scheduler
  lance ses actions sans attendre et saute une consigne déjà affichée)
- **Alors** la consigne voulue est renvoyée tout de suite, correction remise
  à zéro, sans attendre la combustion (un poêle en veille à 16 °C ne
  repartirait jamais) ; si le poêle est éteint (pas en veille), il est
  rallumé, délai minimal compris (RM-24) ; boost en cours, pilotage coupé ou
  thermostat sur Arrêt : rien n'est envoyé

Tests : `test_zone_eco.py::test_comfort_resends_zone_target_from_eco_stop`,
`test_zone_eco.py::test_comfort_and_same_target_sent_together`,
`test_zone_eco.py::test_comfort_lights_stove_that_is_off`,
`test_zone_eco.py::test_comfort_respects_restart_delay`,
`test_zone_eco.py::test_boost_keeps_its_setpoint_when_leaving_eco`,
`test_zone_eco.py::test_leaving_eco_sends_nothing_when_not_driving`

## 9. Coupe-circuit « Pilotage par Home Assistant »

### RM-47 — Actif par défaut

- **Étant donné** une nouvelle installation
- **Quand** l'intégration démarre
- **Alors** l'interrupteur est allumé : Home Assistant pilote le poêle

Tests : `test_ha_control.py::test_switch_on_by_default`

### RM-48 — Coupé : aucune commande

- **Étant donné** l'interrupteur coupé
- **Quand** l'utilisateur change la consigne, le mode, le preset ou lance un
  boost
- **Alors** rien n'est envoyé et un message invite à utiliser l'appli MCZ ou à
  réactiver l'interrupteur

Tests : `test_ha_control.py::test_off_blocks_every_user_command`

### RM-49 — Coupé : automatismes à l'arrêt

- **Étant donné** l'interrupteur coupé
- **Quand** un pas de régulation ou un rallumage différé arrive
- **Alors** rien n'est envoyé ; l'état continue d'être lu et affiché

Tests : `test_ha_control.py::test_off_stops_regulation_and_relight`

### RM-50 — Coupé pendant un boost

- **Étant donné** un boost en cours
- **Quand** l'interrupteur est coupé
- **Alors** le boost est oublié sans rien envoyer au poêle, maintenant comme à
  l'heure de fin prévue

Tests : `test_ha_control.py::test_off_cancels_running_boost_without_sending`

### RM-51 — Réactivé : reprise immédiate

- **Étant donné** l'interrupteur coupé et le thermostat sur Chauffe
- **Quand** l'interrupteur est rallumé
- **Alors** la consigne et le preset de Home Assistant sont renvoyés tout de
  suite, et le poêle est rallumé s'il est éteint

Tests : `test_ha_control.py::test_back_on_relights_and_resends_target_immediately`

### RM-52 — Réactivé avec le thermostat sur Arrêt

- **Étant donné** l'interrupteur coupé et le thermostat sur Arrêt
- **Quand** l'interrupteur est rallumé
- **Alors** rien n'est envoyé

Tests : `test_ha_control.py::test_back_on_with_thermostat_off_sends_nothing`

### RM-53 — Réactivé pendant le délai minimal

- **Étant donné** une extinction récente (moins que le délai minimal)
- **Quand** l'interrupteur est rallumé
- **Alors** le rallumage est différé à la fin du délai

Tests : `test_ha_control.py::test_back_on_respects_restart_delay`

### RM-54 — État conservé au redémarrage

- **Étant donné** l'interrupteur coupé
- **Quand** Home Assistant redémarre
- **Alors** il est toujours coupé

Tests : `test_ha_control.py::test_off_state_survives_restart`

### RM-61 — Créneaux pendant la coupure

- **Étant donné** l'interrupteur coupé
- **Quand** un créneau envoie une consigne, puis que l'interrupteur est
  rallumé
- **Alors** le créneau est refusé (la consigne de HA ne bouge pas) et, à la
  reprise, HA renvoie sa consigne d'avant la coupure, même si elle a été
  changée dans l'appli entre-temps ; rejouer le créneau en cours est le rôle
  de l'automatisation de reprise (`examples/automation_resume_schedule.yaml`)

Tests : `test_ha_control.py::test_slot_refused_during_cut_is_not_replayed_by_the_integration`

## 10. Sonde de la télécommande

### RM-55 — Alerte sonde figée ou absente

- **Étant donné** la température de la sonde de la télécommande
- **Quand** le poêle est allumé (allumage ou chauffe) et qu'elle n'a pas varié
  pendant 6 h de fonctionnement, ou qu'elle est absente (valeur 255, à tout
  moment)
- **Alors** le capteur « Problème sonde télécommande » s'allume (piles ?) ; il
  s'éteint dès que la valeur bouge de nouveau ou que le poêle s'éteint ; les
  heures passées poêle éteint ou en veille ne comptent pas (une pièce stable
  la nuit n'est pas une panne)

Tests : `test_init.py::test_remote_probe_alert`,
`test_init.py::test_frozen_probe_alert_only_while_stove_on`

## 11. Journalisation de débogage

### RM-65 — Mode verbeux pour comprendre chaque décision

- **Étant donné** la journalisation de débogage activée sur l'intégration
  (Paramètres → Appareils et services → MCZ Maestro)
- **Quand** l'intégration lit le poêle, lui envoie une commande, fait un pas
  de régulation ou décide d'un rallumage
- **Alors** les logs détaillent : l'échange avec le cloud (connexion, requête,
  trame reçue, accusé ou absence d'accusé), le résumé de chaque lecture (état,
  consigne, éco, dynamique, puissance, sonde, prochaine lecture), chaque pas
  de régulation (zone, consigne voulue, correction avant → après) ou la raison
  pour laquelle il est ignoré, et chaque décision de rallumage (dernière
  extinction, délai minimal) ; le numéro de série et la MAC n'y apparaissent
  jamais

Tests : `test_debug_logs.py::test_transport_traces_a_read_without_identifiers`,
`test_debug_logs.py::test_transport_traces_a_write_and_its_ack`,
`test_debug_logs.py::test_each_read_is_summarised`,
`test_debug_logs.py::test_regulation_step_is_explained`,
`test_debug_logs.py::test_skipped_regulation_says_why`,
`test_debug_logs.py::test_relight_decision_is_explained`
