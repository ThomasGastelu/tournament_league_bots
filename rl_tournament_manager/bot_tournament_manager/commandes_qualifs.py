"""Commandes slash des qualifications (admins, réponses éphémères) : /qualif_init, /qualif_start,
/qualif_groupes, /qualif_classement, /qualif_matchs, /qualif_score, /qualif_corriger et /qualif_fin."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands, ui

from . import logique as L
from . import logique_qualifs as Q
from . import messages as M
from . import messages_qualifs as MQ
from .commandes import autocomplete_inscription, probleme_salon_discussion, repondre

if TYPE_CHECKING:
    from .qualifs import GestionnaireQualifs

log = logging.getLogger(__name__)

STATUTS = {Q.INIT: "⏳ validation des équipes", Q.EN_COURS: "🟢 en cours", Q.TERMINEES: "🏁 terminées",
           Q.ARRETEES: "🛑 arrêtées"}


def qualifs(interaction: discord.Interaction) -> GestionnaireQualifs:
    return interaction.client.qualifs  # type: ignore[attr-defined]


def _filtrer(choix: list[app_commands.Choice], actuel: str) -> list[app_commands.Choice]:
    return [c for c in choix if actuel.lower() in c.name.lower()][:25]


def _charger(interaction: discord.Interaction, tournoi_id: str | None) -> dict | None:
    if not tournoi_id:
        return None
    etat = qualifs(interaction).stockage.charger_qualifs(str(tournoi_id).strip())
    if etat is None or etat.get("serveur_id") != str(interaction.guild_id):
        return None
    return etat


# --------------------------------------------------------------------------- #
# Autocomplétion
# --------------------------------------------------------------------------- #

async def _choix_qualifs(interaction: discord.Interaction, actuel: str, statuts: tuple[str, ...]):
    choix = []
    for etat in qualifs(interaction).stockage.lister_qualifs(str(interaction.guild_id)):
        if etat.get("statut") not in statuts:
            continue
        nom = f"{etat['titre']} — {STATUTS.get(etat['statut'], etat['statut'])} ({etat['tournoi_id']})"
        choix.append(app_commands.Choice(name=nom[:100], value=etat["tournoi_id"]))
    return _filtrer(choix, actuel)


async def autocomplete_qualifs(interaction: discord.Interaction, actuel: str) -> list[app_commands.Choice[str]]:
    return await _choix_qualifs(interaction, actuel, tuple(STATUTS))


async def autocomplete_qualifs_actives(interaction: discord.Interaction,
                                       actuel: str) -> list[app_commands.Choice[str]]:
    return await _choix_qualifs(interaction, actuel, (Q.INIT, Q.EN_COURS))


async def autocomplete_qualifs_a_lancer(interaction: discord.Interaction,
                                        actuel: str) -> list[app_commands.Choice[str]]:
    return await _choix_qualifs(interaction, actuel, (Q.INIT,))


async def autocomplete_qualifs_jouees(interaction: discord.Interaction,
                                      actuel: str) -> list[app_commands.Choice[str]]:
    return await _choix_qualifs(interaction, actuel, (Q.EN_COURS, Q.TERMINEES))


def _nom_match(etat: dict, match: dict) -> str:
    return (f"Match {match['numero']} (gr. {match['groupe']}) — {Q.equipe(etat, match['equipe_a'])['nom']} vs "
            f"{Q.equipe(etat, match['equipe_b'])['nom']}")


def _ronde_choisie(interaction: discord.Interaction, etat: dict) -> dict | None:
    numero = getattr(interaction.namespace, "ronde", None)
    try:
        return Q.trouver_ronde(etat, int(numero)) if numero else Q.ronde_actuelle(etat)
    except (L.ErreurTournoi, ValueError):
        return None


async def autocomplete_match_en_cours(interaction: discord.Interaction, actuel: str) -> list[app_commands.Choice[int]]:
    """/qualif_score : matchs de la ronde en cours qui n'ont pas encore de score."""
    etat = _charger(interaction, getattr(interaction.namespace, "id_tournoi", None))
    ronde = Q.ronde_actuelle(etat) if etat else None
    if ronde is None or ronde["statut"] != L.RONDE_EN_COURS:
        return []
    choix = [app_commands.Choice(name=f"{_nom_match(etat, m)} ({MQ.STATUTS_MATCH.get(m['statut'], '')})"[:100],
                                 value=m["numero"])
             for m in ronde["matchs"] if m["statut"] not in (L.MATCH_TERMINE, L.MATCH_ANNULE)]
    return _filtrer(choix, actuel)


