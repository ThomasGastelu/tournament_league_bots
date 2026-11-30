# CLAUDE.md

Ce fichier guide Claude (et tout contributeur) dans ce dépôt.

## Le projet

`tournament_league_bots` regroupe tous les bots Discord de **tomato_league** pour organiser des tournois Rocket League (préfixe `rl_`) : inscriptions, déroulement des matchs en parties privées, déclaration des scores et classement. Chaque bot est une application Discord séparée (son propre token), dans son propre dossier, avec son venv, ses dépendances, son `.env` et ses tests. Le connecteur Rocket League (`rl_api_pp_connector`) n'est pas un bot Discord : ce sont des scripts indépendants, que `tournament_manager` n'utilise plus. Il n'y a pas de paquet partagé : les bots communiquent **par fichiers**.

| Dossier | Paquet (`python -m …`) | Rôle |
|---|---|---|
| `rl_bot_ppname_creator/` | `bot_inscription_manager` | Inscriptions aux tournois (`/tournoi_rl*`), liste d'attente, confirmations des coéquipiers, ouverture différée (`delay`) et places réservées (`/tournoi_rl_reserve`, `/tournoi_rl_unreserve`). Contient aussi le script `generer_pp_names.py` (noms / mots de passe aléatoires de parties privées), que `tournament_manager` n'utilise plus. |
| `rl_tournament_manager/` | `bot_tournament_manager` | Fait jouer un tournoi inscrit : zones, rounds, MP avec les parties privées, demande des scores aux joueurs (`DELAI_DECLARATION` après le clic « Partie privée créée »), déclarations, classement (`/start_tournament_init id delai_confirmation` crée le salon de discussion et fait valider les participations, obligatoire avant le lancement, `/start_tournament_init_status id` montre qui a validé, `/start_tournament_rl`, `/start_tournament_rl_pp` liste les noms et mots de passe de toutes les parties privées (admins, éphémère), `/start_tournament_modify_pp` change la partie privée d'une zone, `/stop_…`, `/reset_…`, `/set_result_…`, `/edit_player_…`). Qualifications avant le tournoi : `/qualif_init`, `/qualif_start`, `/qualif_groupes`, `/qualif_classement`, `/qualif_matchs`, `/qualif_score`, `/qualif_corriger`, `/qualif_fin`. |
| `rl_bot_mp/` | `bot_mp` | `/mp_all` : envoie un MP à tous les membres du serveur (admins). Indépendant des deux autres. |
| `rl_bot_ticket/` | `bot_ticket` | Tickets de support : `/ticket_panel` publie le panneau « Support » ; le bouton « 🎫 Créer un ticket » ouvre un salon privé (auteur + `ROLES_STAFF`) selon la catégorie choisie. Indépendant des autres, sans fichier `data/`. |
| `rl_api_pp_connector/` | scripts (`python rl_join_bot.py …`) | Connecteur Rocket League : `rl_join_bot.py` rejoint une partie privée en pilotant les menus (pyautogui / pydirectinput, positions calibrées dans `positions.json`, OCR Tesseract facultatif) ; `rl_match_watcher.py` lit le score via la **Stats API** locale (`127.0.0.1:49123`). Utilisé seul : `tournament_manager` ne l'importe plus. |

Dépôt Git : `ThomasGastelu/tournament_league_bots`, branche `main`. L'utilisateur travaille sous **Windows** (PowerShell). Chaque bot a un `README.md` détaillé en français : le lire avant de modifier un bot.

## Liens entre les bots

```
bot_inscription_manager  ──écrit──▶  rl_bot_ppname_creator/data/tournois/<id>.json
                                                   │ (lu, jamais modifié)
bot_tournament_manager   ──lit─────────────────────┘
                         ──écrit────▶ rl_tournament_manager/data/{tournois,pp,archives,salons,qualifs}/
```

- Les chemins sont réglés dans le `.env` de `tournament_manager` (`DOSSIER_INSCRIPTIONS`), relatifs à `rl_tournament_manager/`. Salons : `SALON_ANNONCES`, `LOG_CHANNEL` et `SALON_RESULTATS` (récap de chaque round, ex. `#resultat-match`).
- Changer le format du JSON d'inscription impacte `tournament_manager` : vérifier `stockage.py` et ses tests des deux côtés.
- Une fois lancé, `tournament_manager` a copié titre et équipes : les modifications d'inscription ne s'appliquent plus au tournoi en cours.
- `/reset_tournament_rl` (remise à zéro) efface uniquement les fichiers de `rl_tournament_manager/data/` du tournoi (`Stockage.fichiers_du_tournoi` : état, pp, archives, salon de `/start_tournament_init`) et supprime ses salons de discussion ; il ne touche jamais au JSON d'inscription.

## Stack

- Python 3 (testé jusqu'à 3.14), `discord.py >= 2.6` : commandes slash (`app_commands`, autocomplétion), modals et boutons (`discord.ui`), `DynamicItem` pour des boutons persistants.
- `python-dotenv` pour la configuration, `pytest >= 8` pour les tests.
- Persistance : fichiers JSON (un par tournoi), pas de base de données.
- `rl_api_pp_connector` : `pyautogui`, `pydirectinput`, `pygetwindow`, `pillow`, `pytesseract` (facultatif, nécessite Tesseract-OCR). Windows uniquement, Rocket League en plein écran fenêtré, Stats API activée (`PacketSendRate > 0` dans `DefaultStatsAPI.ini` et `TAStatsAPI.ini`).

## Lancer et tester

Toutes les commandes se lancent **depuis le dossier du bot** (`rl_bot_mp/`, `rl_bot_ticket/`, `rl_bot_ppname_creator/` ou `rl_tournament_manager/`) :

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # puis remplir (au minimum DISCORD_TOKEN et GUILD_ID)
.venv\Scripts\python -m <paquet>          # bot_mp, bot_ticket, bot_inscription_manager ou bot_tournament_manager
.venv\Scripts\python -m pytest
```

Connecteur Rocket League (depuis `rl_api_pp_connector/`, sur le PC où tourne le jeu) :

```powershell
python rl_join_bot.py --calibrate --resolution 1920x1200 --language en              # calibration des boutons (une fois)
python rl_join_bot.py --calibrate --resolution 1920x1200 --language en --steps leave_match,confirm_yes   # recalibrer seulement certaines étapes
python rl_join_bot.py --calibrate-back-to-menu --resolution 1920x1200 --language en # retour au menu si la partie n'existe pas
python rl_join_bot.py --name 111 --password 111 --resolution 1920x1200 --language en
python rl_match_watcher.py --output resultats.jsonl                                 # lecture seule du score, partie rejointe à la main
```

Pour tester un tournoi complet sans jouer : `SIMULATION=1` et `DELAI_DECLARATION=5` dans le `.env` de `tournament_manager` (clics, validations des participations et déclarations automatiques, `AUTO_VALIDATION=0` pour que personne ne valide tout seul, `SIMULATION_PROBA_DESACCORD` pour tester les désaccords ; les vrais MP partent quand même). Scores simulés sans Discord : `.venv\Scripts\python -m bot_tournament_manager.simulation`.

`PP_FORCEE_ZONE_2` (`.env` de `tournament_manager`, **tests uniquement**) impose le nom et le mot de passe de la partie privée de la zone 2 (`nom:mot_de_passe`, ou `nom` seul si les deux sont identiques), par exemple pour tester sur une partie déjà créée. Le bot logge un avertissement à chaque round. À laisser vide pour un vrai tournoi.

## rl_api_pp_connector

- Scripts indépendants : `tournament_manager` ne les utilise plus (le score est déclaré par les joueurs). Les modifier n'impacte aucun bot.
- Format d'un résultat (voir `score.example.json`) : `date`, `match_guid`, `arena`, `overtime`, `winner_team_num` (`0` = Bleu, `1` = Orange, `null`), `teams`, `players` (clés Stats API en anglais : `Name`, `TeamNum`, `Goals`…), `partie`, `statut` (`terminé`, `quitté avant la fin`, `connexion perdue`).
- Fichiers propres à chaque PC, ignorés par Git : `positions.json`, `scores.json` (+ `.tmp`/`.bak`), `resultats.jsonl`, `labels.json`. Ne pas les committer.
- Pas de tests automatisés ici (le code pilote le vrai jeu) : tester le pilotage à la main.
- **Rocket League doit rester au premier plan** pendant tout le pilotage : `focus_game()` ne fait plus rien (gardée vide). Le bot ne change plus de fenêtre tout seul ; si une autre fenêtre passe devant, clics et touches partent ailleurs. `click()` affiche dans la console la fenêtre active et signale si elle change pendant un clic (`[!] la fenêtre active a changé…`), utile pour diagnostiquer. En mode script, après `quit`, il faut recliquer soi-même sur le jeu pendant les 5 s d'attente.
- **Résolution** : les positions de `positions.json` sont liées à la résolution de la calibration (actuellement `1920x1200`). Utiliser la même valeur partout (`--resolution`, `RL_RESOLUTION`, plein écran fenêtré) ; si elle change, recalibrer. `--steps` permet de ne recalibrer que certaines étapes.
- Arrêt d'urgence : souris dans le coin haut-gauche (failsafe pyautogui). Ne jamais lancer ce code pour « essayer » : il prend le contrôle de la souris et du clavier.
- Exception de nommage : les fonctions de ce dossier sont en anglais (`join_private_match`, `follow_match`) avec docstrings et messages en français. Garder le style du fichier modifié.

## Structure commune d'un bot

Les trois bots suivent le même découpage. Respecter cette séparation :

- `main.py` : démarrage (`discord.Client` + `CommandTree`), lecture du `.env`, synchro des commandes (sur `GUILD_ID` si défini), enregistrement des `DynamicItem`, messages d'erreur clairs au lieu de traces (token invalide, intent manquant, bot absent du serveur).
- `commandes.py` : commandes slash, autocomplétions, confirmations, gestionnaire d'erreurs.
- `logique.py` : **règles pures, sans Discord ni réseau**, sur le dictionnaire du tournoi (le contenu du JSON). C'est là qu'on met tout ce qui se teste.
- `stockage.py` : lecture / écriture JSON, un fichier par tournoi, écriture atomique (`.json.tmp` puis `os.replace`), un `asyncio.Lock` par tournoi (`verrou(tournoi_id)`).
- Textes et embeds séparés de la logique (`embeds.py`, `messages.py`).

Spécifique à `bot_ticket` : `tickets.py` (boutons « Créer un ticket », « Problème résolu » (auteur seul) et « Fermer le ticket » en `DynamicItem`, liste des catégories, création / fermeture des salons, `boucle_fermeture_auto` : toutes les 10 min, ferme les tickets où le staff a parlé en dernier depuis `FERMETURE_AUTO_HEURES`, 72 par défaut, relu dans l'historique du salon). Pas de `stockage.py` : l'auteur et la catégorie d'un ticket sont dans le sujet du salon (`ticket:<id>:<catégorie>`). Embeds en bleu `0x5865F2` pour ressembler au modèle du panneau Support.

Spécifique à `bot_inscription_manager` : `inscription.py` (bouton S'inscrire, fiches, boutons Valider / Refuser / Annuler en `DynamicItem` ; chaque minute, `expirer_inscriptions` désinscrit les équipes non confirmées, rend les réservations échues et met l'annonce à jour à l'ouverture des inscriptions).

Spécifique à `bot_tournament_manager` :
- `config.py` : lecture et validation du `.env` (`Config`).
- `deroulement.py` : `GestionnaireTournois`, une tâche asyncio par tournoi ; l'état est relu et réécrit à chaque étape, `reprendre()` relance les tournois au redémarrage. Après le clic « Partie privée créée » (ou `ATTENTE_CLIC_PP_MAX` sans clic), le match attend `DELAI_DECLARATION` (360 s) puis passe `a_valider` et les joueurs reçoivent le bouton « Déclarer le score » ; le départ est noté dans `chrono_declaration` pour reprendre le temps restant après un redémarrage. `Messagerie` abstrait l'envoi (`MessagerieDiscord` en vrai, `FausseMessagerie` en test).
- `simulation.py` : mode `SIMULATION=1` ; `Simulation` « clique » et déclare les scores en passant par `signaler_pp_creee` / `declarer_score` (branchée sur `GestionnaireTournois(simulation=…)`, appelée après les MP du match et après les MP de déclaration).
- `declaration.py` : boutons « ✅ Partie privée créée », « 📝 Déclarer le score » (`DynamicItem`, custom_id = tournoi/round/zone/équipe) et « ✅ Valider ma participation » (`rlconf:<tournoi>:<équipe>`).
- Validation des participations (`/start_tournament_init delai_confirmation`) : MP avec bouton aux inscrits (un joueur suffit par équipe), MP de position à la liste d'attente ; à la fin du délai (`confirmation.fin` dans `data/salons/<id>.json`, tâche relancée par `reprendre()`), les équipes sans validation sont remplacées par la liste d'attente dans l'ordre (`L.terminer_confirmation`) ; les équipes montées reçoivent le même bouton et doivent valider dans un nouveau délai identique, et ainsi de suite jusqu'à ce que plus aucune place ne change de main. `/start_tournament_rl` refuse sans init ou pendant le délai et prend les équipes de `L.equipes_du_lancement`. `/start_tournament_init_status` (lecture seule) affiche `L.bilan_validations` (validées, à valider, perdues, liste d'attente). Dans les tests, `outils.demarrer(g, …)` écrit un init sans validation avant `g.demarrer`.
- `journal.py` : recopie avertissements et erreurs dans `LOG_CHANNEL` (regroupés ; `extra=HORS_JOURNAL` pour ne pas boucler).
- `pp.py` : parties privées `tomato_<round><zone>` (`tomato_11`, `tomato_12`… au round 1, `tomato_21`… au round 2 ; zone sur 2 chiffres à partir de 10 zones ; mot de passe = nom), écrites dans `data/pp/`.
- Qualifications (`/qualif_*`) : `logique_qualifs.py` (alias `Q`, règles pures : 2 groupes au hasard, « chacun contre tous » par la méthode du cercle, exemptée si groupe impair, capitaines qui alternent pour créer la partie, classement recalculé à partir des matchs, départage points → confrontations directes → différence de buts → buts marqués → `tirage` au sort fixé au lancement, 4 qualifiés par groupe, liste d'attente du tournoi 5es puis 6es…), `qualifs.py` (`GestionnaireQualifs`, `interaction.client.qualifs` : validation des participations, rondes automatiques, `DELAI_DECLARATION_QUALIF` (300 s) puis bouton du score aux **deux capitaines** seulement, `reprendre()`), `messages_qualifs.py`, `boutons_qualifs.py` (`rlqconf:`, `rlqpp:`, `rlqscore:`, passés par `messagerie.mp(…, qualif=…)`), `commandes_qualifs.py`. État dans `data/qualifs/<id>.json` (archives : `data/qualifs/archives/`), **jamais effacé par `/reset_tournament_rl`**. Parties privées `tomato_<2 chiffres au hasard>` (mot de passe = nom), gardées dans l'état (pas dans `data/pp/`). Au moins 12 équipes. `/start_tournament_init` après des qualifs terminées : les 8 qualifiés seulement (nouvelle validation), non-qualifiés en liste d'attente, salon des qualifs repris (accès retiré aux éliminés) ; refusé pendant des qualifs en cours.
- Fin de round : `messagerie.resultats()` poste le récap (`M.embeds_resultats_ronde`) dans `SALON_RESULTATS`, sinon dans le salon des annonces.

## Tests

- Tous les tests tournent **sans token ni serveur** : faux objets Discord (`FauxMembre`, `FausseInteraction`…) et, pour `tournament_manager`, les outils de `tests/outils.py` (`tournoi_inscription`, `FausseMessagerie`, `faux_pp`, `attendre_que`).
- Pauses mises à 0 dans les fixtures (ex. `PAUSE_ENTRE_MP`).
- Ne jamais déclencher de vrai envoi de MP ni piloter Rocket League pour tester.
- `rl_api_pp_connector/` n'a pas de tests.
- `rl_bot_ppname_creator/` n'a pas de `pytest.ini` (les deux autres en ont un, avec `testpaths = tests` et le filtre du `DeprecationWarning` de `discord.utils`).

## Règles métier à ne pas casser

- **Inscriptions** : liste d'attente = `equipes_max × 4` ; délai de confirmation `DELAI_CONFIRMATION_MINUTES` (30 par défaut), appliqué aux inscriptions faites après redémarrage ; une place libérée va à la première équipe en attente, prévenue en MP ; baisser `equipes_max` sous le nombre d'inscrits plus les places réservées est refusé.
- **Places réservées** : `places_libres = equipes_max − inscrites − réservations actives` ; seul le capitaine désigné peut utiliser sa réservation, même avant l'ouverture (`ouverture_inscriptions`) ou si le tournoi est complet ; une réservation échue ou annulée fait monter la liste d'attente. Les réservations ne sont pas des équipes : `tournament_manager` ne les voit pas.
- **Tournoi** : une zone par match (`nb_equipes / 2`), zone 1 = basse, dernière = zone haute ⭐ ; gagnant monte, perdant descend ; victoire +1, défaite 0, +3 en zone haute à partir du `golden_round` (ou les points des options `zone_1` à `zone_4`, champ `points_zones`) ; classement : points, victoires, différence de buts, buts marqués, zone jouée au dernier round (la plus haute devant), nom ; option `finals` (obligatoire) : à la fin des rounds, BO3 entre les 2 premiers (`match_finale`, partie `tomato_finale` à créer annoncée dans `LOG_CHANNEL` avec le bouton admin « Partie privée créée » qui envoie la partie en MP aux deux équipes (`GAIN_FINALE`), puis `DELAI_SCORE_FINALE` après le bouton « Entrer le score » (manches 2-0/2-1) ; vainqueur posté dans `SALON_RESULTATS` ; classement par points inchangé ; boutons `rlfinpp:<id>` / `rlfinscore:<id>`).
- Seules les équipes `inscrite` dont tous les joueurs ont confirmé participent.
- Score : `source_resultat` = `declarations` (deux équipes d'accord) ou `admin` (`bot` dans les anciens fichiers, quand l'observateur existait) ; `/set_result_tournament_rl` est toujours prioritaire.
- Statuts JSON : tournoi `en_cours`/`termine`/`arrete`, round `en_cours`/`terminee`, match `en_attente`/`en_cours`/`termine`/`a_valider`/`annule`. Tout changement de format doit rester compatible avec les fichiers existants (ex. les tournois lancés avant `golden_round` gardent +3 dès le round 1).
- `/reset_tournament_rl id_tournoi [garder_salon]` (après confirmation « Oui, tout effacer ») : arrête le tournoi s'il tourne (joueurs prévenus), efface `data/tournois/<id>.json`, `data/pp/<id>_ronde_*.json`, `data/archives/<id>_*.json` et `data/salons/<id>.json` (salon de `/start_tournament_init`), supprime le salon de discussion (sauf `garder_salon: True`) et note la remise à zéro dans `LOG_CHANNEL`. Irréversible ; le tournoi redevient proposé à `/start_tournament_rl`. Pour garder les résultats, c'est `/stop_tournament_rl`.
- **Qualifs** : victoire 1, défaite 0 ; 4 premiers de chaque groupe qualifiés (8 équipes) ; minimum 12 équipes ; la ronde suivante part toute seule quand tous les scores sont validés (pas de commande « ronde suivante ») ; `/qualif_fin` arrête sans qualifiés ; l'ordre de départage est documenté dans le README de `tournament_manager` (le garder à jour).
- Tout doit survivre à un redémarrage : état dans le JSON, boutons en `DynamicItem`.
- Limites Discord : 2000 caractères par message, 4096 par description d'embed, édition d'une interaction impossible après 15 min (repli en MP), ~1 MP/seconde pour `/mp_all`.

## Conventions

- Fins de ligne : plusieurs fichiers sont commités en CRLF mais modifiés en LF, donc `git diff` les montre entièrement changés. Utiliser `git diff -w` pour voir les vrais changements, et ne pas changer les fins de ligne d'un fichier sans raison.
- **Tout en français** (sauf les noms de fonctions de `rl_api_pp_connector`, voir plus haut) : modules, fonctions, variables, classes (`envoyer_a_tous`, `GestionnaireTournois`, `ronde`, `equipe_a`), clés JSON, docstrings, commentaires, logs et textes affichés. Garder cette convention.
- Docstring de module qui explique le rôle du fichier.
- Textes Discord : tutoiement, phrases courtes, emoji en tête (✅ ❌ ⏳ 📨 📝 🔒 ⚠️ 👀 ⭐ 🌟), pluriels gérés. Réponses aux admins en éphémère.
- « Admins » = permission **Gérer le serveur** (`@app_commands.default_permissions(manage_guild=True)`).
- `from __future__ import annotations` et annotations de type sur les signatures. `logique` souvent importé sous l'alias `L`.
- Couleur des embeds : orange `0xE67E22`, commune aux bots (sauf `bot_ticket`, en bleu `0x5865F2`).
- Erreurs : attraper `discord.Forbidden` / `discord.HTTPException` au plus près, logger, et toujours donner un message compréhensible (jamais une trace). Une erreur sur un joueur ou une zone ne doit pas arrêter les autres.
- Quand une permission Discord manque, dire quoi cocher et où.
- Tests nommés en français, décrivant le comportement (`test_annuler_n_envoie_rien`). Chaque nouveau comportement s'accompagne d'un test.
- Mettre à jour le `README.md` du bot concerné (commandes, réglages, format JSON) à chaque changement visible.

## Nouveau bot

Reprendre la structure existante : dossier `rl_<nom>/` avec un paquet lancé par `python -m <paquet>`, `requirements.txt`, `.env.example` commenté, `.gitignore` (`.env`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `data/`), `pytest.ini`, `tests/`, `README.md`. Une nouvelle application Discord par bot (deux bots avec le même token écraseraient leurs commandes).

## Sécurité

- Ne jamais lire, afficher ni committer un `.env`, un token Discord ou le contenu de `data/` (ignorés par Git).
- `rl_api_pp_connector` automatise clavier et souris dans Rocket League (zone grise des CGU) : le README conseille un compte secondaire.
- `LOG_CHANNEL` et les fichiers `data/pp/` contiennent les mots de passe des parties : ne pas les exposer dans un salon public.
