"""Règles des qualifs (logique_qualifs.py) : groupes, calendrier, noms de parties, scores, classement."""

from __future__ import annotations

import random
from itertools import combinations

import pytest

from bot_tournament_manager import logique as L
from bot_tournament_manager import logique_qualifs as Q

from .outils import ADMIN, tournoi_inscription

MAINTENANT = "2026-11-30T12:00:00"


def qualifs(nb_equipes: int = 16, graine: int = 1) -> dict:
    """Qualifs lancées (/qualif_init sans validation à attendre, puis /qualif_start)."""
    tournoi = tournoi_inscription(nb_equipes)
    etat = Q.nouvelles_qualifs(tournoi, tournoi["equipes"], attente=[], par=ADMIN, maintenant=MAINTENANT,
                               delai_confirmation=1, fin_confirmation=MAINTENANT)
    etat["confirmation"]["terminee"] = True
    Q.demarrer(etat, random.Random(graine), par=ADMIN, maintenant=MAINTENANT)
    return etat


def jouer_ronde(etat: dict, rng: random.Random, gagnant=None) -> dict:
    """Crée la ronde suivante et donne un score à chaque match (`gagnant(match)` → id, sinon l'équipe A)."""
    ronde = Q.nouvelle_ronde(etat, rng, MAINTENANT)
    for match in ronde["matchs"]:
        vainqueur = gagnant(match) if gagnant else match["equipe_a"]
        Q.saisir_score(match, vainqueur, 3, 1, par=ADMIN, maintenant=MAINTENANT)
    L.terminer_ronde(ronde, MAINTENANT)
    return ronde


# --------------------------------------------------------------------------- #
# Groupes et calendrier
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("nb", [12, 13, 15, 16])
def test_groupes_aussi_egaux_que_possible(nb):
    groupes = Q.tirer_groupes(list(range(1, nb + 1)), random.Random(3))
    assert sorted(groupes["A"] + groupes["B"]) == list(range(1, nb + 1))
    assert len(groupes["A"]) - len(groupes["B"]) in (0, 1)


def test_tirage_des_groupes_au_hasard():
    tirages = {tuple(Q.tirer_groupes(list(range(1, 17)), random.Random(g))["A"]) for g in range(10)}
    assert len(tirages) > 1


@pytest.mark.parametrize("nb", [4, 6, 7, 8])
def test_chacun_rencontre_tous_les_autres_une_fois(nb):
    ids = list(range(1, nb + 1))
    rondes = Q.tournante(ids)
    paires = [frozenset(p) for ronde in rondes for p in ronde]
    assert sorted(paires, key=sorted) == sorted((frozenset(c) for c in combinations(ids, 2)), key=sorted)
    for ronde in rondes:  # une équipe joue au plus une fois par ronde
        joueurs = [i for p in ronde for i in p]
        assert len(joueurs) == len(set(joueurs))


def test_groupe_impair_une_equipe_exemptee_par_ronde():
    rondes = Q.tournante(list(range(1, 8)))
    assert len(rondes) == 7
    exemptees = [set(range(1, 8)) - {i for p in r for i in p} for r in rondes]
    assert all(len(e) == 1 for e in exemptees)
    assert set().union(*exemptees) == set(range(1, 8))  # chacune une fois


def test_16_equipes_7_rondes_de_8_matchs():
    etat = qualifs(16)
    assert etat["statut"] == Q.EN_COURS
    assert etat["nombre_de_rondes"] == 7
    assert all(len(r) == 8 for r in etat["calendrier"])
    assert all(r == [] for r in etat["exemptes"])
    for ronde in etat["calendrier"]:
        for match in ronde:
            groupe = etat["groupes"][match["groupe"]]
            assert match["equipe_a"] in groupe and match["equipe_b"] in groupe


def test_15_equipes_groupes_de_8_et_7():
    etat = qualifs(15)
    assert sorted(len(ids) for ids in etat["groupes"].values()) == [7, 8]
    assert etat["nombre_de_rondes"] == 7
    assert all(len(e) == 1 for e in etat["exemptes"])  # l'équipe de trop du groupe de 7


