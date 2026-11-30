"""Règles des qualifications : groupes, calendrier, scores, classement et départage.

Ce module ne dépend pas de Discord : il travaille sur le dictionnaire des qualifs
(le contenu de data/qualifs/<id>.json), ce qui permet de le tester.

Déroulement :
  1. /qualif_init : les équipes inscrites valident leur participation (même mécanique que
     /start_tournament_init : bouton en MP, liste d'attente qui monte à la fin du délai) ;
  2. /qualif_start : au moins 12 équipes, tirées au hasard dans 2 groupes (A et B) aussi égaux que
     possible ; dans chaque groupe, chaque équipe affronte toutes les autres une fois (« méthode du
     cercle »). Avec un nombre impair d'équipes dans un groupe, une équipe est exemptée à chaque ronde ;
  3. une ronde = un match par équipe (tous en même temps). Victoire 1 point, défaite 0 ;
  4. les 4 premiers de chaque groupe sont qualifiés (8 équipes). Les autres forment la liste
     d'attente du tournoi, dans l'ordre : les 5es des deux groupes, puis les 6es, etc.

Qui crée la partie privée : les capitaines alternent. Pour chaque match, l'équipe qui a créé le moins
de parties jusque-là la crée (« équipe A ») ; à égalité, ça alterne d'une ronde à l'autre.

Classement d'un groupe (départage, dans l'ordre) :
  1. points (1 par victoire) ;
  2. confrontations directes : points gagnés dans les matchs entre les équipes à égalité de points
     (calculé une fois sur tout le groupe d'équipes à égalité) ;
  3. différence de buts sur tous les matchs ;
  4. buts marqués sur tous les matchs ;
  5. tirage au sort fait au lancement des qualifs (`tirage`), pour qu'il ne change jamais.
"""

from __future__ import annotations

import random

from . import logique as L

# Statuts des qualifs
INIT = "init"                # /qualif_init fait : validation des participations, groupes pas encore tirés
EN_COURS = "en_cours"        # /qualif_start fait : les rondes se jouent
TERMINEES = "terminees"      # toutes les rondes jouées : qualifiés connus
ARRETEES = "arretees"        # /qualif_fin : arrêt sans qualifiés

GROUPES = ("A", "B")
MIN_EQUIPES = 12
QUALIFIES_PAR_GROUPE = 4
POINTS_VICTOIRE = 1
POINTS_DEFAITE = 0
PREFIXE_PP = "tomato_"


class ErreurQualifs(L.ErreurTournoi):
    """Erreur dont le message peut être montré tel quel."""


# --------------------------------------------------------------------------- #
# /qualif_init
# --------------------------------------------------------------------------- #

def nouvelles_qualifs(tournoi: dict, equipes: list[dict], *, attente: list[dict], par: str, maintenant: str,
                      delai_confirmation: float, fin_confirmation: str) -> dict:
    """État des qualifs juste après /qualif_init. La partie « confirmation » a le même format que celle de
    /start_tournament_init : les fonctions de logique.py (valider_participation, terminer_confirmation…)
    marchent dessus."""
    etat = L.etat_init(tournoi, equipes, par=par, maintenant=maintenant, attente=attente,
                       delai_confirmation=delai_confirmation, fin_confirmation=fin_confirmation)
    etat.update({
        "joueurs_par_equipe": tournoi.get("joueurs_par_equipe"),
        "statut": INIT,
        "groupes": {},           # {"A": [ids], "B": [ids]}
        "tirage": {},            # {"<id>": nombre au hasard} : dernier critère de départage
        "calendrier": [],        # une liste par ronde : [{"groupe", "equipe_a", "equipe_b"}]
        "exemptes": [],          # une liste par ronde : équipes sans match (groupe impair)
        "nombre_de_rondes": 0,
        "rondes": [],
        "lance_par_start": None,
        "lance_le": None,
        "termine_le": None,
        "arrete_par": None,
        "arrete_le": None,
        "qualifies": {},         # {"A": [ids], "B": [ids]} à la fin
        "attente_tournoi": [],   # ids des non-qualifiés, dans l'ordre de la liste d'attente du tournoi
    })
    return etat


