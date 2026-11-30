"""Déroulement des qualifs (qualifs.py) avec une fausse messagerie : validation, rondes, MP, scores, fin,
puis /start_tournament_init avec les qualifiés."""

from __future__ import annotations

import asyncio
import functools
import random

import pytest

from bot_tournament_manager import logique as L
from bot_tournament_manager import logique_qualifs as Q
from bot_tournament_manager.deroulement import GestionnaireTournois
from bot_tournament_manager.qualifs import GestionnaireQualifs
from bot_tournament_manager.stockage import Stockage

from .outils import ADMIN, SERVEUR, FausseMessagerie, attendre_que, ecrire_inscription, tournoi_inscription

TID = "1571169059024928818"


def asynchrone(test):
    """Les tests du bot tournent sans plugin pytest : asyncio.run autour du scénario."""
    @functools.wraps(test)
    def lancer(*args, **kwargs):
        return asyncio.run(asyncio.wait_for(test(*args, **kwargs), 30))
    return lancer


class JoueursAuto(FausseMessagerie):
    """Les joueurs répondent tout seuls aux boutons des qualifs : validation de participation, clic
    « Partie privée créée », déclaration du score (le plus petit id gagne 3-1). `refusent` : équipes qui
    ne valident pas ; `desaccord` : (ronde, match) où les capitaines ne déclarent pas le même score."""

    def __init__(self, refusent: set[int] = frozenset(), desaccord: set[tuple[int, int]] = frozenset(),
                 clic: bool = True, **kwargs) -> None:
        super().__init__(clic_auto=False, **kwargs)
        self.qualifs: GestionnaireQualifs | None = None
        self.refusent = set(refusent)
        self.desaccord = set(desaccord)
        self.clic = clic

    async def mp(self, etat, joueur_id, texte, secours=None, declaration=None, pp_creee=None, confirmation=None,
                 qualif=None) -> bool:
        await super().mp(etat, joueur_id, texte, secours, declaration, pp_creee, confirmation, qualif)
        if qualif and self.qualifs is not None:
            self._lancer(self._repondre(etat, joueur_id, qualif))
        return True

    async def _repondre(self, etat, joueur_id, qualif) -> None:
        q = self.qualifs
        try:
            if qualif[0] == "conf" and qualif[1] not in self.refusent:
                await q.valider_participation(etat["tournoi_id"], qualif[1], par=joueur_id)
            elif qualif[0] == "pp" and self.clic:
                await q.signaler_pp_creee(etat["tournoi_id"], qualif[1], qualif[2], par=joueur_id)
            elif qualif[0] == "score":
                _, numero, match_numero, equipe_id = qualif
                actuel = q.stockage.charger_qualifs(etat["tournoi_id"])
                match = Q.trouver_match(Q.trouver_ronde(actuel, numero), match_numero)
                gagnant = min(match["equipe_a"], match["equipe_b"])
                pour, contre = (3, 1) if equipe_id == gagnant else (1, 3)
                if (numero, match_numero) in self.desaccord and equipe_id != gagnant:
                    pour, contre = 3, 1
                await q.declarer_score(etat["tournoi_id"], numero, match_numero, equipe_id, pour, contre,
                                       par=joueur_id)
        except L.ErreurTournoi:
            pass


@pytest.fixture
def monde(tmp_path):
    def creer(nb_equipes=16, attente=0, **kwargs):
        tournoi = tournoi_inscription(nb_equipes + attente, equipes_max=nb_equipes)
        for equipe in tournoi["equipes"][nb_equipes:]:
            equipe["statut"] = L.LISTE_ATTENTE
        ecrire_inscription(tmp_path / "inscriptions", tournoi)
        stockage = Stockage(tmp_path / "inscriptions", tmp_path / "donnees")
        messagerie = JoueursAuto(**kwargs)
        q = GestionnaireQualifs(stockage, messagerie, pause_entre_rondes=0, rappel_clic_pp=0.05,
                                attente_clic_pp_max=0.1, delai_declaration=0, rng=random.Random(7))
        messagerie.qualifs = q
        g = GestionnaireTournois(stockage, messagerie, pause_entre_rondes=0, delai_declaration=0)
        messagerie.gestionnaire = g
        return q, g, messagerie
    return creer


async def init_et_lancer(q, delai=0.002):
    await q.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=delai)
    await asyncio.wait_for(q.attendre_confirmation(TID), 5)
    return await q.demarrer(TID, serveur_id=SERVEUR, par=ADMIN)


