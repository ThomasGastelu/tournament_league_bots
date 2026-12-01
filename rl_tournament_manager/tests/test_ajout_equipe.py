"""/start_tournament_add_team : ajouter une équipe quand le nombre d'équipes est impair (ex. 7)."""

import asyncio
import random
from pathlib import Path

import pytest

from bot_tournament_manager import logique as L
from bot_tournament_manager import messages as M
from bot_tournament_manager.deroulement import GestionnaireTournois
from bot_tournament_manager.stockage import Stockage

from .outils import ADMIN, SERVEUR, FausseMessagerie, ecrire_inscription, faux_pp, tournoi_inscription

TID = "1571169059024928818"
NOUVEAUX = [("5001", "nouveau_cap"), ("5002", "nouveau_mate")]


def creer(tmp_path: Path, tournoi: dict | None = None):
    ecrire_inscription(tmp_path / "inscriptions", tournoi or tournoi_inscription(7, TID))
    stockage = Stockage(tmp_path / "inscriptions", tmp_path / "data")
    messagerie = FausseMessagerie(declaration_auto=True)
    g = GestionnaireTournois(stockage, messagerie, pause_entre_rondes=0, delai_declaration=0,
                             generer_pp=faux_pp, rng=random.Random(1))
    messagerie.gestionnaire = g
    return g, stockage, messagerie


def joueurs(equipe_id: int) -> list[str]:
    return [str(1000 + equipe_id * 10), str(1000 + equipe_id * 10 + 1)]


async def init_toutes_validees(g, nb: int = 7) -> dict:
    """/start_tournament_init puis toutes les équipes valident (fin du délai tout de suite)."""
    await g.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=30)
    for equipe_id in range(1, nb + 1):
        await g.valider_participation(TID, equipe_id, par=joueurs(equipe_id)[0])
    await asyncio.wait_for(g.attendre_confirmation(TID), 2)
    return g.stockage.charger_init(TID)


def test_init_accepte_7_equipes_mais_le_lancement_propose_l_ajout(tmp_path):
    async def scenario():
        g, _, messagerie = creer(tmp_path)
        init = await init_toutes_validees(g)
        with pytest.raises(L.ErreurTournoi, match="start_tournament_add_team"):
            await g.demarrer(TID, 1, serveur_id=SERVEUR, lance_par=ADMIN)
        await g.fermer()
        return init, messagerie

    init, messagerie = asyncio.run(scenario())
    assert len(init["equipes"]) == 7 and init["confirmation"]["terminee"]
    assert any("start_tournament_add_team" in t for t in messagerie.journaux)


def test_ajouter_une_8e_equipe_puis_lancer_le_tournoi(tmp_path):
    async def scenario():
        g, stockage, messagerie = creer(tmp_path)
        await init_toutes_validees(g)
        init, equipe, notes = await g.ajouter_equipe(TID, serveur_id=SERVEUR, par=ADMIN, nom="Renfort",
                                                     joueurs=NOUVEAUX)
        etat = await g.demarrer(TID, 2, serveur_id=SERVEUR, lance_par=ADMIN)
        await asyncio.wait_for(g.attendre(TID), 5)
        return init, equipe, notes, etat, stockage.charger_etat(TID), messagerie

    init, equipe, notes, etat, fin, messagerie = asyncio.run(scenario())
    assert equipe["id"] == 8 and equipe["capitaine_id"] == "5001"
    assert [j["pseudo"] for j in equipe["joueurs"]] == ["nouveau_cap", "nouveau_mate"]
    assert init["confirmation"]["validees"]["8"]["par"] == ADMIN
    assert init["ajoutees"][0]["id"] == 8
    # Accès au salon, MP, message dans le salon et dans LOG_CHANNEL.
    assert (("5001", None) in messagerie.acces_salon) and (("5002", None) in messagerie.acces_salon)
    assert "ajouté ton équipe **Renfort**" in messagerie.mps_de("5002")[0]
    assert any("Renfort" in texte for _, texte, _ in messagerie.messages_salons)
    assert any("a ajouté l'équipe **Renfort**" in t for t in messagerie.journaux)
    assert any("accès au salon" in n for n in notes)
    # Le tournoi se joue avec 8 équipes, la nouvelle comprise.
    assert etat["nb_zones"] == 4 and "8" in etat["equipes"]
    assert fin["statut"] == L.TERMINE and fin["equipes"]["8"]["matchs_joues"] == 2
    assert len(messagerie.mps_de("5001")) > 1  # MP de ses matchs, comme les autres équipes