def test_les_capitaines_alternent_pour_creer_la_partie():
    etat = qualifs(16)
    creations = {i: 0 for i in range(1, 17)}
    for ronde in etat["calendrier"]:
        for match in ronde:
            creations[match["equipe_a"]] += 1
    # 7 matchs par équipe : 3 ou 4 parties créées chacune
    assert set(creations.values()) <= {3, 4}


def test_moins_de_12_equipes_refuse():
    tournoi = tournoi_inscription(11)
    etat = Q.nouvelles_qualifs(tournoi, tournoi["equipes"], attente=[], par=ADMIN, maintenant=MAINTENANT,
                               delai_confirmation=1, fin_confirmation=MAINTENANT)
    etat["confirmation"]["terminee"] = True
    with pytest.raises(Q.ErreurQualifs, match="au moins 12"):
        Q.demarrer(etat, random.Random(1), par=ADMIN, maintenant=MAINTENANT)


def test_lancement_refuse_pendant_la_validation():
    tournoi = tournoi_inscription(16)
    etat = Q.nouvelles_qualifs(tournoi, tournoi["equipes"], attente=[], par=ADMIN, maintenant=MAINTENANT,
                               delai_confirmation=10, fin_confirmation=MAINTENANT)
    with pytest.raises(Q.ErreurQualifs, match="valider"):
        Q.demarrer(etat, random.Random(1), par=ADMIN, maintenant=MAINTENANT)


# --------------------------------------------------------------------------- #
# Parties privées
# --------------------------------------------------------------------------- #

def test_noms_des_parties_tomato_deux_chiffres_differents():
    noms = Q.noms_pp(8, random.Random(5))
    assert len(set(noms)) == 8
    for nom in noms:
        assert nom.startswith("tomato_") and len(nom) == len("tomato_") + 2 and 10 <= int(nom[7:]) <= 99


def test_ronde_mot_de_passe_egal_au_nom_et_pas_les_noms_de_la_ronde_d_avant():
    etat = qualifs(16)
    rng = random.Random(2)
    premiere = jouer_ronde(etat, rng)
    seconde = Q.nouvelle_ronde(etat, rng, MAINTENANT)
    assert all(m["pp"]["mot_de_passe"] == m["pp"]["nom"] for m in seconde["matchs"])
    assert not {m["pp"]["nom"] for m in premiere["matchs"]} & {m["pp"]["nom"] for m in seconde["matchs"]}


# --------------------------------------------------------------------------- #
# Scores
# --------------------------------------------------------------------------- #

def _match_a_valider(etat: dict) -> dict:
    match = Q.nouvelle_ronde(etat, random.Random(1), MAINTENANT)["matchs"][0]
    L.ouvrir_declarations(match)
    return match


def test_declarations_identiques_valident_le_match():
    etat = qualifs()
    match = _match_a_valider(etat)
    a, b = match["equipe_a"], match["equipe_b"]
    assert Q.declarer_score(match, a, 3, 1, par="x", maintenant=MAINTENANT) == L.DECLARATION_EN_ATTENTE
    assert Q.declarer_score(match, b, 1, 3, par="y", maintenant=MAINTENANT) == L.DECLARATION_VALIDEE
    assert match["statut"] == L.MATCH_TERMINE and match["vainqueur"] == a
    assert match["score"] == {"equipe_a": 3, "equipe_b": 1}


def test_declarations_differentes_desaccord():
    etat = qualifs()
    match = _match_a_valider(etat)
    Q.declarer_score(match, match["equipe_a"], 3, 1, par="x", maintenant=MAINTENANT)
    assert Q.declarer_score(match, match["equipe_b"], 3, 1, par="y", maintenant=MAINTENANT) == L.DECLARATION_DESACCORD
    assert match["statut"] == L.MATCH_A_VALIDER


def test_pas_d_egalite():
    etat = qualifs()
    match = _match_a_valider(etat)
    with pytest.raises(Q.ErreurQualifs, match="égalité"):
        Q.declarer_score(match, match["equipe_a"], 2, 2, par="x", maintenant=MAINTENANT)