async def autocomplete_match_termine(interaction: discord.Interaction, actuel: str) -> list[app_commands.Choice[int]]:
    """/qualif_corriger : matchs terminés de la ronde choisie."""
    etat = _charger(interaction, getattr(interaction.namespace, "id_tournoi", None))
    ronde = _ronde_choisie(interaction, etat) if etat else None
    if ronde is None:
        return []
    choix = []
    for m in ronde["matchs"]:
        if m["statut"] == L.MATCH_TERMINE:
            score = f"{m['score']['equipe_a']}-{m['score']['equipe_b']}"
            choix.append(app_commands.Choice(name=f"{_nom_match(etat, m)} : {score}"[:100], value=m["numero"]))
    return _filtrer(choix, actuel)


async def autocomplete_gagnant(interaction: discord.Interaction, actuel: str) -> list[app_commands.Choice[int]]:
    etat = _charger(interaction, getattr(interaction.namespace, "id_tournoi", None))
    ronde = _ronde_choisie(interaction, etat) if etat else None
    numero = getattr(interaction.namespace, "match", None)
    if ronde is None or numero is None:
        return []
    try:
        match = Q.trouver_match(ronde, int(numero))
    except (L.ErreurTournoi, ValueError):
        return []
    return _filtrer([app_commands.Choice(name=f"#{i} {Q.equipe(etat, i)['nom']}"[:100], value=i)
                     for i in (match["equipe_a"], match["equipe_b"])], actuel)


# --------------------------------------------------------------------------- #
# Commandes
# --------------------------------------------------------------------------- #

def _commande(nom: str, description: str):
    """Commande admin (Gérer le serveur), sur un serveur seulement."""
    def decorer(fonction):
        fonction = app_commands.default_permissions(manage_guild=True)(fonction)
        fonction = app_commands.guild_only()(fonction)
        return app_commands.command(name=nom, description=description)(fonction)
    return decorer


@app_commands.describe(
    id_tournoi="ID du tournoi (fichier d'inscription)",
    delay="Minutes laissées aux équipes pour valider leur participation (sinon la liste d'attente avance)",
)
@app_commands.autocomplete(id_tournoi=autocomplete_inscription)
@_commande("qualif_init", "Qualifs : crée le salon et demande aux équipes inscrites de valider leur participation")
async def qualif_init(interaction: discord.Interaction, id_tournoi: str,
                      delay: app_commands.Range[int, 1, 1440]) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    probleme = probleme_salon_discussion(interaction, id_tournoi)
    if probleme:
        return await repondre(interaction, probleme)
    try:
        etat = await qualifs(interaction).initialiser(id_tournoi, serveur_id=str(interaction.guild_id),
                                                      par=str(interaction.user.id), delai_confirmation=delay)
    except L.ErreurTournoi as erreur:
        log.info("/qualif_init %s refusé (demandé par %s) : %s", id_tournoi, interaction.user, erreur)
        return await repondre(interaction, f"❌ {erreur}")
    await repondre(
        interaction,
        f"✅ Qualifs **{discord.utils.escape_markdown(etat['titre'])}** : salon <#{etat['salon_discussion_id']}> "
        f"({len(etat['equipes'])} équipes + les admins).\n"
        f"📝 Les équipes ont reçu en MP le bouton « Valider ma participation » : elles ont **{delay} min** "
        f"(jusqu'à {M.heure_discord(etat['confirmation']['fin'])}). "
        f"{len(etat['confirmation']['attente'])} équipe(s) en liste d'attente prévenue(s) en MP.\n"
        f"Après le délai : `/qualif_start id_tournoi:{etat['tournoi_id']}` (il faut au moins {Q.MIN_EQUIPES} "
        "équipes).",
    )