def test_ajout_refuse_si_le_nombre_d_equipes_est_deja_pair(tmp_path):
    async def scenario():
        g, _, _ = creer(tmp_path, tournoi_inscription(8, TID))
        await init_toutes_validees(g, 8)
        with pytest.raises(L.ErreurTournoi, match="nombre pair"):
            await g.ajouter_equipe(TID, serveur_id=SERVEUR, par=ADMIN, nom="Renfort", joueurs=NOUVEAUX)
        await g.fermer()

    asyncio.run(scenario())


def test_ajout_refuse_sans_init_ou_apres_le_lancement(tmp_path):
    async def scenario():
        g, _, _ = creer(tmp_path)
        with pytest.raises(L.ErreurTournoi, match="start_tournament_init"):
            await g.ajouter_equipe(TID, serveur_id=SERVEUR, par=ADMIN, nom="Renfort", joueurs=NOUVEAUX)
        await init_toutes_validees(g)
        await g.ajouter_equipe(TID, serveur_id=SERVEUR, par=ADMIN, nom="Renfort", joueurs=NOUVEAUX)
        await g.demarrer(TID, 3, serveur_id=SERVEUR, lance_par=ADMIN)
        with pytest.raises(L.ErreurTournoi, match="déjà lancé"):
            await g.ajouter_equipe(TID, serveur_id=SERVEUR, par=ADMIN, nom="Autre", joueurs=[("6001", "x")])
        await g.fermer()

    asyncio.run(scenario())


def test_ajout_refuse_un_joueur_deja_inscrit_un_nom_pris_ou_un_mauvais_nombre_de_joueurs(tmp_path):
    tournoi = tournoi_inscription(7, TID)
    init = L.etat_init(tournoi, L.equipes_participantes(tournoi, pair=False), par=ADMIN, maintenant="t")
    with pytest.raises(L.ErreurTournoi, match="Déjà dans une équipe"):
        L.ajouter_equipe(init, tournoi, nom="Renfort", joueurs=[(joueurs(3)[1], "mate3"), ("5002", "b")],
                         par=ADMIN, maintenant="t")
    with pytest.raises(L.ErreurTournoi, match="s'appelle déjà"):
        L.ajouter_equipe(init, tournoi, nom="equipe2", joueurs=NOUVEAUX, par=ADMIN, maintenant="t")
    with pytest.raises(L.ErreurTournoi, match="2\\*\\* joueurs par équipe"):
        L.ajouter_equipe(init, tournoi, nom="Renfort", joueurs=NOUVEAUX[:1], par=ADMIN, maintenant="t")
    with pytest.raises(L.ErreurTournoi, match="deux fois"):
        L.ajouter_equipe(init, tournoi, nom="Renfort", joueurs=[NOUVEAUX[0], NOUVEAUX[0]], par=ADMIN, maintenant="t")
    assert len(init["equipes"]) == 7 and "ajoutees" not in init  # rien n'a changé


def test_l_id_de_l_equipe_ajoutee_ne_reprend_aucun_id_du_fichier_d_inscription(tmp_path):
    tournoi = tournoi_inscription(9, TID)
    tournoi["equipes"][7]["statut"] = "annulee"  # équipes 8 et 9 hors du tournoi
    tournoi["equipes"][8]["statut"] = "annulee"
    init = L.etat_init(tournoi, L.equipes_participantes(tournoi, pair=False), par=ADMIN, maintenant="t")
    equipe = L.ajouter_equipe(init, tournoi, nom="Renfort", joueurs=NOUVEAUX, par=ADMIN, maintenant="t")
    assert equipe["id"] == 10
    # Au lancement, l'équipe vient du fichier de /start_tournament_init (pas du fichier d'inscription).
    lancement = L.equipes_du_lancement(tournoi, init)
    assert [e["id"] for e in lancement] == [1, 2, 3, 4, 5, 6, 7, 10]
    assert lancement[-1]["nom"] == "Renfort"


def test_ajout_pendant_le_delai_compte_comme_valide_et_apparait_dans_le_status(tmp_path):
    async def scenario():
        g, stockage, _ = creer(tmp_path)
        await g.initialiser(TID, serveur_id=SERVEUR, par=ADMIN, delai_confirmation=30)
        init, _, _ = await g.ajouter_equipe(TID, serveur_id=SERVEUR, par=ADMIN, nom="Renfort", joueurs=NOUVEAUX)
        reponse = M.reponse_ajout_equipe(init, init["equipes"]["8"], [])
        await g.fermer()
        return stockage.charger_init(TID), reponse

    init, reponse = asyncio.run(scenario())
    assert L.confirmation_en_cours(init) and "peuvent encore valider" in reponse
    bilan = L.bilan_validations(init)
    assert [e["id"] for e in bilan["validees"]] == [8]
    texte = M.embeds_init_status(init, bilan)[0].description
    assert "**Renfort** ➕" in texte and "ajoutée par un admin" in texte
