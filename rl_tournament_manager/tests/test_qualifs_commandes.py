"""Commandes /qualif_* enregistrées par le bot et boutons des MP des qualifs."""

from __future__ import annotations

import asyncio
import re

from bot_tournament_manager import boutons_qualifs as B
from bot_tournament_manager.main import BotTournoi

from .test_main import config


def test_le_bot_enregistre_les_commandes_des_qualifs(tmp_path):
    async def scenario():
        bot = BotTournoi(config(tmp_path))
        noms = {c.name for c in bot.tree.get_commands()}
        await bot.close()
        return noms, bot

    noms, bot = asyncio.run(scenario())
    assert {"qualif_init", "qualif_start", "qualif_groupes", "qualif_classement", "qualif_matchs", "qualif_score",
            "qualif_corriger", "qualif_fin"} <= noms
    assert "qualif_ronde_suivante" not in noms  # la ronde suivante part toute seule
    assert bot.qualifs.delai_declaration == 300


def test_boutons_des_qualifs_retrouvent_tournoi_ronde_match_et_equipe():
    async def scenario():
        return [B.vue_qualif("123", bouton).children[0].custom_id
                for bouton in (("conf", 4), ("pp", 2, 7), ("score", 2, 7, 4))]

    conf, pp, score = asyncio.run(scenario())
    assert re.fullmatch(B.MODELE_CONF, conf).groupdict() == {"tournoi": "123", "equipe": "4"}
    assert re.fullmatch(B.MODELE_PP, pp).groupdict() == {"tournoi": "123", "ronde": "2", "match": "7"}
    assert re.fullmatch(B.MODELE_SCORE, score).groupdict() == {"tournoi": "123", "ronde": "2", "match": "7",
                                                               "equipe": "4"}