def est_active(etat: dict | None) -> bool:
    """True si ces qualifs ne sont ni terminées ni arrêtées."""
    return bool(etat) and etat.get("statut") in (INIT, EN_COURS)


# --------------------------------------------------------------------------- #
# /qualif_start : groupes et calendrier
# --------------------------------------------------------------------------- #

def tirer_groupes(equipe_ids: list[int], rng: random.Random) -> dict[str, list[int]]:
    """Répartit les équipes au hasard dans 2 groupes aussi égaux que possible (A a l'équipe en plus)."""
    ids = list(equipe_ids)
    rng.shuffle(ids)
    moitie = (len(ids) + 1) // 2
    return {"A": sorted(ids[:moitie]), "B": sorted(ids[moitie:])}


def tournante(equipe_ids: list[int]) -> list[list[tuple[int, int]]]:
    """Chaque équipe rencontre toutes les autres une fois (méthode du cercle).

    Renvoie une liste de rondes, chacune une liste de paires. Avec un nombre impair d'équipes, une
    équipe différente est exemptée à chaque ronde (elle n'apparaît dans aucune paire)."""
    equipes: list[int | None] = list(equipe_ids)
    if len(equipes) < 2:
        return []
    if len(equipes) % 2:
        equipes.append(None)
    n = len(equipes)
    rondes = []
    for _ in range(n - 1):
        paires = []
        for i in range(n // 2):
            a, b = equipes[i], equipes[n - 1 - i]
            if a is not None and b is not None:
                paires.append((a, b))
        rondes.append(paires)
        equipes = [equipes[0], equipes[-1], *equipes[1:-1]]  # la première reste, les autres tournent
    return rondes


def calendrier(groupes: dict[str, list[int]]) -> tuple[list[list[dict]], list[list[int]]]:
    """(matchs de chaque ronde, équipes exemptées de chaque ronde) pour tous les groupes.

    Les deux groupes jouent en même temps : la ronde n contient la ronde n de chaque groupe. Un groupe
    plus petit finit plus tôt. L'équipe A de chaque match (celle qui crée la partie) est celle qui en a
    créé le moins jusque-là ; à égalité, ça alterne d'une ronde à l'autre."""
    par_groupe = {g: tournante(ids) for g, ids in groupes.items()}
    nb_rondes = max((len(r) for r in par_groupe.values()), default=0)
    creations = {i: 0 for ids in groupes.values() for i in ids}
    matchs, exemptes = [], []
    for r in range(nb_rondes):
        ronde, joue = [], set()
        for groupe in sorted(groupes):
            rondes_groupe = par_groupe[groupe]
            if r >= len(rondes_groupe):
                continue
            for i, (x, y) in enumerate(rondes_groupe[r]):
                if creations[x] != creations[y]:
                    a, b = (x, y) if creations[x] < creations[y] else (y, x)
                else:
                    a, b = (x, y) if (r + i) % 2 == 0 else (y, x)
                creations[a] += 1
                ronde.append({"groupe": groupe, "equipe_a": a, "equipe_b": b})
                joue.update((x, y))
        matchs.append(ronde)
        exemptes.append(sorted(i for ids in groupes.values() for i in ids if i not in joue))
    return matchs, exemptes


def demarrer(etat: dict, rng: random.Random, *, par: str, maintenant: str) -> None:
    """/qualif_start : tire les groupes et le calendrier. Les rondes se créent ensuite une à une."""
    if etat["statut"] == EN_COURS:
        raise ErreurQualifs("Les qualifs sont déjà lancées.")
    if etat["statut"] != INIT:
        raise ErreurQualifs("Ces qualifs sont finies : relance `/qualif_init` pour en refaire.")
    if L.confirmation_en_cours(etat):
        raise ErreurQualifs("Les équipes peuvent encore valider leur participation : lance les qualifs après "
                            "la fin du délai.")
    ids = sorted(int(cle) for cle in etat["equipes"])
    if len(ids) < MIN_EQUIPES:
        raise ErreurQualifs(f"Il faut au moins {MIN_EQUIPES} équipes pour les qualifs (il y en a {len(ids)}).")
    groupes = tirer_groupes(ids, rng)
    matchs, exemptes = calendrier(groupes)
    etat.update({
        "statut": EN_COURS,
        "groupes": groupes,
        "tirage": {str(i): rng.random() for i in ids},
        "calendrier": matchs,
        "exemptes": exemptes,
        "nombre_de_rondes": len(matchs),
        "lance_par_start": par,
        "lance_le": maintenant,
    })


def noms_pp(nombre: int, rng: random.Random, a_eviter: set[str] = frozenset()) -> list[str]:
    """`nombre` noms tomato_<2 chiffres> tirés au hasard, tous différents (et pas dans `a_eviter`,
    par exemple ceux de la ronde d'avant, s'il en reste assez)."""
    libres = [n for n in range(10, 100) if f"{PREFIXE_PP}{n}" not in a_eviter]
    if len(libres) < nombre:
        libres = list(range(10, 100))
    if nombre > len(libres):
        raise ErreurQualifs(f"Trop de matchs dans une ronde ({nombre}) pour des noms à 2 chiffres.")
    return [f"{PREFIXE_PP}{n}" for n in rng.sample(libres, nombre)]


def nouvelle_ronde(etat: dict, rng: random.Random, maintenant: str) -> dict:
    """Crée la ronde suivante du calendrier, avec une partie privée tomato_<2 chiffres> par match
    (mot de passe = nom)."""
    numero = len(etat["rondes"]) + 1
    if numero > etat["nombre_de_rondes"]:
        raise ErreurQualifs("Toutes les rondes ont été jouées.")
    prevus = etat["calendrier"][numero - 1]
    precedents = {m["pp"]["nom"] for m in etat["rondes"][-1]["matchs"]} if etat["rondes"] else set()
    noms = noms_pp(len(prevus), rng, precedents)
    matchs = []
    for i, (prevu, nom) in enumerate(zip(prevus, noms), start=1):
        matchs.append({
            "numero": i,
            "groupe": prevu["groupe"],
            "equipe_a": prevu["equipe_a"],   # son capitaine crée la partie ; consigne : Bleu
            "equipe_b": prevu["equipe_b"],   # consigne : Orange
            "pp": {"nom": nom, "mot_de_passe": nom},
            "statut": L.MATCH_EN_ATTENTE,
            "debut": None,
            "fin": None,
            "score": None,                   # {"equipe_a": 3, "equipe_b": 1}
            "vainqueur": None,
            "raison_a_valider": None,
            "valide_par": None,
            "source_resultat": None,         # "declarations" ou "admin"
            "declarations": {},
            "pp_creee_le": None,
            "pp_creee_par": None,
            "chrono_declaration": None,
            "corrections": [],               # /qualif_corriger : anciens scores
        })
    ronde = {"numero": numero, "statut": L.RONDE_EN_COURS, "debut": maintenant, "fin": None,
             "exemptes": list(etat["exemptes"][numero - 1]), "matchs": matchs}
    etat["rondes"].append(ronde)
    return ronde


# --------------------------------------------------------------------------- #
# Lecture
# --------------------------------------------------------------------------- #

def equipe(etat: dict, equipe_id: int) -> dict:
    return etat["equipes"][str(equipe_id)]


def groupe_de(etat: dict, equipe_id: int) -> str | None:
    for groupe, ids in etat.get("groupes", {}).items():
        if int(equipe_id) in ids:
            return groupe
    return None


def ronde_actuelle(etat: dict) -> dict | None:
    return etat["rondes"][-1] if etat["rondes"] else None


def trouver_ronde(etat: dict, numero: int) -> dict:
    for ronde in etat["rondes"]:
        if ronde["numero"] == numero:
            return ronde
    raise ErreurQualifs(f"Ronde {numero} introuvable.")


def trouver_match(ronde: dict, numero: int) -> dict:
    for match in ronde["matchs"]:
        if match["numero"] == numero:
            return match
    raise ErreurQualifs(f"Il n'y a pas de match {numero} dans la ronde {ronde['numero']}.")


def adversaire(match: dict, equipe_id: int) -> int:
    return match["equipe_b"] if equipe_id == match["equipe_a"] else match["equipe_a"]


def capitaines(etat: dict, match: dict) -> list[str]:
    """Capitaines des deux équipes du match (A puis B)."""
    return [equipe(etat, match["equipe_a"])["capitaine_id"], equipe(etat, match["equipe_b"])["capitaine_id"]]


# --------------------------------------------------------------------------- #
# Scores
# --------------------------------------------------------------------------- #

def _verifier_score(match: dict, gagnant_id: int, score_gagnant: int, score_perdant: int) -> tuple[int, int]:
    if gagnant_id not in (match["equipe_a"], match["equipe_b"]):
        raise ErreurQualifs("Cette équipe ne joue pas ce match.")
    if score_perdant < 0 or score_gagnant <= score_perdant:
        raise ErreurQualifs("Le score du gagnant doit être plus grand que celui du perdant "
                            "(pour un forfait, mets 1 - 0).")
    if gagnant_id == match["equipe_a"]:
        return score_gagnant, score_perdant
    return score_perdant, score_gagnant


def _terminer_match(match: dict, score_a: int, score_b: int, maintenant: str, *, source: str) -> None:
    match.update({
        "statut": L.MATCH_TERMINE,
        "source_resultat": source,
        "score": {"equipe_a": score_a, "equipe_b": score_b},
        "vainqueur": match["equipe_a"] if score_a > score_b else match["equipe_b"],
        "debut": match["debut"] or maintenant,
        "fin": maintenant,
    })


def declarer_score(match: dict, equipe_id: int, buts_equipe: int, buts_adversaire: int, *, par: str,
                   maintenant: str) -> str:
    """Un capitaine déclare le score (bouton reçu en MP). Une nouvelle déclaration remplace la précédente
    de la même équipe. Renvoie L.DECLARATION_EN_ATTENTE, _VALIDEE ou _DESACCORD."""
    if match["statut"] == L.MATCH_TERMINE:
        raise ErreurQualifs("Le résultat de ce match est déjà enregistré.")
    if match["statut"] == L.MATCH_ANNULE:
        raise ErreurQualifs("Ce match a été annulé.")
    if match["statut"] != L.MATCH_A_VALIDER:
        raise ErreurQualifs("Le match n'est pas encore fini : le bot te demandera le score par MP.")
    if equipe_id not in (match["equipe_a"], match["equipe_b"]):
        raise ErreurQualifs("Cette équipe ne joue pas ce match.")
    if buts_equipe < 0 or buts_adversaire < 0:
        raise ErreurQualifs("Un score ne peut pas être négatif.")
    if buts_equipe == buts_adversaire:
        raise ErreurQualifs("Il n'y a pas d'égalité en Rocket League : la prolongation départage les équipes.")
    match.setdefault("declarations", {})[str(equipe_id)] = {
        "pour": buts_equipe, "contre": buts_adversaire, "par": par, "le": maintenant}
    autre = match["declarations"].get(str(adversaire(match, equipe_id)))
    if autre is None:
        return L.DECLARATION_EN_ATTENTE
    if (autre["pour"], autre["contre"]) != (buts_adversaire, buts_equipe):
        return L.DECLARATION_DESACCORD
    a, b = L.score_declare(match, equipe_id)
    _terminer_match(match, a, b, maintenant, source=L.SOURCE_DECLARATIONS)
    return L.DECLARATION_VALIDEE


def saisir_score(match: dict, gagnant_id: int, score_gagnant: int, score_perdant: int, *, par: str,
                 maintenant: str) -> None:
    """/qualif_score : un admin donne le résultat d'un match pas encore terminé."""
    if match["statut"] == L.MATCH_TERMINE:
        raise ErreurQualifs("Ce match a déjà un score : utilise `/qualif_corriger` pour le changer.")
    if match["statut"] == L.MATCH_ANNULE:
        raise ErreurQualifs("Ce match a été annulé.")
    a, b = _verifier_score(match, gagnant_id, score_gagnant, score_perdant)
    match["valide_par"] = par
    _terminer_match(match, a, b, maintenant, source=L.SOURCE_ADMIN)


def corriger_score(match: dict, gagnant_id: int, score_gagnant: int, score_perdant: int, *, par: str,
                   maintenant: str) -> dict:
    """/qualif_corriger : un admin change le score d'un match terminé. Renvoie l'ancien score.
    Le classement est recalculé à partir des matchs : il suit tout seul."""
    if match["statut"] != L.MATCH_TERMINE:
        raise ErreurQualifs("Ce match n'a pas encore de score : utilise `/qualif_score`.")
    a, b = _verifier_score(match, gagnant_id, score_gagnant, score_perdant)
    ancien = dict(match["score"])
    match.setdefault("corrections", []).append({
        "ancien_score": ancien, "ancienne_source": match.get("source_resultat"), "par": par, "le": maintenant})
    match["valide_par"] = par
    match["source_resultat"] = L.SOURCE_ADMIN
    match["score"] = {"equipe_a": a, "equipe_b": b}
    match["vainqueur"] = match["equipe_a"] if a > b else match["equipe_b"]
    return ancien


def score_de(match: dict, equipe_id: int) -> tuple[int, int]:
    """(buts de l'équipe, buts de l'adversaire) d'un match terminé."""
    a, b = match["score"]["equipe_a"], match["score"]["equipe_b"]
    return (a, b) if equipe_id == match["equipe_a"] else (b, a)


def matchs_termines(etat: dict) -> list[dict]:
    return [m for r in etat["rondes"] for m in r["matchs"] if m["statut"] == L.MATCH_TERMINE]


# --------------------------------------------------------------------------- #
# Classement
# --------------------------------------------------------------------------- #

def statistiques(etat: dict) -> dict[int, dict]:
    """Points, matchs, victoires, défaites, buts de chaque équipe, recalculés à partir des matchs terminés
    (une correction de score est donc prise en compte partout)."""
    stats = {int(cle): {"id": int(cle), "nom": e["nom"], "points": 0, "joues": 0, "victoires": 0, "defaites": 0,
                        "buts_pour": 0, "buts_contre": 0}
             for cle, e in etat["equipes"].items()}
    for match in matchs_termines(etat):
        for equipe_id in (match["equipe_a"], match["equipe_b"]):
            if equipe_id not in stats:
                continue
            pour, contre = score_de(match, equipe_id)
            s = stats[equipe_id]
            gagne = match["vainqueur"] == equipe_id
            s["joues"] += 1
            s["victoires" if gagne else "defaites"] += 1
            s["points"] += POINTS_VICTOIRE if gagne else POINTS_DEFAITE
            s["buts_pour"] += pour
            s["buts_contre"] += contre
    return stats


def _points_confrontations(etat: dict, equipe_id: int, entre: set[int]) -> int:
    """Points gagnés par `equipe_id` dans ses matchs contre les équipes de `entre`."""
    points = 0
    for match in matchs_termines(etat):
        if equipe_id in (match["equipe_a"], match["equipe_b"]) and adversaire(match, equipe_id) in entre:
            points += POINTS_VICTOIRE if match["vainqueur"] == equipe_id else POINTS_DEFAITE
    return points


def classement_groupe(etat: dict, groupe: str) -> list[dict]:
    """Équipes du groupe, de la 1re à la dernière (voir l'ordre de départage en haut du fichier).
    Chaque ligne : stats + "confrontations" (points contre les équipes à égalité) + "rang"."""
    stats = statistiques(etat)
    ids = list(etat["groupes"].get(groupe, []))
    par_points: dict[int, set[int]] = {}
    for i in ids:
        par_points.setdefault(stats[i]["points"], set()).add(i)
    lignes = []
    for i in ids:
        egales = par_points[stats[i]["points"]] - {i}
        lignes.append({**stats[i], "groupe": groupe,
                       "confrontations": _points_confrontations(etat, i, egales) if egales else 0,
                       "tirage": etat.get("tirage", {}).get(str(i), 0.0)})
    lignes.sort(key=lambda s: (-s["points"], -s["confrontations"], -(s["buts_pour"] - s["buts_contre"]),
                               -s["buts_pour"], s["tirage"]))
    for rang, ligne in enumerate(lignes, start=1):
        ligne["rang"] = rang
    return lignes


def qualifies_et_attente(etat: dict) -> tuple[dict[str, list[int]], list[int]]:
    """({"A": 4 premiers, "B": 4 premiers}, liste d'attente du tournoi).

    Liste d'attente : les 5es des deux groupes, puis les 6es… À rang égal, celui qui a le plus de points
    passe devant, puis la meilleure différence de buts, les buts marqués, le tirage au sort."""
    qualifies, autres = {}, []
    for groupe in GROUPES:
        classement = classement_groupe(etat, groupe)
        qualifies[groupe] = [s["id"] for s in classement[:QUALIFIES_PAR_GROUPE]]
        autres += classement[QUALIFIES_PAR_GROUPE:]
    autres.sort(key=lambda s: (s["rang"], -s["points"], -(s["buts_pour"] - s["buts_contre"]), -s["buts_pour"],
                               s["tirage"]))
    return qualifies, [s["id"] for s in autres]


def ids_qualifies(etat: dict) -> list[int]:
    return [i for groupe in GROUPES for i in etat.get("qualifies", {}).get(groupe, [])]


# --------------------------------------------------------------------------- #
# Fin
# --------------------------------------------------------------------------- #

def terminer(etat: dict, maintenant: str) -> None:
    """Toutes les rondes sont jouées : 4 qualifiés par groupe, le reste en liste d'attente du tournoi."""
    etat["qualifies"], etat["attente_tournoi"] = qualifies_et_attente(etat)
    etat["statut"] = TERMINEES
    etat["termine_le"] = maintenant


def recalculer_qualifies(etat: dict) -> bool:
    """Après une correction de score sur des qualifs terminées. True si les qualifiés ont changé."""
    if etat["statut"] != TERMINEES:
        return False
    avant = ids_qualifies(etat)
    etat["qualifies"], etat["attente_tournoi"] = qualifies_et_attente(etat)
    return sorted(avant) != sorted(ids_qualifies(etat))


def arreter(etat: dict, *, par: str, maintenant: str) -> None:
    """/qualif_fin : tout s'arrête, sans qualifiés. Les matchs pas finis sont annulés."""
    if etat["statut"] in (TERMINEES, ARRETEES):
        raise ErreurQualifs("Ces qualifs sont déjà finies.")
    etat["statut"] = ARRETEES
    etat["arrete_par"] = par
    etat["arrete_le"] = maintenant
    if etat.get("confirmation") and not etat["confirmation"]["terminee"]:
        etat["confirmation"]["terminee"] = True
    ronde = ronde_actuelle(etat)
    if ronde and ronde["statut"] == L.RONDE_EN_COURS:
        for match in ronde["matchs"]:
            if match["statut"] != L.MATCH_TERMINE:
                match["statut"] = L.MATCH_ANNULE


def equipes_pour_tournoi(tournoi: dict, qualifs: dict) -> tuple[list[dict], list[dict]]:
    """/start_tournament_init après les qualifs : (les 8 qualifiés, la liste d'attente dans l'ordre),
    avec les joueurs à jour du fichier d'inscription. Une équipe qui n'y est plus est ignorée."""
    inscrites = {e["id"]: e for e in tournoi.get("equipes", []) if e.get("joueurs")}
    qualifies = sorted((inscrites[i] for i in ids_qualifies(qualifs) if i in inscrites), key=lambda e: e["id"])
    attente = [inscrites[i] for i in qualifs.get("attente_tournoi", []) if i in inscrites]
    return qualifies, attente