@app_commands.describe(id_tournoi="ID du tournoi")
@app_commands.autocomplete(id_tournoi=autocomplete_qualifs_a_lancer)
@_commande("qualif_start", "Qualifs : tire les 2 groupes, génère le calendrier et lance la première ronde")
async def qualif_start(interaction: discord.Interaction, id_tournoi: str) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        etat = await qualifs(interaction).demarrer(id_tournoi, serveur_id=str(interaction.guild_id),
                                                   par=str(interaction.user.id))
    except L.ErreurTournoi as erreur:
        log.info("/qualif_start %s refusé (demandé par %s) : %s", id_tournoi, interaction.user, erreur)
        return await repondre(interaction, f"❌ {erreur}")
    await repondre(interaction, f"✅ Qualifs lancées : {len(etat['equipes'])} équipes, "
                                f"{etat['nombre_de_rondes']} rondes. Les capitaines reçoivent les parties privées en MP.",
                   embeds=MQ.embeds_groupes(etat))


@app_commands.describe(id_tournoi="ID du tournoi")
@app_commands.autocomplete(id_tournoi=autocomplete_qualifs_jouees)
@_commande("qualif_groupes", "Qualifs : affiche la composition des groupes")
async def qualif_groupes(interaction: discord.Interaction, id_tournoi: str) -> None:
    etat = _charger(interaction, id_tournoi)
    if etat is None or not etat.get("groupes"):
        return await repondre(interaction, "❌ Pas de groupes pour ce tournoi : lance d'abord `/qualif_start`.")
    await repondre(interaction, None, embeds=MQ.embeds_groupes(etat))


@app_commands.describe(id_tournoi="ID du tournoi", groupe="A ou B (vide : les deux)")
@app_commands.choices(groupe=[app_commands.Choice(name=f"Groupe {g}", value=g) for g in Q.GROUPES])
@app_commands.autocomplete(id_tournoi=autocomplete_qualifs_jouees)
@_commande("qualif_classement", "Qualifs : classement des groupes (points et départage)")
async def qualif_classement(interaction: discord.Interaction, id_tournoi: str, groupe: str | None = None) -> None:
    etat = _charger(interaction, id_tournoi)
    if etat is None or not etat.get("groupes"):
        return await repondre(interaction, "❌ Pas de classement pour ce tournoi : lance d'abord `/qualif_start`.")
    await repondre(interaction, None, embeds=MQ.embeds_classement(etat, groupe))


@app_commands.describe(id_tournoi="ID du tournoi", ronde="Numéro de la ronde (vide : la ronde en cours)")
@app_commands.autocomplete(id_tournoi=autocomplete_qualifs_jouees)
@_commande("qualif_matchs", "Qualifs : matchs d'une ronde (scores, parties privées)")
async def qualif_matchs(interaction: discord.Interaction, id_tournoi: str,
                        ronde: app_commands.Range[int, 1, 50] | None = None) -> None:
    etat = _charger(interaction, id_tournoi)
    if etat is None or not etat.get("rondes"):
        return await repondre(interaction, "❌ Aucune ronde jouée pour ce tournoi.")
    try:
        choisie = Q.trouver_ronde(etat, ronde) if ronde else Q.ronde_actuelle(etat)
    except L.ErreurTournoi as erreur:
        return await repondre(interaction, f"❌ {erreur}")
    await repondre(interaction, None, embeds=MQ.embeds_matchs(etat, choisie))


@app_commands.describe(
    id_tournoi="ID du tournoi",
    match="Match de la ronde en cours",
    gagnant="Équipe gagnante",
    score_gagnant="Buts de l'équipe gagnante",
    score_perdant="Buts de l'équipe perdante",
)
@app_commands.autocomplete(id_tournoi=autocomplete_qualifs_actives, match=autocomplete_match_en_cours,
                           gagnant=autocomplete_gagnant)
@_commande("qualif_score", "Qualifs : saisit le résultat d'un match de la ronde en cours")
async def qualif_score(interaction: discord.Interaction, id_tournoi: str, match: int, gagnant: int,
                       score_gagnant: app_commands.Range[int, 0, 99],
                       score_perdant: app_commands.Range[int, 0, 99]) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        etat, m = await qualifs(interaction).saisir_score(id_tournoi, match, gagnant, score_gagnant, score_perdant,
                                                         serveur_id=str(interaction.guild_id),
                                                         par=str(interaction.user.id))
    except L.ErreurTournoi as erreur:
        return await repondre(interaction, f"❌ {erreur}")
    nom = discord.utils.escape_markdown(Q.equipe(etat, gagnant)["nom"])
    await repondre(interaction, f"✅ Match {m['numero']} : victoire de **{nom}** {score_gagnant}-{score_perdant} "
                                "enregistrée.")


