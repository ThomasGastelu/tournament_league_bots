"""Boutons des MP des qualifications. Leur identifiant contient le tournoi, la ronde, le match (et
l'équipe) : ils marchent encore après un redémarrage du bot (DynamicItem, enregistrés dans main.py).

- « ✅ Valider ma participation » (/qualif_init) : `rlqconf:<tournoi>:<équipe>` ;
- « ✅ Partie privée créée » (capitaine qui crée la partie) : `rlqpp:<tournoi>:<ronde>:<match>` ;
- « 📝 Déclarer le score » (les deux capitaines) : `rlqscore:<tournoi>:<ronde>:<match>:<équipe>`.
"""

from __future__ import annotations

import logging
import re

import discord
from discord import ui

from . import logique as L
from . import logique_qualifs as Q
from .declaration import vue_pp_deja_creee

log = logging.getLogger(__name__)

MODELE_CONF = r"rlqconf:(?P<tournoi>\d+):(?P<equipe>\d+)"
MODELE_PP = r"rlqpp:(?P<tournoi>\d+):(?P<ronde>\d+):(?P<match>\d+)"
MODELE_SCORE = r"rlqscore:(?P<tournoi>\d+):(?P<ronde>\d+):(?P<match>\d+):(?P<equipe>\d+)"


def _qualifs(interaction: discord.Interaction):
    return interaction.client.qualifs  # type: ignore[attr-defined]


class BoutonConfirmationQualifs(ui.DynamicItem[ui.Button], template=MODELE_CONF):
    def __init__(self, tournoi_id: str, equipe_id: int) -> None:
        super().__init__(ui.Button(label="Valider ma participation", emoji="✅", style=discord.ButtonStyle.success,
                                   custom_id=f"rlqconf:{tournoi_id}:{equipe_id}"))
        self.tournoi_id, self.equipe_id = tournoi_id, equipe_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["tournoi"], int(match["equipe"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            reponse = await _qualifs(interaction).valider_participation(self.tournoi_id, self.equipe_id,
                                                                        par=str(interaction.user.id))
        except L.ErreurTournoi as erreur:
            reponse = f"❌ {erreur}"
        await interaction.followup.send(reponse, ephemeral=True)


class BoutonPartieCreeeQualifs(ui.DynamicItem[ui.Button], template=MODELE_PP):
    def __init__(self, tournoi_id: str, numero: int, match_numero: int) -> None:
        super().__init__(ui.Button(label="Partie privée créée", emoji="✅", style=discord.ButtonStyle.success,
                                   custom_id=f"rlqpp:{tournoi_id}:{numero}:{match_numero}"))
        self.tournoi_id, self.numero, self.match_numero = tournoi_id, numero, match_numero

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["tournoi"], int(match["ronde"]), int(match["match"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()  # prévenir les autres joueurs prend quelques secondes
        try:
            reponse = await _qualifs(interaction).signaler_pp_creee(self.tournoi_id, self.numero, self.match_numero,
                                                                    par=str(interaction.user.id))
        except L.ErreurTournoi as erreur:
            return await interaction.followup.send(f"❌ {erreur}", ephemeral=True)
        try:  # bouton grisé : on ne peut plus cliquer dessus
            await interaction.edit_original_response(view=vue_pp_deja_creee())
        except discord.HTTPException as erreur:
            log.info("Bouton « Partie privée créée » des qualifs pas grisé : %s", erreur)
        await interaction.followup.send(reponse, ephemeral=True)


class BoutonScoreQualifs(ui.DynamicItem[ui.Button], template=MODELE_SCORE):
    def __init__(self, tournoi_id: str, numero: int, match_numero: int, equipe_id: int) -> None:
        super().__init__(ui.Button(label="Déclarer le score", emoji="📝", style=discord.ButtonStyle.primary,
                                   custom_id=f"rlqscore:{tournoi_id}:{numero}:{match_numero}:{equipe_id}"))
        self.tournoi_id, self.numero, self.match_numero, self.equipe_id = tournoi_id, numero, match_numero, equipe_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["tournoi"], int(match["ronde"]), int(match["match"]), int(match["equipe"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        etat = _qualifs(interaction).stockage.charger_qualifs(self.tournoi_id)
        if etat is None or str(self.equipe_id) not in etat["equipes"]:
            return await interaction.response.send_message("❌ Ces qualifs n'existent plus.", ephemeral=True)
        equipe = Q.equipe(etat, self.equipe_id)
        if not any(j["id"] == str(interaction.user.id) for j in equipe["joueurs"]):
            return await interaction.response.send_message(
                f"❌ Seuls les joueurs de **{discord.utils.escape_markdown(equipe['nom'])}** peuvent utiliser ce "
                "bouton.", ephemeral=True)
        try:
            match = Q.trouver_match(Q.trouver_ronde(etat, self.numero), self.match_numero)
        except L.ErreurTournoi as erreur:
            return await interaction.response.send_message(f"❌ {erreur}", ephemeral=True)
        adversaire = Q.equipe(etat, Q.adversaire(match, self.equipe_id))
        await interaction.response.send_modal(FenetreScoreQualifs(
            self.tournoi_id, self.numero, self.match_numero, self.equipe_id, equipe["nom"], adversaire["nom"]))


class FenetreScoreQualifs(ui.Modal):
    def __init__(self, tournoi_id: str, numero: int, match_numero: int, equipe_id: int, nom: str,
                 nom_adversaire: str) -> None:
        super().__init__(title=f"Qualifs — score de la ronde {numero}"[:45], timeout=600)
        self.tournoi_id, self.numero, self.match_numero, self.equipe_id = tournoi_id, numero, match_numero, equipe_id
        self.buts_equipe = ui.TextInput(label=f"Buts de {nom} (ton équipe)"[:45], placeholder="ex. 3",
                                        min_length=1, max_length=2)
        self.buts_adversaire = ui.TextInput(label=f"Buts de {nom_adversaire}"[:45], placeholder="ex. 1",
                                            min_length=1, max_length=2)
        self.add_item(self.buts_equipe)
        self.add_item(self.buts_adversaire)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        brut = (self.buts_equipe.value.strip(), self.buts_adversaire.value.strip())
        if not all(b.isdigit() for b in brut):
            return await interaction.response.send_message(
                "❌ Mets seulement des nombres (ex. 3 et 1). Reclique sur le bouton pour recommencer.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            reponse = await _qualifs(interaction).declarer_score(
                self.tournoi_id, self.numero, self.match_numero, self.equipe_id, int(brut[0]), int(brut[1]),
                par=str(interaction.user.id))
        except L.ErreurTournoi as erreur:
            reponse = f"❌ {erreur}"
        await interaction.followup.send(reponse, ephemeral=True)


def vue_qualif(tournoi_id: str, bouton: tuple) -> ui.View:
    """`bouton` : ("conf", équipe), ("pp", ronde, match) ou ("score", ronde, match, équipe)."""
    sorte, *valeurs = bouton
    classes = {"conf": BoutonConfirmationQualifs, "pp": BoutonPartieCreeeQualifs, "score": BoutonScoreQualifs}
    vue = ui.View(timeout=None)
    vue.add_item(classes[sorte](tournoi_id, *valeurs))
    return vue


BOUTONS = (BoutonConfirmationQualifs, BoutonPartieCreeeQualifs, BoutonScoreQualifs)