def test_saisie_admin_puis_correction():
    etat = qualifs()
    match = Q.nouvelle_ronde(etat, random.Random(1), MAINTENANT)["matchs"][0]
    Q.saisir_score(match, match["equipe_b"], 4, 2, par=ADMIN, maintenant=MAINTENANT)
    assert match["score"] == {"equipe_a": 2, "equipe_b": 4} and match["source_resultat"] == L.SOURCE_ADMIN
    with pytest.raises(Q.ErreurQualifs, match="qualif_corriger"):
        Q.saisir_score(match, match["equipe_a"], 1, 0, par=ADMIN, maintenant=MAINTENANT)
    ancien = Q.corriger_score(match, match["equipe_a"], 1, 0, par=ADMIN, maintenant=MAINTENANT)
    assert ancien == {"equipe_a": 2, "equipe_b": 4}
    assert match["vainqueur"] == match["equipe_a"] and len(match["corrections"]) == 1
    assert Q.statistiques(etat)[match["equipe_a"]]["points"] == 1
    assert Q.statistiques(etat)[match["equipe_b"]]["points"] == 0


# --------------------------------------------------------------------------- #
# Classement et départage
# --------------------------------------------------------------------------- #

def _etat_groupe(ids: list[int], tirage: dict[int, float] | None = None) -> dict:
    """Un groupe A à la main, avec des matchs ajoutés par `_match`."""
    equipes = {str(i): {"id": i, "nom": f"E{i}", "capitaine_id": str(i), "joueurs": []} for i in ids}
    return {"equipes": equipes, "groupes": {"A": ids, "B": []}, "rondes": [{"numero": 1, "matchs": []}],
            "tirage": {str(i): (tirage or {}).get(i, 0.5) for i in ids}}


def _match(etat: dict, gagnant: int, perdant: int, buts_g: int = 1, buts_p: int = 0) -> None:
    etat["rondes"][0]["matchs"].append({"equipe_a": gagnant, "equipe_b": perdant, "statut": L.MATCH_TERMINE,
                                        "score": {"equipe_a": buts_g, "equipe_b": buts_p}, "vainqueur": gagnant})


def ordre(etat: dict) -> list[int]:
    return [s["id"] for s in Q.classement_groupe(etat, "A")]


def test_classement_par_points():
    etat = _etat_groupe([1, 2, 3])
    _match(etat, 2, 1)
    _match(etat, 2, 3)
    _match(etat, 3, 1)
    assert ordre(etat) == [2, 3, 1]


def test_confrontation_directe_avant_la_difference_de_buts():
    etat = _etat_groupe([1, 2, 3, 4])
    _match(etat, 1, 2, 1, 0)   # 1 bat 2 de justesse
    _match(etat, 1, 3, 1, 0)
    _match(etat, 2, 3, 9, 0)   # 2 : énorme différence de buts
    _match(etat, 2, 4, 9, 0)
    _match(etat, 4, 1, 1, 0)
    _match(etat, 3, 4, 1, 0)
    # 1 et 2 : 2 points ; 1 a battu 2 → devant malgré la différence de buts. Pareil pour 3 et 4 (1 point).
    assert ordre(etat) == [1, 2, 3, 4]
    assert [s["confrontations"] for s in Q.classement_groupe(etat, "A")] == [1, 0, 1, 0]


def test_confrontations_egales_entre_trois_equipes_difference_de_buts():
    etat = _etat_groupe([1, 2, 3])
    _match(etat, 1, 2, 1, 0)
    _match(etat, 2, 3, 9, 0)
    _match(etat, 3, 1, 2, 0)
    # 1 point chacun, 1 point chacun entre eux : différence de buts (2 : +8, 3 : -7, 1 : -1).
    assert ordre(etat) == [2, 1, 3]