@app_commands.describe(
    id_tournoi="ID du tournoi",
    ronde="Numéro de la ronde du match",
    match="Match à corriger",
    gagnant="Équipe gagnante",
    score_gagnant="Buts de l'équipe gagnante",
    score_perdant="Buts de l'équipe perdante",
)
@app_commands.autocomplete(id_tournoi=autocomplete_qualifs_jouees, match=autocomplete_match_termine,
                           gagnant=autocomplete_gagnant)
@_commande("qualif_corriger", "Qualifs : corrige le score d'un match déjà validé")
async def qualif_corriger(interaction: discord.Interaction, id_tournoi: str,
                          ronde: app_commands.Range[int, 1, 50], match: int, gagnant: int,
                          score_gagnant: app_commands.Range[int, 0, 99],
                          score_perdant: app_commands.Range[int, 0, 99]) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        etat, m, ancien, changes = await qualifs(interaction).corriger_score(
            id_tournoi, ronde, match, gagnant, score_gagnant, score_perdant, serveur_id=str(interaction.guild_id),
            par=str(interaction.user.id))
    except L.ErreurTournoi as erreur:
        return await repondre(interaction, f"❌ {erreur}")
    texte = (f"✅ Ronde {ronde}, match {m['numero']} : {ancien['equipe_a']}-{ancien['equipe_b']} → "
             f"{m['score']['equipe_a']}-{m['score']['equipe_b']}. Le classement est recalculé.")
    if changes:
        texte += "\n⚠️ Les qualifiés ont changé : regarde `/qualif_classement`."
    await repondre(interaction, texte)


@app_commands.describe(id_tournoi="ID du tournoi")
@app_commands.autocomplete(id_tournoi=autocomplete_qualifs_actives)
@_commande("qualif_fin", "Qualifs : arrête tout (sans qualifiés)")
async def qualif_fin(interaction: discord.Interaction, id_tournoi: str) -> None:
    etat = _charger(interaction, id_tournoi)
    if etat is None or not Q.est_active(etat):
        return await repondre(interaction, f"❌ Pas de qualifs en cours pour `{id_tournoi}` sur ce serveur.")
    await repondre(interaction,
                   f"⚠️ Arrêter les qualifs **{discord.utils.escape_markdown(etat['titre'])}** ? Les matchs en cours "
                   "sont annulés, les joueurs prévenus, et **personne n'est qualifié**. Les scores déjà joués restent "
                   "dans le fichier. Pour en refaire, relance `/qualif_init`.",
                   view=ConfirmationFin(etat["tournoi_id"]))


class ConfirmationFin(ui.View):
    def __init__(self, tournoi_id: str) -> None:
        super().__init__(timeout=120)
        self.tournoi_id = tournoi_id

    @ui.button(label="Oui, arrêter les qualifs", style=discord.ButtonStyle.danger)
    async def confirmer(self, interaction: discord.Interaction, _bouton: ui.Button) -> None:
        await interaction.response.edit_message(content="⏳ Arrêt des qualifs…", view=None)
        try:
            etat = await qualifs(interaction).arreter(self.tournoi_id, serveur_id=str(interaction.guild_id),
                                                      par=str(interaction.user.id))
        except L.ErreurTournoi as erreur:
            return await interaction.edit_original_response(content=f"❌ {erreur}")
        await interaction.edit_original_response(
            content=f"🛑 Qualifs **{discord.utils.escape_markdown(etat['titre'])}** arrêtées.")

    @ui.button(label="Non", style=discord.ButtonStyle.secondary)
    async def garder(self, interaction: discord.Interaction, _bouton: ui.Button) -> None:
        await interaction.response.edit_message(content="👍 Les qualifs continuent.", view=None)


COMMANDES_QUALIFS = [qualif_init, qualif_start, qualif_groupes, qualif_classement, qualif_matchs, qualif_score,
                     qualif_corriger, qualif_fin]
