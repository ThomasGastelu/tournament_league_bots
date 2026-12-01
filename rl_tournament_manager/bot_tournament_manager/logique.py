"""Règles du tournoi : tirage, rotation des zones, points, classement.

Ce module ne dépend pas de Discord : il travaille sur le dictionnaire
« état » d'un tournoi (le contenu de data/tournois/<id>.json), ce qui
permet de le tester.

Zones : il y a une zone par match (nb_equipes / 2). La zone 1 est la plus
basse, la dernière (nb_zones) est la zone haute ⭐.
  - le gagnant d'une zone monte d'une zone (le gagnant de la zone haute y reste) ;
  - le perdant descend d'une zone (le perdant de la zone 1 y reste).
Points : victoire +1, défaite 0. À partir du « golden round » (choisi au lancement, 1 par défaut),
la victoire en zone haute rapporte +3. Les options zone_1 à zone_4 du lancement remplacent ce gain
pour leur zone, à partir du golden round (champ `points_zones`).
Classement : points, victoires, différence de buts, buts marqués, puis zone jouée au dernier round
(la plus haute passe devant), puis nom.
Finale (option `finals`) : quand tous les rounds sont finis, BO3 entre les 2 premiers du classement,
noté dans `match_finale`. Un admin clique « Partie privée créée » dans LOG_CHANNEL (les joueurs reçoivent
la partie en MP), puis entre le score (manches gagnées : 2-0, 2-1, 1-2 ou 0-2) ; le classement ne change pas.
"""

from __future__ import annotations

import random
from collections.abc import Iterator

# Statuts du tournoi
EN_COURS = "en_cours"
TERMINE = "termine"
ARRETE = "arrete"

# Statuts d'une ronde
RONDE_EN_COURS = "en_cours"
RONDE_TERMINEE = "terminee"

# Statuts d'un match
MATCH_EN_ATTENTE = "en_attente"   # pas encore commencé
MATCH_EN_COURS = "en_cours"       # MP envoyés, le match se joue
MATCH_TERMINE = "termine"         # vainqueur connu, points donnés
MATCH_A_VALIDER = "a_valider"     # score à déclarer par les équipes (ou à fixer par un admin)
MATCH_ANNULE = "annule"           # tournoi arrêté avant la fin du match
MATCHS_A_JOUER = (MATCH_EN_ATTENTE, MATCH_EN_COURS)

POINTS_VICTOIRE_ZONE_HAUTE = 3
POINTS_VICTOIRE = 1
POINTS_DEFAITE = 0
ZONES_PERSONNALISABLES = 4   # options zone_1 à zone_4 de /start_tournament_rl
POINTS_ZONE_MAX = 20

# Statuts du fichier d'inscription (rl_bot_ppname_creator)
INSCRITE = "inscrite"
LISTE_ATTENTE = "liste_attente"
CONFIRME = "confirme"

# Raison affichée pour un match dont les équipes doivent déclarer le score
RAISON_DECLARATION = "score à déclarer par les équipes"

# Qui a donné le score d'un match terminé
SOURCE_BOT = "bot"                    # ancien observateur (tournois lancés avant sa suppression)
SOURCE_DECLARATIONS = "declarations"  # les deux équipes ont déclaré le même score
SOURCE_ADMIN = "admin"                # /set_result_tournament_rl

# Résultat d'une déclaration de score
DECLARATION_EN_ATTENTE = "en_attente"    # l'autre équipe n'a pas encore déclaré
DECLARATION_VALIDEE = "validee"          # les deux équipes sont d'accord : match terminé
DECLARATION_DESACCORD = "desaccord"      # les deux équipes ne déclarent pas le même score


class ErreurTournoi(Exception):
    """Erreur dont le message peut être montré tel quel à l'admin."""


# --------------------------------------------------------------------------- #
# Lancement
# --------------------------------------------------------------------------- #

def equipes_participantes(tournoi: dict, *, pair: bool = True) -> list[dict]:
    """Équipes inscrites du fichier d'inscription, après vérification.

    `pair=False` (/start_tournament_init) : un nombre impair est accepté, l'admin pourra compléter
    avec /start_tournament_add_team avant le lancement."""
    equipes = sorted((e for e in tournoi.get("equipes", []) if e.get("statut") == INSCRITE),
                     key=lambda e: e["id"])
    if len(equipes) < 2:
        raise ErreurTournoi(
            f"Il faut au moins 2 équipes inscrites pour lancer le tournoi (il y en a {len(equipes)}).")
    if pair and len(equipes) % 2:
        raise ErreurTournoi(f"Le nombre d'équipes inscrites doit être pair (il y en a {len(equipes)}).")
    incompletes = [e["nom"] for e in equipes
                   if not e.get("joueurs") or any(j.get("statut") != CONFIRME for j in e["joueurs"])]
    if incompletes:
        raise ErreurTournoi("Ces équipes ont des joueurs qui n'ont pas encore confirmé : "
                            + ", ".join(f"**{nom}**" for nom in incompletes) + ".")
    return equipes