@asynchrone
async def test_qualifs_completes_puis_tournoi_avec_les_qualifies(monde):
    q, g, messagerie = monde(16, attente=2)
    await init_et_lancer(q)
    await asyncio.wait_for(q.attendre(TID), 10)
    etat = q.stockage.charger_qualifs(TID)
    assert etat["statut"] == Q.TERMINEES
    assert len(etat["rondes"]) == 7
    assert all(m["source_resultat"] == L.SOURCE_DECLARATIONS for r in etat["rondes"] for m in r["matchs"])
    # Le plus petit id gagne toujours : les 4 plus petits de chaque groupe passent.
    for groupe in Q.GROUPES:
        assert etat["qualifies"][groupe] == sorted(etat["groupes"][groupe])[:4]
    # Un récap public par ronde + les groupes au lancement + la fin.
    assert len(messagerie.resultats_rondes) == 1 + 7 + 1
    assert any("terminées" in t for t in messagerie.journaux)

    # /start_tournament_init : les 8 qualifiés valident, les non-qualifiés sont en liste d'attente,
    # le salon des qualifs est repris sans les éliminés.
    salon = etat["salon_discussion_id"]
    nb_salons = len(messagerie.salons_crees)
    init = await g.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=10)
    assert sorted(int(i) for i in init["equipes"]) == sorted(Q.ids_qualifies(etat))
    assert [e["id"] for e in init["confirmation"]["attente"]] == etat["attente_tournoi"]
    assert init["salon_discussion_id"] == salon and init["salon_reutilise"]
    assert len(messagerie.salons_crees) == nb_salons
    elimines = {j["id"] for e in etat["equipes"].values() if e["id"] not in Q.ids_qualifies(etat)
                for j in e["joueurs"]}
    assert elimines <= {retire for _, retire in messagerie.acces_salon if retire}
    # La validation du tournoi repart (bouton « Valider ma participation » du tournoi).
    assert {e for _, e in messagerie.boutons_confirmation} == set(Q.ids_qualifies(etat))
    await g.fermer()


@asynchrone
async def test_mp_de_chaque_match_et_score_demande_aux_seuls_capitaines(monde):
    q, _, messagerie = monde(12)
    etat = await init_et_lancer(q)
    await attendre_que(lambda: q.stockage.charger_qualifs(TID)["rondes"]
                       and L.ronde_complete(q.stockage.charger_qualifs(TID)["rondes"][0]))
    etat = q.stockage.charger_qualifs(TID)
    ronde = etat["rondes"][0]
    for match in ronde["matchs"]:
        cap_a, cap_b = Q.capitaines(etat, match)
        assert (cap_a, ("pp", 1, match["numero"])) in messagerie.boutons_qualifs
        scores = [j for j, b in messagerie.boutons_qualifs if b == ("score", 1, match["numero"], match["equipe_a"])
                  or b == ("score", 1, match["numero"], match["equipe_b"])]
        assert sorted(scores) == sorted([cap_a, cap_b])
        # Les autres joueurs reçoivent le nom et le mot de passe au clic.
        for equipe_id in (match["equipe_a"], match["equipe_b"]):
            for joueur in Q.equipe(etat, equipe_id)["joueurs"]:
                if joueur["id"] != cap_a:
                    assert any(match["pp"]["nom"] in t and "a créé la partie" in t for t in messagerie.mps_de(joueur["id"]))
    await q.arreter(TID, serveur_id=SERVEUR, par=ADMIN)
    await q.fermer()


@asynchrone
async def test_desaccord_alerte_puis_score_admin_fait_avancer(monde):
    q, _, messagerie = monde(12, desaccord={(1, 1)})
    await init_et_lancer(q)
    await attendre_que(lambda: messagerie.alertes)
    etat = q.stockage.charger_qualifs(TID)
    match = etat["rondes"][0]["matchs"][0]
    assert match["statut"] == L.MATCH_A_VALIDER
    assert "qualif_score" in messagerie.titres_alertes()[0]
    await q.saisir_score(TID, 1, match["equipe_b"], 2, 0, serveur_id=SERVEUR, par=ADMIN)
    await attendre_que(lambda: len(q.stockage.charger_qualifs(TID)["rondes"]) >= 2)
    etat = q.stockage.charger_qualifs(TID)
    assert etat["rondes"][0]["matchs"][0]["vainqueur"] == match["equipe_b"]
    await q.arreter(TID, serveur_id=SERVEUR, par=ADMIN)
    await q.fermer()


@asynchrone
async def test_sans_clic_rappel_puis_alerte_et_le_score_est_demande_quand_meme(monde):
    q, _, messagerie = monde(12, clic=False)
    await init_et_lancer(q)
    await attendre_que(lambda: q.stockage.charger_qualifs(TID)["rondes"]
                       and L.ronde_complete(q.stockage.charger_qualifs(TID)["rondes"][0]))
    assert any("Rappel" in t for _, t in messagerie.mps)
    assert any("Partie privée créée" in t for t in messagerie.titres_alertes())
    await q.arreter(TID, serveur_id=SERVEUR, par=ADMIN)
    await q.fermer()


@asynchrone
async def test_liste_d_attente_monte_si_une_equipe_ne_valide_pas(monde):
    q, _, messagerie = monde(12, attente=1, refusent={3})
    await q.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=0.002)
    await asyncio.wait_for(q.attendre_confirmation(TID), 5)
    etat = q.stockage.charger_qualifs(TID)
    assert "3" not in etat["equipes"] and "13" in etat["equipes"]
    assert etat["confirmation"]["perdues"] == [3] and etat["confirmation"]["promues"] == [13]


@asynchrone
async def test_moins_de_12_equipes_refuse_des_l_init(monde):
    q, _, _ = monde(10, attente=1)
    with pytest.raises(Q.ErreurQualifs, match="au moins 12"):
        await q.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=1)