def test_difference_de_buts_puis_buts_marques_puis_tirage():
    etat = _etat_groupe([1, 2, 3, 4], tirage={3: 0.1, 4: 0.9})
    _match(etat, 1, 2, 5, 0)   # 1 : +5
    _match(etat, 2, 1, 1, 0)   # 1 et 2 : 1 point, 1-1 entre eux ; 1 : +4, 2 : -4
    assert ordre(etat)[:2] == [1, 2]
    etat = _etat_groupe([1, 2, 3, 4], tirage={3: 0.1, 4: 0.9})
    _match(etat, 3, 1, 3, 2)   # 3 : +1, 3 buts
    _match(etat, 4, 2, 2, 1)   # 4 : +1, 2 buts
    assert ordre(etat)[:2] == [3, 4]
    etat = _etat_groupe([1, 2, 3, 4], tirage={3: 0.9, 4: 0.1})
    _match(etat, 3, 1, 2, 1)
    _match(etat, 4, 2, 2, 1)   # tout pareil : le tirage au sort (le plus petit devant)
    assert ordre(etat)[:2] == [4, 3]


def test_fin_4_qualifies_par_groupe_et_liste_d_attente():
    etat = qualifs(16)
    rng = random.Random(4)
    for _ in range(etat["nombre_de_rondes"]):
        jouer_ronde(etat, rng, gagnant=lambda m: min(m["equipe_a"], m["equipe_b"]))  # le plus petit id gagne
    Q.terminer(etat, MAINTENANT)
    assert etat["statut"] == Q.TERMINEES
    for groupe in Q.GROUPES:
        assert etat["qualifies"][groupe] == sorted(etat["groupes"][groupe])[:4]
    assert len(Q.ids_qualifies(etat)) == 8
    attente = etat["attente_tournoi"]
    assert len(attente) == 8 and not set(attente) & set(Q.ids_qualifies(etat))
    # Les 5es des deux groupes d'abord, puis les 6es…
    cinquiemes = {sorted(etat["groupes"][g])[4] for g in Q.GROUPES}
    assert set(attente[:2]) == cinquiemes


def test_correction_apres_la_fin_peut_changer_les_qualifies():
    etat = qualifs(12)
    rng = random.Random(4)
    for _ in range(etat["nombre_de_rondes"]):
        jouer_ronde(etat, rng, gagnant=lambda m: min(m["equipe_a"], m["equipe_b"]))
    Q.terminer(etat, MAINTENANT)
    assert not Q.recalculer_qualifies(etat)
    groupe = sorted(etat["groupes"]["A"])
    quatrieme, cinquieme = groupe[3], groupe[4]
    match = next(m for r in etat["rondes"] for m in r["matchs"] if {m["equipe_a"], m["equipe_b"]} == {quatrieme, cinquieme})
    Q.corriger_score(match, cinquieme, 5, 0, par=ADMIN, maintenant=MAINTENANT)
    assert Q.recalculer_qualifies(etat)
    assert cinquieme in etat["qualifies"]["A"] and quatrieme not in etat["qualifies"]["A"]


def test_arret_annule_les_matchs_en_cours():
    etat = qualifs()
    ronde = Q.nouvelle_ronde(etat, random.Random(1), MAINTENANT)
    Q.saisir_score(ronde["matchs"][0], ronde["matchs"][0]["equipe_a"], 1, 0, par=ADMIN, maintenant=MAINTENANT)
    Q.arreter(etat, par=ADMIN, maintenant=MAINTENANT)
    assert etat["statut"] == Q.ARRETEES and not Q.est_active(etat)
    assert [m["statut"] for m in ronde["matchs"]][:2] == [L.MATCH_TERMINE, L.MATCH_ANNULE]
    with pytest.raises(Q.ErreurQualifs):
        Q.arreter(etat, par=ADMIN, maintenant=MAINTENANT)


def test_equipes_pour_le_tournoi_avec_les_joueurs_a_jour():
    etat = qualifs(16)
    etat["qualifies"] = {"A": [1, 2, 3, 4], "B": [9, 10, 11, 12]}
    etat["attente_tournoi"] = [5, 13, 6, 14]
    tournoi = tournoi_inscription(16)
    tournoi["equipes"][0]["nom"] = "Nouveau nom"
    qualifies, attente = Q.equipes_pour_tournoi(tournoi, etat)
    assert [e["id"] for e in qualifies] == [1, 2, 3, 4, 9, 10, 11, 12]
    assert qualifies[0]["nom"] == "Nouveau nom"
    assert [e["id"] for e in attente] == [5, 13, 6, 14]