def nouvel_etat(tournoi: dict, equipes: list[dict], *, nombre_de_rondes: int,
                lance_par: str, maintenant: str, golden_round: int = 1,
                points_zones: dict[int, int] | None = None, finale: bool = False) -> dict:
    """`points_zones` : {zone: points d'une victoire dans cette zone à partir du golden round}.
    Les zones absentes gardent le barème normal (+3 en zone haute, +1 ailleurs)."""
    if nombre_de_rondes < 1:
        raise ErreurTournoi("Il faut au moins 1 match par équipe.")
    if not 1 <= golden_round <= nombre_de_rondes:
        raise ErreurTournoi(f"Le golden round doit être entre 1 et {nombre_de_rondes} "
                            f"(le nombre de matchs), pas {golden_round}.")
    points_zones = verifier_points_zones(points_zones, len(equipes) // 2)
    return {
        "tournoi_id": tournoi["id"],
        "titre": tournoi["titre"],
        "serveur_id": tournoi["serveur_id"],
        "salon_id": tournoi["salon_id"],
        "salon_discussion_id": None,  # salon texte créé par /start_tournament_init (joueurs + admins)
        "joueurs_par_equipe": tournoi.get("joueurs_par_equipe"),
        "statut": EN_COURS,
        "nombre_de_rondes": nombre_de_rondes,
        "golden_round": golden_round,  # à partir de ce round, la victoire en zone haute rapporte +3
        "points_zones": points_zones,  # {"<zone>": points} à partir du golden round (options zone_1 à zone_4)
        "finale": bool(finale),  # option finals : BO3 entre les 2 premiers à la fin des rounds
        "match_finale": None,    # rempli à la fin des rounds si finale (voir preparer_finale)
        "nb_zones": len(equipes) // 2,
        "lance_par": lance_par,
        "lance_le": maintenant,
        "termine_le": None,
        "arrete_par": None,
        "arrete_le": None,
        "equipes": {str(e["id"]): _nouvelle_equipe(e) for e in equipes},
        "rondes": [],
        "modifications": [],  # /edit_player_tournament_rl : qui a changé quoi, et quand
    }


def equipes_en_attente(tournoi: dict) -> list[dict]:
    """Liste d'attente du fichier d'inscription, dans l'ordre (la première monte en premier).
    Seules les équipes dont tous les joueurs ont confirmé peuvent prendre une place."""
    return sorted((e for e in tournoi.get("equipes", []) if e.get("statut") == LISTE_ATTENTE and e.get("joueurs")
                   and all(j.get("statut") == CONFIRME for j in e["joueurs"])), key=lambda e: e["id"])


def etat_init(tournoi: dict, equipes: list[dict], *, par: str, maintenant: str,
              attente: list[dict] | None = None, delai_confirmation: float = 0, fin_confirmation: str | None = None) -> dict:
    """/start_tournament_init : de quoi créer le salon de discussion avant le lancement du tournoi.

    Avec `delai_confirmation` (minutes) : les équipes ont jusqu'à `fin_confirmation` pour valider leur
    participation ; ensuite celles qui n'ont pas validé perdent leur place, prise par la liste d'attente."""
    init = {
        "tournoi_id": tournoi["id"],
        "titre": tournoi["titre"],
        "serveur_id": tournoi["serveur_id"],
        "salon_id": tournoi["salon_id"],
        "salon_discussion_id": None,
        "lance_par": par,  # l'admin qui a ouvert le salon y a accès
        "init_le": maintenant,
        "equipes": {str(e["id"]): _nouvelle_equipe(e) for e in equipes},
    }
    if delai_confirmation > 0:
        init["confirmation"] = {
            "delai_minutes": delai_confirmation,
            "fin": fin_confirmation or maintenant,
            "terminee": False,
            "validees": {},  # id d'équipe → {"par": joueur, "le": horodatage}
            "attente": [_nouvelle_equipe(e) for e in attente or []],  # dans l'ordre de la liste d'attente
            "perdues": [],   # équipes qui n'ont pas validé à temps
            "promues": [],   # équipes de la liste d'attente qui ont pris leur place
        }
    return init


def confirmation_en_cours(init: dict | None) -> bool:
    return bool(init and init.get("confirmation") and not init["confirmation"]["terminee"])


def toutes_validees(init: dict) -> bool:
    return set(init["equipes"]) <= set(init["confirmation"]["validees"])


def valider_participation(init: dict, equipe_id: int, joueur_id: str, *, maintenant: str) -> bool:
    """Bouton « Valider ma participation ». Un joueur suffit pour toute l'équipe.
    Renvoie False si l'équipe avait déjà validé."""
    confirmation = init.get("confirmation")
    cle = str(equipe_id)
    if not confirmation:
        raise ErreurTournoi("Il n'y a pas de participation à valider pour ce tournoi.")
    if int(equipe_id) in confirmation["perdues"]:
        raise ErreurTournoi("Le délai est passé : ton équipe a perdu sa place.")
    if cle not in init["equipes"]:
        raise ErreurTournoi("Ton équipe ne fait pas partie des équipes de ce tournoi.")
    if not any(j["id"] == str(joueur_id) for j in init["equipes"][cle]["joueurs"]):
        raise ErreurTournoi(f"Seuls les joueurs de **{init['equipes'][cle]['nom']}** peuvent valider.")
    if cle in confirmation["validees"]:
        return False
    if confirmation["terminee"]:
        raise ErreurTournoi("Le délai de validation est passé.")
    confirmation["validees"][cle] = {"par": str(joueur_id), "le": maintenant}
    return True


def terminer_confirmation(init: dict, *, fin_suivante: str | None = None) -> tuple[list[dict], list[dict]]:
    """Fin du délai : les équipes qui n'ont pas validé perdent leur place, les premières équipes de la
    liste d'attente la prennent (dans l'ordre). Renvoie (équipes perdues, équipes promues).

    Les équipes promues doivent valider à leur tour avant `fin_suivante` (même délai) : la validation
    continue tant que des équipes montent, et se termine quand aucune place ne change de main."""
    confirmation = init["confirmation"]
    if confirmation["terminee"]:
        return [], []
    perdues = [e for cle, e in sorted(init["equipes"].items(), key=lambda c: int(c[0]))
               if cle not in confirmation["validees"]]
    for equipe in perdues:
        del init["equipes"][str(equipe["id"])]
    promues = confirmation["attente"][:len(perdues)]
    confirmation["attente"] = confirmation["attente"][len(perdues):]
    for equipe in promues:
        init["equipes"][str(equipe["id"])] = equipe
    confirmation["perdues"] += [e["id"] for e in perdues]
    confirmation["promues"] += [e["id"] for e in promues]
    if promues and fin_suivante:
        confirmation["fin"] = fin_suivante
    else:
        confirmation["terminee"] = True
    return perdues, promues


def equipes_du_lancement(tournoi: dict, init: dict) -> list[dict]:
    """Équipes que /start_tournament_rl fait jouer. Après une confirmation : celles qui ont validé
    (montées de la liste d'attente comprises), avec les joueurs à jour du fichier d'inscription.
    Sans confirmation : les équipes inscrites du fichier d'inscription.
    Les équipes ajoutées par /start_tournament_add_team (`ajoutees`) ne sont pas dans le fichier
    d'inscription : elles viennent du fichier de /start_tournament_init."""
    ajoutees = ids_ajoutees(init)
    if not init.get("confirmation") and not ajoutees:
        return equipes_participantes(tournoi)
    ids = {int(cle) for cle in init["equipes"]}
    equipes = sorted([e for e in tournoi.get("equipes", []) if e["id"] in ids and e["id"] not in ajoutees]
                     + [init["equipes"][str(i)] for i in sorted(ajoutees) if str(i) in init["equipes"]],
                     key=lambda e: e["id"])
    if len(equipes) < 2:
        raise ErreurTournoi(f"Il faut au moins 2 équipes pour lancer le tournoi : seules {len(equipes)} ont "
                            "validé leur participation.")
    if len(equipes) % 2:
        raise ErreurTournoi(f"Le nombre d'équipes doit être pair : {len(equipes)} équipes ont validé leur "
                            "participation, et la liste d'attente est vide. "
                            f"Ajoute une équipe avec `/start_tournament_add_team id_tournoi:{init['tournoi_id']}`, "
                            "ou remets le tournoi à zéro avec `/reset_tournament_rl` puis relance "
                            "`/start_tournament_init`.")
    incompletes = [e["nom"] for e in equipes if e["id"] not in ajoutees and
                   (not e.get("joueurs") or any(j.get("statut") != CONFIRME for j in e["joueurs"]))]
    if incompletes:
        raise ErreurTournoi("Ces équipes ont des joueurs qui n'ont pas encore confirmé : "
                            + ", ".join(f"**{nom}**" for nom in incompletes) + ".")
    return equipes


def bilan_validations(init: dict, tournoi: dict | None = None) -> dict:
    """/start_tournament_init_status : où en est la validation des participations.

    Chaque équipe est dans une seule liste : `validees` (avec `validee_par` et `validee_le`), `a_valider`,
    `perdues` (pas validé à temps) et `attente` (liste d'attente restante, dans l'ordre). `promues` donne les
    ids des équipes montées de la liste d'attente. Les équipes perdues ne sont plus dans le fichier de
    /start_tournament_init : leurs joueurs viennent du fichier d'inscription `tournoi` s'il est fourni."""
    confirmation = init.get("confirmation") or {}
    infos = confirmation.get("validees", {})
    validees, a_valider = [], []
    for cle, equipe in sorted(init["equipes"].items(), key=lambda c: int(c[0])):
        if cle in infos:
            validees.append({**equipe, "validee_par": infos[cle]["par"], "validee_le": infos[cle]["le"]})
        else:
            a_valider.append(equipe)
    inscrites = {e["id"]: e for e in (tournoi or {}).get("equipes", [])}
    perdues = []
    for equipe_id in confirmation.get("perdues", []):
        equipe = inscrites.get(equipe_id)
        perdues.append(_nouvelle_equipe(equipe) if equipe and equipe.get("joueurs") else
                       {"id": equipe_id, "nom": f"Équipe #{equipe_id}", "capitaine_id": None, "joueurs": []})
    return {
        "avec_validation": bool(confirmation),
        "en_cours": confirmation_en_cours(init),
        "validees": validees,
        "a_valider": a_valider,
        "perdues": perdues,
        "attente": list(confirmation.get("attente", [])),
        "promues": list(confirmation.get("promues", [])),
    }


def ids_ajoutees(init: dict) -> set[int]:
    """Équipes ajoutées par un admin avec /start_tournament_add_team."""
    return {int(a["id"]) for a in init.get("ajoutees", [])}


def ajouter_equipe(init: dict, tournoi: dict, *, nom: str, joueurs: list[tuple[str, str]], par: str,
                   maintenant: str) -> dict:
    """/start_tournament_add_team : ajoute une équipe pour compléter un tournoi au nombre d'équipes impair
    (ex. 7 équipes), entre /start_tournament_init et le lancement.

    `joueurs` = [(ID Discord, pseudo)], le premier est le capitaine. L'équipe reçoit un nouvel ID (aucune équipe
    du fichier d'inscription ne l'a), compte comme ayant validé sa participation, et est notée dans `ajoutees`.
    Le fichier d'inscription n'est pas modifié. Renvoie l'équipe ajoutée. Rien n'est modifié si c'est refusé."""
    nb = len(init["equipes"])
    if nb % 2 == 0:
        raise ErreurTournoi(f"Il y a déjà {nb} équipes (nombre pair) : pas besoin d'en ajouter une. Cette commande "
                            "complète un tournoi qui a un nombre impair d'équipes (par exemple 7).")
    nom = _texte(nom, "Nom d'équipe", LONGUEUR_MAX_NOM_EQUIPE)
    if not nom:
        raise ErreurTournoi("Le nom de l'équipe ne peut pas être vide.")
    if any(e["nom"].casefold() == nom.casefold() for e in init["equipes"].values()):
        raise ErreurTournoi(f"Une équipe s'appelle déjà **{nom}**.")
    ids = [str(j[0]) for j in joueurs]
    if not ids:
        raise ErreurTournoi("Il faut au moins un joueur (le capitaine).")
    if len(set(ids)) != len(ids):
        raise ErreurTournoi("Le même membre est choisi deux fois.")
    taille = tournoi.get("joueurs_par_equipe")
    if isinstance(taille, int) and taille > 0 and len(ids) != taille:
        raise ErreurTournoi(f"Ce tournoi se joue à **{taille}** joueur{'s' if taille > 1 else ''} par équipe : "
                            f"tu en as choisi {len(ids)}.")
    confirmation = init.get("confirmation") or {}
    occupes = {j["id"]: e["nom"] for e in list(init["equipes"].values()) + list(confirmation.get("attente", []))
               for j in e["joueurs"]}
    deja = [(i, occupes[i]) for i in ids if i in occupes]
    if deja:
        raise ErreurTournoi("Déjà dans une équipe du tournoi (ou de la liste d'attente) : "
                            + ", ".join(f"<@{i}> (**{n}**)" for i, n in deja) + ".")
    connus = ([e["id"] for e in tournoi.get("equipes", [])] + [int(c) for c in init["equipes"]]
              + [e["id"] for e in confirmation.get("attente", [])] + list(confirmation.get("perdues", []))
              + [a["id"] for a in init.get("ajoutees", [])])
    equipe_id = max(connus, default=0) + 1
    equipe = _nouvelle_equipe({
        "id": equipe_id, "nom": nom, "capitaine_id": ids[0],
        "joueurs": [{"id": str(i), "pseudo": str(pseudo), "pseudo_jeu": None} for i, pseudo in joueurs],
    })
    init["equipes"][str(equipe_id)] = equipe
    init.setdefault("ajoutees", []).append({"id": equipe_id, "par": par, "le": maintenant})
    if confirmation:
        confirmation["validees"][str(equipe_id)] = {"par": par, "le": maintenant}
    return equipe


LONGUEUR_MAX_PP = 32


def modifier_pp(match: dict, nom: str, mot_de_passe: str | None) -> dict:
    """/start_tournament_modify_pp : nouveau nom (et mot de passe, = nom s'il est vide) de la partie privée.
    Renvoie l'ancienne partie."""
    if match["statut"] not in MATCHS_A_JOUER:
        raise ErreurTournoi("Ce match n'est plus en cours : sa partie privée ne peut plus être changée.")
    nom = (nom or "").strip()
    mot_de_passe = (mot_de_passe or "").strip() or nom
    if not nom:
        raise ErreurTournoi("Le nom de la partie privée ne peut pas être vide.")
    if len(nom) > LONGUEUR_MAX_PP or len(mot_de_passe) > LONGUEUR_MAX_PP:
        raise ErreurTournoi(f"Nom et mot de passe : {LONGUEUR_MAX_PP} caractères maximum.")
    ancienne = dict(match["pp"])
    match["pp"] = {"nom": nom, "mot_de_passe": mot_de_passe}
    return ancienne


def _nouvelle_equipe(equipe: dict) -> dict:
    return {
        "id": equipe["id"],
        "nom": equipe["nom"],
        "capitaine_id": equipe["capitaine_id"],
        "joueurs": [{"id": j["id"], "pseudo": j["pseudo"], "pseudo_jeu": j.get("pseudo_jeu")}
                    for j in equipe["joueurs"]],
        "zone_actuelle": None,
        "points": 0,
        "matchs_joues": 0,
        "victoires": 0,
        "defaites": 0,
        "buts_pour": 0,
        "buts_contre": 0,
        "historique": [],
    }


# --------------------------------------------------------------------------- #
# Rondes et zones
# --------------------------------------------------------------------------- #

def premier_tirage(equipe_ids: list[int], rng: random.Random) -> list[tuple[int, int]]:
    """Tirage aléatoire du round 1. Élément i = match de la zone i + 1."""
    ids = list(equipe_ids)
    rng.shuffle(ids)
    return [(ids[i], ids[i + 1]) for i in range(0, len(ids), 2)]


def affectations_suivantes(ronde: dict, nb_zones: int) -> list[tuple[int, int]]:
    """Qui joue dans quelle zone au round suivant.

    Zone 1      : perdant zone 1  vs perdant zone 2
    Zone z      : gagnant zone z-1 vs perdant zone z+1
    Zone haute  : gagnant zone haute-1 vs gagnant zone haute
    La première équipe de chaque paire est l'« équipe A » (son capitaine crée la partie).
    """
    matchs = {m["zone"]: m for m in ronde["matchs"]}
    if sorted(matchs) != list(range(1, nb_zones + 1)) or any(
            m["statut"] != MATCH_TERMINE for m in matchs.values()):
        raise ErreurTournoi("Le round précédent n'est pas terminé.")
    gagnant = {z: m["vainqueur"] for z, m in matchs.items()}
    perdant = {z: adversaire(m, m["vainqueur"]) for z, m in matchs.items()}

    affectations = []
    for zone in range(1, nb_zones + 1):
        venant_du_bas = gagnant[zone - 1] if zone > 1 else perdant[1]
        venant_du_haut = perdant[zone + 1] if zone < nb_zones else gagnant[nb_zones]
        affectations.append((venant_du_bas, venant_du_haut))
    return affectations


def nouvelle_ronde(etat: dict, affectations: list[tuple[int, int]], parties: list[dict],
                   *, fichier_pp: str, maintenant: str) -> dict:
    """Ajoute une ronde à l'état. `parties` = liste de generer_pp_names.py (match 1 → zone 1…)."""
    if len(affectations) != etat["nb_zones"] or len(parties) != len(affectations):
        raise ErreurTournoi("Le nombre de parties privées ne correspond pas au nombre de zones.")
    matchs = []
    for zone, ((equipe_a, equipe_b), partie) in enumerate(zip(affectations, parties), start=1):
        matchs.append(_nouveau_match(zone, equipe_a, equipe_b, partie))
        etat["equipes"][str(equipe_a)]["zone_actuelle"] = zone
        etat["equipes"][str(equipe_b)]["zone_actuelle"] = zone
    ronde = {
        "numero": len(etat["rondes"]) + 1,
        "statut": RONDE_EN_COURS,
        "fichier_pp": fichier_pp,
        "debut": maintenant,
        "fin": None,
        "matchs": matchs,
    }
    etat["rondes"].append(ronde)
    return ronde


def _nouveau_match(zone: int, equipe_a: int, equipe_b: int, partie: dict) -> dict:
    return {
        "zone": zone,
        "pp": {"nom": partie["nom"], "mot_de_passe": partie["mot_de_passe"]},
        "equipe_a": equipe_a,          # son capitaine crée la partie ; consigne : Bleu
        "equipe_b": equipe_b,          # consigne : Orange
        "statut": MATCH_EN_ATTENTE,
        "debut": None,
        "fin": None,
        "score": None,                 # {"equipe_a": 3, "equipe_b": 1}
        "vainqueur": None,             # id de l'équipe gagnante
        "points_attribues": 0,
        "raison_a_valider": None,
        "valide_par": None,            # id Discord de l'admin si validé à la main
        "source_resultat": None,       # "bot", "declarations" ou "admin"
        "declarations": {},            # {"<id équipe>": {"pour", "contre", "par", "le"}}
        "pp_creee_le": None,           # quand le capitaine a cliqué sur « Partie privée créée »
        "pp_creee_par": None,
        "chrono_declaration": None,    # départ du délai avant la demande de score (clic, ou fin de l'attente)
    }


def terminer_ronde(ronde: dict, maintenant: str) -> None:
    ronde["statut"] = RONDE_TERMINEE
    ronde["fin"] = maintenant


# --------------------------------------------------------------------------- #
# Lecture
# --------------------------------------------------------------------------- #

def ronde_actuelle(etat: dict) -> dict | None:
    return etat["rondes"][-1] if etat["rondes"] else None


def trouver_ronde(etat: dict, numero: int) -> dict:
    for ronde in etat["rondes"]:
        if ronde["numero"] == numero:
            return ronde
    raise ErreurTournoi(f"Round {numero} introuvable.")


def trouver_match(ronde: dict, zone: int) -> dict:
    for match in ronde["matchs"]:
        if match["zone"] == zone:
            return match
    raise ErreurTournoi(f"Il n'y a pas de zone {zone} dans ce tournoi.")


def equipe(etat: dict, equipe_id: int) -> dict:
    return etat["equipes"][str(equipe_id)]


def adversaire(match: dict, equipe_id: int) -> int:
    return match["equipe_b"] if equipe_id == match["equipe_a"] else match["equipe_a"]


def est_zone_haute(etat: dict, zone: int) -> bool:
    return zone == etat["nb_zones"]


def golden_round(etat: dict) -> int:
    """Round à partir duquel la victoire en zone haute rapporte +3.
    1 pour les tournois lancés avant cette option : ils gardent le +3 dès le round 1."""
    return etat.get("golden_round") or 1


def bonus_zone_haute(etat: dict, numero_ronde: int) -> bool:
    """True si, à ce round, la victoire en zone haute rapporte +3."""
    return numero_ronde >= golden_round(etat)


def verifier_points_zones(points_zones: dict[int, int] | None, nb_zones: int) -> dict[str, int]:
    """Valide les options zone_1 à zone_4 et les met au format JSON ({"<zone>": points}).
    Refuse une zone que le tournoi n'a pas (ex. zone_4 avec 6 équipes, donc 3 zones)."""
    resultat = {}
    for zone, points in sorted((points_zones or {}).items()):
        if points is None:
            continue
        if not 1 <= zone <= ZONES_PERSONNALISABLES:
            raise ErreurTournoi(f"Seules les zones 1 à {ZONES_PERSONNALISABLES} peuvent avoir des points choisis.")
        if zone > nb_zones:
            raise ErreurTournoi(f"`zone_{zone}` est rempli, mais ce tournoi n'a que {nb_zones} zone"
                                f"{'s' if nb_zones > 1 else ''} ({nb_zones * 2} équipes). "
                                f"Enlève `zone_{zone}` et relance.")
        if not 0 <= points <= POINTS_ZONE_MAX:
            raise ErreurTournoi(f"Les points de `zone_{zone}` doivent être entre 0 et {POINTS_ZONE_MAX}, pas {points}.")
        resultat[str(zone)] = points
    return resultat


def points_zone_golden(etat: dict, zone: int) -> int:
    """Points d'une victoire dans `zone` à partir du golden round : l'option zone_N si elle a été donnée,
    sinon +3 en zone haute et +1 ailleurs. Les anciens tournois (sans `points_zones`) gardent ce barème."""
    choisis = (etat.get("points_zones") or {}).get(str(zone))
    if choisis is not None:
        return choisis
    return POINTS_VICTOIRE_ZONE_HAUTE if est_zone_haute(etat, zone) else POINTS_VICTOIRE


def a_points_zones(etat: dict) -> bool:
    """True si des points ont été choisis par zone au lancement (options zone_1 à zone_4)."""
    return bool(etat.get("points_zones"))


def points_victoire(etat: dict, zone: int, numero_ronde: int) -> int:
    """+1 avant le golden round ; ensuite les points de la zone (+3 en zone haute et +1 ailleurs par défaut)."""
    if bonus_zone_haute(etat, numero_ronde):
        return points_zone_golden(etat, zone)
    return POINTS_VICTOIRE


def zone_suivante(zone: int, nb_zones: int, a_gagne: bool) -> int:
    return min(zone + 1, nb_zones) if a_gagne else max(zone - 1, 1)


def ronde_complete(ronde: dict) -> bool:
    return all(m["statut"] == MATCH_TERMINE for m in ronde["matchs"])


def zone_dernier_round(e: dict) -> int:
    """Zone où l'équipe a joué son dernier match (0 si elle n'a pas encore joué)."""
    return e["historique"][-1]["zone"] if e.get("historique") else 0


def classement(etat: dict) -> list[dict]:
    """Points, puis victoires, puis différence de buts, puis buts marqués, puis zone jouée au dernier
    round (la plus haute passe devant), puis nom."""
    def cle(e: dict):
        return (-e["points"], -e["victoires"], -(e["buts_pour"] - e["buts_contre"]),
                -e["buts_pour"], -zone_dernier_round(e), e["nom"].casefold())
    return sorted(etat["equipes"].values(), key=cle)


def a_une_finale(etat: dict) -> bool:
    """True si le tournoi a été lancé avec `finals: True` (les anciens tournois n'en ont pas)."""
    return bool(etat.get("finale"))


def preparer_finale(etat: dict, partie: dict, maintenant: str, gain: str = "") -> dict | None:
    """À la fin des rounds : note la finale (BO3 entre les 2 premiers du classement) dans `match_finale`.
    `partie` = {"nom", "mot_de_passe"}, `gain` = texte du gain (GAIN_FINALE, ex. « 10 € »).
    Renvoie None sans finale ou si elle est déjà notée."""
    if not a_une_finale(etat) or etat.get("match_finale") or len(etat["equipes"]) < 2:
        return None
    premier, second = classement(etat)[:2]
    etat["match_finale"] = {
        "format": "bo3",
        "equipe_a": premier["id"],
        "equipe_b": second["id"],
        "pp": {"nom": partie["nom"], "mot_de_passe": partie["mot_de_passe"]},
        "cree_le": maintenant,
        "gain": gain,
        "pp_creee_le": None,      # clic « Partie privée créée » dans LOG_CHANNEL
        "pp_creee_par": None,
        "score_demande_le": None,  # bouton « Entrer le score » posté dans LOG_CHANNEL
        "score": None,             # {"equipe_a": manches, "equipe_b": manches}
        "vainqueur": None,
        "score_le": None,
        "score_par": None,
    }
    return etat["match_finale"]


SCORES_BO3 = {(2, 0), (2, 1), (1, 2), (0, 2)}


def finale(etat: dict) -> dict:
    """La finale notée, sinon ErreurTournoi."""
    match = etat.get("match_finale")
    if not match:
        raise ErreurTournoi("Ce tournoi n'a pas de finale.")
    return match


def signaler_pp_finale(etat: dict, *, par: str, maintenant: str) -> dict:
    """Clic « Partie privée créée » de la finale. Refusé s'il a déjà eu lieu (les MP ne repartent pas)."""
    match = finale(etat)
    if match.get("pp_creee_le"):
        raise ErreurTournoi("La partie privée de la finale est déjà signalée : les joueurs ont reçu leur MP.")
    match["pp_creee_le"] = maintenant
    match["pp_creee_par"] = par
    return match


def ouvrir_score_finale(etat: dict, maintenant: str) -> bool:
    """Note que le bouton « Entrer le score » est posté. False s'il l'est déjà (ou si le score est connu)."""
    match = finale(etat)
    if match.get("score_demande_le") or match.get("score"):
        return False
    match["score_demande_le"] = maintenant
    return True


def enregistrer_score_finale(etat: dict, manches_a: int, manches_b: int, *, par: str, maintenant: str) -> bool:
    """Score du BO3 (manches gagnées par equipe_a et equipe_b). Renvoie True si c'est une correction.
    Le classement par points ne change pas."""
    match = finale(etat)
    if not match.get("pp_creee_le"):
        raise ErreurTournoi("Clique d'abord sur « Partie privée créée » pour la finale.")
    if (manches_a, manches_b) not in SCORES_BO3:
        raise ErreurTournoi(f"Score impossible pour un BO3 : {manches_a}-{manches_b}. "
                            "Mets les manches gagnées : 2-0, 2-1, 1-2 ou 0-2.")
    correction = match.get("score") is not None
    match["score"] = {"equipe_a": manches_a, "equipe_b": manches_b}
    match["vainqueur"] = match["equipe_a"] if manches_a > manches_b else match["equipe_b"]
    match["score_le"] = maintenant
    match["score_par"] = par
    return correction


def score_finale_de(match: dict, equipe_id: int) -> tuple[int, int]:
    """(manches de l'équipe, manches de l'adversaire)."""
    a, b = match["score"]["equipe_a"], match["score"]["equipe_b"]
    return (a, b) if equipe_id == match["equipe_a"] else (b, a)


def rang(etat: dict, equipe_id: int) -> int:
    for position, e in enumerate(classement(etat), start=1):
        if e["id"] == equipe_id:
            return position
    raise ErreurTournoi(f"Équipe {equipe_id} introuvable.")


def joueurs(etat: dict) -> Iterator[tuple[dict, dict]]:
    """(équipe, joueur) pour chaque joueur du tournoi."""
    for e in etat["equipes"].values():
        for joueur in e["joueurs"]:
            yield e, joueur


def trouver_joueur(etat: dict, joueur_id: str) -> tuple[dict, dict]:
    """(équipe, joueur) du joueur `joueur_id` (ID Discord)."""
    for e, joueur in joueurs(etat):
        if joueur["id"] == str(joueur_id):
            return e, joueur
    raise ErreurTournoi("Ce joueur ne joue pas dans ce tournoi : choisis-le dans la liste proposée.")


def match_de_l_equipe(ronde: dict | None, equipe_id: int) -> dict | None:
    """Match de l'équipe dans cette ronde (None s'il n'y en a pas)."""
    for match in (ronde or {}).get("matchs", []):
        if equipe_id in (match["equipe_a"], match["equipe_b"]):
            return match
    return None


# --------------------------------------------------------------------------- #
# Modification d'un joueur pendant le tournoi (/edit_player_tournament_rl)
# --------------------------------------------------------------------------- #

LONGUEUR_MAX_PSEUDO = 32       # comme les noms Discord
LONGUEUR_MAX_PSEUDO_JEU = 32   # comme le bot d'inscription
LONGUEUR_MAX_NOM_EQUIPE = 32   # comme le bot d'inscription


def _texte(valeur: str | None, quoi: str, longueur_max: int) -> str | None:
    """Valeur nettoyée (None si vide), ou erreur si elle est trop longue."""
    valeur = (valeur or "").strip()
    if len(valeur) > longueur_max:
        raise ErreurTournoi(f"{quoi} : {longueur_max} caractères maximum.")
    return valeur or None


def modifier_joueur(etat: dict, joueur_id: str, *, pseudo: str | None = None, pseudo_jeu: str | None = None,
                    nom_equipe: str | None = None, devient_capitaine: bool | None = None,
                    remplacant: tuple[str, str] | None = None, par: str, maintenant: str) -> dict:
    """Modifie un joueur (ou le nom de son équipe) pendant le tournoi.

    `remplacant` = (ID Discord, pseudo Discord) d'un membre qui prend sa place dans l'équipe : il reprend
    son rôle de capitaine s'il l'avait ; `pseudo` et `pseudo_jeu` s'appliquent alors au remplaçant.
    Renvoie la modification (aussi ajoutée à etat["modifications"]) :
    {"le", "par", "equipe", "joueur", "changements": {champ: [avant, après]}, "ancien_joueur"}.
    Rien n'est modifié si une valeur est refusée.
    """
    equipe_j, joueur = trouver_joueur(etat, joueur_id)
    pseudo = _texte(pseudo, "Pseudo", LONGUEUR_MAX_PSEUDO)
    pseudo_jeu = _texte(pseudo_jeu, "Pseudo en jeu", LONGUEUR_MAX_PSEUDO_JEU)
    nom_equipe = _texte(nom_equipe, "Nom d'équipe", LONGUEUR_MAX_NOM_EQUIPE)
    if devient_capitaine is False:
        raise ErreurTournoi("Pour changer de capitaine, choisis le **nouveau** capitaine dans `joueur` "
                            "et mets `devient_capitaine: True`.")

    # Vérifications, avant de toucher à quoi que ce soit.
    if remplacant is not None:
        nouvel_id = str(remplacant[0])
        if any(j["id"] == nouvel_id for _, j in joueurs(etat)):
            raise ErreurTournoi("Ce membre joue déjà dans ce tournoi.")
    if pseudo_jeu is not None:
        doublon = next((j for _, j in joueurs(etat)
                        if j is not joueur and _normaliser(j.get("pseudo_jeu")) == _normaliser(pseudo_jeu)), None)
        if doublon is not None:
            raise ErreurTournoi(f"Le pseudo en jeu `{pseudo_jeu}` est déjà celui de **{doublon['pseudo']}** : "
                                "le bot ne pourrait plus reconnaître les couleurs.")
    if nom_equipe is not None and any(e is not equipe_j and e["nom"].casefold() == nom_equipe.casefold()
                                      for e in etat["equipes"].values()):
        raise ErreurTournoi(f"Une autre équipe s'appelle déjà **{nom_equipe}**.")

    changements: dict[str, list] = {}
    ancien_joueur = dict(joueur)

    def changer(cible: dict, cle: str, nom: str, valeur) -> None:
        if cible.get(cle) != valeur:
            changements[nom] = [cible.get(cle), valeur]
            cible[cle] = valeur

    if remplacant is not None:
        changer(joueur, "id", "joueur", str(remplacant[0]))
        changer(joueur, "pseudo", "pseudo", pseudo or remplacant[1])
        changer(joueur, "pseudo_jeu", "pseudo_jeu", pseudo_jeu)  # celui de l'ancien joueur ne vaut plus
        if equipe_j["capitaine_id"] == ancien_joueur["id"]:
            changer(equipe_j, "capitaine_id", "capitaine", joueur["id"])
    else:
        if pseudo is not None:
            changer(joueur, "pseudo", "pseudo", pseudo)
        if pseudo_jeu is not None:
            changer(joueur, "pseudo_jeu", "pseudo_jeu", pseudo_jeu)
    if nom_equipe is not None:
        changer(equipe_j, "nom", "nom_equipe", nom_equipe)
    if devient_capitaine:
        changer(equipe_j, "capitaine_id", "capitaine", joueur["id"])

    if not changements:
        raise ErreurTournoi("Rien à changer : les valeurs données sont déjà celles du tournoi.")
    modification = {
        "le": maintenant,
        "par": par,
        "equipe": equipe_j["id"],
        "joueur": ancien_joueur["id"],
        "changements": changements,
        "ancien_joueur": ancien_joueur,
    }
    etat.setdefault("modifications", []).append(modification)
    return modification


# --------------------------------------------------------------------------- #
# Résultats
# --------------------------------------------------------------------------- #

def _normaliser(pseudo: str | None) -> str:
    return (pseudo or "").strip().casefold()


def demarrer_chrono_declaration(match: dict, maintenant: str) -> str:
    """Départ du délai avant la demande de score : le clic du capitaine s'il existe, sinon maintenant.

    Déjà noté (reprise après un redémarrage) : on garde la valeur. Renvoie le départ.
    """
    if not match.get("chrono_declaration"):
        match["chrono_declaration"] = match.get("pp_creee_le") or maintenant
    return match["chrono_declaration"]


def ouvrir_declarations(match: dict) -> None:
    """Le délai est passé : les équipes peuvent déclarer le score."""
    match["statut"] = MATCH_A_VALIDER
    match["raison_a_valider"] = RAISON_DECLARATION


def valider_manuellement(etat: dict, numero_ronde: int, match: dict, gagnant_id: int,
                         score_gagnant: int, score_perdant: int, *, par: str, maintenant: str) -> None:
    """Un admin fixe le résultat (match à valider, ou bloqué en cours)."""
    if match["statut"] == MATCH_TERMINE:
        raise ErreurTournoi("Ce match est déjà terminé : son résultat ne peut plus être changé.")
    if match["statut"] == MATCH_ANNULE:
        raise ErreurTournoi("Ce match a été annulé.")
    if gagnant_id not in (match["equipe_a"], match["equipe_b"]):
        raise ErreurTournoi("Cette équipe ne joue pas dans cette zone.")
    if score_perdant < 0 or score_gagnant <= score_perdant:
        raise ErreurTournoi("Le score du gagnant doit être plus grand que celui du perdant "
                            "(pour un forfait, mets 1 - 0).")
    if gagnant_id == match["equipe_a"]:
        score_a, score_b = score_gagnant, score_perdant
    else:
        score_a, score_b = score_perdant, score_gagnant
    match["valide_par"] = par
    match["debut"] = match["debut"] or maintenant
    _terminer_match(etat, numero_ronde, match, gagnant_id, score_a, score_b, maintenant, source=SOURCE_ADMIN)


def marquer_pp_creee(match: dict, *, par: str, maintenant: str) -> bool:
    """Le capitaine a cliqué sur « Partie privée créée ». False si c'était déjà noté."""
    if match["statut"] == MATCH_TERMINE:
        raise ErreurTournoi("Ce match est déjà terminé.")
    if match["statut"] == MATCH_ANNULE:
        raise ErreurTournoi("Ce match a été annulé.")
    if match["statut"] == MATCH_A_VALIDER:
        raise ErreurTournoi("Ce match en est à la déclaration du score : utilisez le bouton "
                            "« Déclarer le score » reçu en MP.")
    if match.get("pp_creee_le"):
        return False
    match["pp_creee_le"] = maintenant
    match["pp_creee_par"] = par
    return True


def declarer_score(etat: dict, numero_ronde: int, match: dict, equipe_id: int, buts_equipe: int,
                   buts_adversaire: int, *, par: str, maintenant: str) -> str:
    """Un joueur déclare le score de son match (après le délai, quand le bot le demande).

    Une nouvelle déclaration remplace la précédente de la même équipe.
    Renvoie DECLARATION_EN_ATTENTE, _VALIDEE ou _DESACCORD.
    """
    if match["statut"] == MATCH_TERMINE:
        raise ErreurTournoi("Le résultat de ce match est déjà enregistré.")
    if match["statut"] == MATCH_ANNULE:
        raise ErreurTournoi("Ce match a été annulé.")
    if match["statut"] != MATCH_A_VALIDER:
        raise ErreurTournoi("Le match n'est pas encore fini : le bot te demandera le score par MP.")
    if equipe_id not in (match["equipe_a"], match["equipe_b"]):
        raise ErreurTournoi("Cette équipe ne joue pas dans ce match.")
    if buts_equipe < 0 or buts_adversaire < 0:
        raise ErreurTournoi("Un score ne peut pas être négatif.")
    if buts_equipe == buts_adversaire:
        raise ErreurTournoi("Il n'y a pas d'égalité en Rocket League : la prolongation départage les équipes.")

    declarations = match.setdefault("declarations", {})
    declarations[str(equipe_id)] = {"pour": buts_equipe, "contre": buts_adversaire, "par": par, "le": maintenant}

    a, b = score_declare(match, equipe_id)

    autre = declarations.get(str(adversaire(match, equipe_id)))
    if autre is None:
        return DECLARATION_EN_ATTENTE
    if (autre["pour"], autre["contre"]) != (buts_adversaire, buts_equipe):
        return DECLARATION_DESACCORD

    vainqueur = match["equipe_a"] if a > b else match["equipe_b"]
    match["debut"] = match["debut"] or maintenant
    _terminer_match(etat, numero_ronde, match, vainqueur, a, b, maintenant, source=SOURCE_DECLARATIONS)
    return DECLARATION_VALIDEE


def score_declare(match: dict, equipe_id: int) -> tuple[int, int]:
    """Score déclaré par une équipe, remis dans l'ordre (buts de A, buts de B)."""
    d = match["declarations"][str(equipe_id)]
    return (d["pour"], d["contre"]) if equipe_id == match["equipe_a"] else (d["contre"], d["pour"])


def _terminer_match(etat: dict, numero_ronde: int, match: dict, vainqueur: int,
                    score_a: int, score_b: int, maintenant: str, *, source: str) -> None:
    points = points_victoire(etat, match["zone"], numero_ronde)
    match.update({
        "statut": MATCH_TERMINE,
        "source_resultat": source,
        "score": {"equipe_a": score_a, "equipe_b": score_b},
        "vainqueur": vainqueur,
        "points_attribues": points,
        "fin": maintenant,
    })
    for equipe_id, pour, contre in ((match["equipe_a"], score_a, score_b),
                                    (match["equipe_b"], score_b, score_a)):
        e = equipe(etat, equipe_id)
        gagne = equipe_id == vainqueur
        gagnes = points if gagne else POINTS_DEFAITE
        e["matchs_joues"] += 1
        e["victoires" if gagne else "defaites"] += 1
        e["points"] += gagnes
        e["buts_pour"] += pour
        e["buts_contre"] += contre
        e["historique"].append({
            "ronde": numero_ronde,
            "zone": match["zone"],
            "adversaire": adversaire(match, equipe_id),
            "score": f"{pour}-{contre}",
            "resultat": "victoire" if gagne else "defaite",
            "points": gagnes,
        })


# --------------------------------------------------------------------------- #
# Fin du tournoi
# --------------------------------------------------------------------------- #

def terminer(etat: dict, maintenant: str) -> None:
    etat["statut"] = TERMINE
    etat["termine_le"] = maintenant


def arreter(etat: dict, *, par: str, maintenant: str) -> None:
    """Arrêt par un admin : les matchs pas encore terminés du round en cours sont annulés."""
    etat["statut"] = ARRETE
    etat["arrete_par"] = par
    etat["arrete_le"] = maintenant
    ronde = ronde_actuelle(etat)
    if ronde and ronde["statut"] == RONDE_EN_COURS:
        for match in ronde["matchs"]:
            if match["statut"] != MATCH_TERMINE:
                match["statut"] = MATCH_ANNULE


# --------------------------------------------------------------------------- #
# Remise à zéro (/reset_tournament_rl)
# --------------------------------------------------------------------------- #

def salons_discussion(etats: list[dict]) -> list[str]:
    """IDs des salons de discussion de ces états (lancement actuel et archives), sans doublon, dans l'ordre."""
    return list(dict.fromkeys(str(e["salon_discussion_id"]) for e in etats if e.get("salon_discussion_id")))