@asynchrone
async def test_qualif_fin_arrete_tout_et_previent(monde):
    q, g, messagerie = monde(12, clic=False)
    await init_et_lancer(q)
    await attendre_que(lambda: q.stockage.charger_qualifs(TID)["rondes"])
    await q.arreter(TID, serveur_id=SERVEUR, par=ADMIN)
    etat = q.stockage.charger_qualifs(TID)
    assert etat["statut"] == Q.ARRETEES and etat["qualifies"] == {}
    assert any("arrêtées" in t for _, t in messagerie.mps)
    assert not q.est_actif(TID)
    # Plus de qualifs actives : /start_tournament_init repart des inscriptions.
    init = await g.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=10)
    assert len(init["equipes"]) == 12 and not init.get("depuis_qualifs")
    await g.fermer()
    await q.fermer()


@asynchrone
async def test_start_tournament_init_refuse_pendant_les_qualifs(monde):
    q, g, _ = monde(12, clic=False)
    await init_et_lancer(q)
    with pytest.raises(L.ErreurTournoi, match="qualifs"):
        await g.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=10)
    await q.arreter(TID, serveur_id=SERVEUR, par=ADMIN)
    await q.fermer()


@asynchrone
async def test_relancer_qualif_init_archive_les_anciennes(monde):
    q, _, messagerie = monde(12)
    await q.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=10)
    with pytest.raises(Q.ErreurQualifs, match="qualif_fin"):
        await q.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=10)
    await q.arreter(TID, serveur_id=SERVEUR, par=ADMIN)
    await q.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=10)
    assert len(list(q.stockage.dossier_archives_qualifs.glob(f"{TID}_*.json"))) == 1
    assert len(messagerie.salons_crees) == 1  # le salon des anciennes qualifs est repris
    await q.arreter(TID, serveur_id=SERVEUR, par=ADMIN)
    await q.fermer()


@asynchrone
async def test_reset_tournament_rl_ne_touche_pas_aux_qualifs(monde):
    q, g, _ = monde(12)
    await init_et_lancer(q)
    await asyncio.wait_for(q.attendre(TID), 10)
    await g.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=10)
    await g.reinitialiser(TID, serveur_id=SERVEUR, par=ADMIN, garder_salon=True)
    assert q.stockage.charger_qualifs(TID)["statut"] == Q.TERMINEES
    assert q.stockage.charger_init(TID) is None
    await g.fermer()


@asynchrone
async def test_correction_d_un_score_previent_et_recalcule(monde):
    q, _, messagerie = monde(12)
    await init_et_lancer(q)
    await asyncio.wait_for(q.attendre(TID), 10)
    etat = q.stockage.charger_qualifs(TID)
    match = etat["rondes"][0]["matchs"][0]
    perdant = max(match["equipe_a"], match["equipe_b"])
    etat, match, ancien, _ = await q.corriger_score(TID, 1, 1, perdant, 4, 0, serveur_id=SERVEUR, par=ADMIN)
    assert match["vainqueur"] == perdant
    assert any("corrigé" in t for t in messagerie.journaux)


@asynchrone
async def test_reprise_apres_redemarrage(monde, tmp_path):
    q, _, messagerie = monde(12, clic=False)
    await init_et_lancer(q)
    await attendre_que(lambda: q.stockage.charger_qualifs(TID)["rondes"])
    await q.fermer()
    assert q.stockage.charger_qualifs(TID)["statut"] == Q.EN_COURS
    messagerie.clic = True
    nouveau = GestionnaireQualifs(q.stockage, messagerie, pause_entre_rondes=0, rappel_clic_pp=0.05,
                                  attente_clic_pp_max=0.1, delai_declaration=0, rng=random.Random(1))
    messagerie.qualifs = nouveau
    assert nouveau.reprendre() == [f"{TID} (qualifs)"]
    await asyncio.wait_for(nouveau.attendre(TID), 10)
    assert nouveau.stockage.charger_qualifs(TID)["statut"] == Q.TERMINEES


@asynchrone
async def test_mode_simulation_joue_les_qualifs_tout_seul(tmp_path):
    from bot_tournament_manager.simulation import Simulation

    tournoi = tournoi_inscription(12)
    ecrire_inscription(tmp_path / "inscriptions", tournoi)
    stockage = Stockage(tmp_path / "inscriptions", tmp_path / "donnees")
    messagerie = FausseMessagerie(clic_auto=False)
    q = GestionnaireQualifs(stockage, messagerie, pause_entre_rondes=0, delai_declaration=0, rng=random.Random(3),
                            simulation=Simulation(delai_clic=0, delai_declaration=0, rng=random.Random(3)))
    await init_et_lancer(q, delai=5)  # tout le monde valide tout seul : pas besoin d'attendre 5 minutes
    await asyncio.wait_for(q.attendre(TID), 10)
    etat = stockage.charger_qualifs(TID)
    assert etat["statut"] == Q.TERMINEES and len(Q.ids_qualifies(etat)) == 8
    await q.fermer()
