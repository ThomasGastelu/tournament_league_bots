"""Textes des qualifications : MP aux joueurs, récap public de chaque ronde, réponses des commandes
/qualif_* et alertes (LOG_CHANNEL)."""

from __future__ import annotations

import discord
from discord.utils import escape_markdown

from . import logique as L
from . import logique_qualifs as Q
from .messages import COULEUR_ALERTE, MEDAILLES, _embeds, _heure, _minutes, _points, _rang, heure_discord

COCHE_QUALIFIE = "✅"


def _titre(etat: dict) -> str:
    return escape_markdown(etat["titre"])


def _nom(etat: dict, equipe_id: int) -> str:
    return escape_markdown(Q.equipe(etat, equipe_id)["nom"])


def _format(etat: dict) -> str:
    n = etat.get("joueurs_par_equipe")
    return f"{n}v{n}" if n else "match"


def _entete(etat: dict, numero: int, match: dict) -> str:
    return (f"🎯 **Qualifs {_titre(etat)}** — ronde {numero}/{etat['nombre_de_rondes']} · "
            f"groupe {match['groupe']}")


def _bloc_partie(match: dict) -> list[str]:
    return [f"> Nom : `{match['pp']['nom']}`", f"> Mot de passe : `{match['pp']['mot_de_passe']}`"]


def _couleurs(etat: dict, match: dict) -> str:
    return (f"🔵 **{_nom(etat, match['equipe_a'])}** en **Bleu** · "
            f"🟠 **{_nom(etat, match['equipe_b'])}** en **Orange**")


def _pseudo_capitaine(etat: dict, equipe_id: int) -> str:
    e = Q.equipe(etat, equipe_id)
    capitaine = next((j for j in e["joueurs"] if j["id"] == e["capitaine_id"]), None)
    return escape_markdown(capitaine["pseudo"]) if capitaine else "Le capitaine"


def _score(etat: dict, match: dict) -> str:
    score = match["score"]
    return (f"**{_nom(etat, match['equipe_a'])}** {score['equipe_a']} - "
            f"{score['equipe_b']} **{_nom(etat, match['equipe_b'])}**")


# --------------------------------------------------------------------------- #
# Validation des participations (/qualif_init)
# --------------------------------------------------------------------------- #

TEXTE_INIT = "@here Les qualifs vont bientôt commencer, soyez prêts ! Bonne chance à tous 🍀"


def mp_confirmation(etat: dict, equipe_id: int) -> str:
    confirmation = etat["confirmation"]
    return (f"📝 **Qualifs {_titre(etat)}** : tu as **{_minutes(confirmation['delai_minutes'])}** "
            f"(jusqu'à {heure_discord(confirmation['fin'])}) pour valider la participation de ton équipe "
            f"**{_nom(etat, equipe_id)}** aux qualifs, sinon elle perdra sa place au profit de la liste d'attente.\n"
            "Clique sur le bouton ci-dessous : un seul joueur de l'équipe suffit.")


def mp_liste_attente(etat: dict, equipe: dict, position: int) -> str:
    confirmation = etat["confirmation"]
    lignes = [
        f"⏳ **Qualifs {_titre(etat)}** : ton équipe **{escape_markdown(equipe['nom'])}** est **{_rang(position)}** "
        "sur la liste d'attente. Reste ici !",
        f"Si une équipe ne valide pas sa participation dans les {_minutes(confirmation['delai_minutes'])} "
        f"(jusqu'à {heure_discord(confirmation['fin'])}), tu avanceras dans la liste d'attente.",
    ]
    if position == 1:
        lignes.append("🌟 Tu es premier : si une équipe ne valide pas, **tu joueras les qualifs** "
                      "(tu recevras alors le bouton pour valider ta participation).")
    return "\n".join(lignes)


def reponse_validation(etat: dict, equipe_id: int, nouvelle: bool) -> str:
    if not nouvelle:
        return f"✅ La participation de **{_nom(etat, equipe_id)}** aux qualifs est déjà validée."
    return (f"✅ Participation de **{_nom(etat, equipe_id)}** aux qualifs validée ! Rendez-vous dans "
            f"<#{etat['salon_discussion_id']}>.")


def mp_place_perdue(etat: dict, equipe: dict) -> str:
    return (f"❌ **Qualifs {_titre(etat)}** : ton équipe **{escape_markdown(equipe['nom'])}** n'a pas validé sa "
            "participation à temps, elle perd sa place.")


def texte_fin_confirmation(etat: dict, perdues: list[dict], promues: list[dict]) -> str:
    noms = lambda equipes: ", ".join(f"**{escape_markdown(e['nom'])}**" for e in equipes)  # noqa: E731
    nb = len(etat["equipes"])
    lignes = [f"✅ Fin des validations pour les qualifs **{_titre(etat)}** : {nb} équipe{'s' if nb > 1 else ''}."]
    if perdues:
        lignes.append(f"❌ Pas validé à temps : {noms(perdues)}.")
    montees = [e for e in sorted(etat["equipes"].values(), key=lambda e: e["id"])
               if e["id"] in etat["confirmation"]["promues"]]
    if montees:
        lignes.append(f"🎉 Montée{'s' if len(montees) > 1 else ''} de la liste d'attente : {noms(montees)}.")
    if nb < Q.MIN_EQUIPES:
        lignes.append(f"⚠️ Il faut au moins {Q.MIN_EQUIPES} équipes pour lancer les qualifs.")
    else:
        lignes.append(f"👉 Les admins peuvent lancer les qualifs : `/qualif_start id_tournoi:{etat['tournoi_id']}`.")
    return "\n".join(lignes)


RAPPEL = "🔁 *Rappel : le bot a redémarré, voici de nouveau les infos de ton match.*"
CONSIGNE_SCORE = ("📝 **Quelques minutes après la création de la partie, les deux capitaines reçoivent un MP pour "
                  "déclarer le score.** Le résultat est validé quand les deux capitaines déclarent le même score.")


# --------------------------------------------------------------------------- #
# MP d'un match
# --------------------------------------------------------------------------- #

def mp_creation(etat: dict, numero: int, match: dict, reprise: bool = False) -> str:
    """Au capitaine de l'équipe A : il crée la partie (bouton « Partie privée créée » sous le message)."""
    lignes = [RAPPEL] if reprise else []
    lignes += [
        _entete(etat, numero, match),
        f"Ton équipe **{_nom(etat, match['equipe_a'])}** affronte **{_nom(etat, match['equipe_b'])}** "
        f"({_format(etat)}).",
        "",
        "👉 **C'est toi qui crées la partie privée** avec :",
        *_bloc_partie(match),
        "",
        "Une fois la partie créée, clique sur **✅ Partie privée créée** : le bot envoie le nom et le mot de passe "
        "aux autres joueurs.",
        "",
        _couleurs(etat, match),
        "",
        CONSIGNE_SCORE,
    ]
    return "\n".join(lignes)


def mp_rejoindre(etat: dict, numero: int, match: dict, equipe_id: int, reprise: bool = False) -> str:
    """Aux autres joueurs : le capitaine crée la partie, le nom et le mot de passe arrivent à son clic."""
    capitaine = f"**{_pseudo_capitaine(etat, match['equipe_a'])}** (capitaine de **{_nom(etat, match['equipe_a'])}**)"
    lignes = [RAPPEL] if reprise else []
    lignes += [
        _entete(etat, numero, match),
        f"Ton équipe **{_nom(etat, equipe_id)}** affronte **{_nom(etat, Q.adversaire(match, equipe_id))}** "
        f"({_format(etat)}).",
        "",
    ]
    if match.get("pp_creee_le"):
        lignes += [f"{capitaine} a créé la partie privée. Rejoins-la avec :", *_bloc_partie(match)]
    else:
        lignes.append(f"{capitaine} crée la partie privée : tu recevras son nom et son mot de passe en MP dès "
                      "qu'elle sera prête.")
    lignes += ["", _couleurs(etat, match), "", CONSIGNE_SCORE]
    return "\n".join(lignes)


def mp_pp_creee(etat: dict, numero: int, match: dict, equipe_id: int) -> str:
    """Aux autres joueurs, au clic « Partie privée créée »."""
    return "\n".join([
        f"✅ **{_pseudo_capitaine(etat, match['equipe_a'])}** a créé la partie privée — qualifs "
        f"{_titre(etat)}, ronde {numero} (**{_nom(etat, equipe_id)}** vs "
        f"**{_nom(etat, Q.adversaire(match, equipe_id))}**). Rejoins-la :",
        *_bloc_partie(match),
    ])


def mp_rappel_creation(etat: dict, numero: int, match: dict, duree_restante: str) -> str:
    return "\n".join([
        f"⏰ **Rappel** — qualifs {_titre(etat)}, ronde {numero} : as-tu créé la partie privée ?",
        *_bloc_partie(match),
        "Quand elle est créée, clique sur **✅ Partie privée créée**. "
        f"Sans clic, le bot considérera que le match a commencé dans {duree_restante}.",
    ])


def reponse_pp_creee(nouveau: bool, match: dict) -> str:
    if nouveau:
        return ("✅ Merci ! Les autres joueurs ont reçu le nom et le mot de passe. Bon match : le bot te demandera "
                "le score en MP.")
    return f"✅ Déjà noté : partie créée à {_heure(match['pp_creee_le'])}."


def secours_infos_match(etat: dict, numero: int, match: dict) -> str:
    """Posté dans le salon (sans le mot de passe) quand un MP est impossible."""
    return (f"je n'arrive pas à t'envoyer de MP pour ton match des qualifs **{_titre(etat)}** (ronde {numero}). "
            "Ouvre tes MP pour ce serveur ; tes coéquipiers ont reçu les infos de la partie privée.")


def mp_exempte(etat: dict, numero: int, equipe_id: int) -> str:
    return (f"😴 **Qualifs {_titre(etat)}** — ronde {numero}/{etat['nombre_de_rondes']} : ton équipe "
            f"**{_nom(etat, equipe_id)}** est exemptée (nombre impair d'équipes dans ton groupe). "
            "Pas de match pour toi cette ronde, rendez-vous à la suivante !")


def mp_declaration(etat: dict, numero: int, match: dict, equipe_id: int) -> str:
    """Aux deux capitaines, DELAI_DECLARATION_QUALIF après le clic."""
    return "\n".join([
        f"📝 **Renseigne le score de ton match** — qualifs {_titre(etat)}, ronde {numero}, groupe {match['groupe']}",
        f"**{_nom(etat, equipe_id)}** vs **{_nom(etat, Q.adversaire(match, equipe_id))}**",
        "",
        "Quand le match est fini, clique sur **Déclarer le score**. Le résultat est validé quand les deux "
        "capitaines déclarent le même score ; sinon un admin tranche.",
    ])


def secours_declaration(etat: dict, numero: int, match: dict) -> str:
    return (f"je n'arrive pas à t'envoyer de MP. Déclare le score de ton match des qualifs **{_titre(etat)}** "
            f"(ronde {numero}) avec le bouton ci-dessous quand le match est fini.")


def mp_desaccord(etat: dict, numero: int, match: dict, equipe_id: int) -> str:
    return (f"⚠️ **Les deux capitaines n'ont pas déclaré le même score** — qualifs {_titre(etat)}, ronde {numero} "
            f"(**{_nom(etat, equipe_id)}** vs **{_nom(etat, Q.adversaire(match, equipe_id))}**).\n"
            "Un admin va trancher. Si tu t'es trompé, corrige avec le bouton **Déclarer le score**.")


REPONSES_DECLARATION = {
    L.DECLARATION_EN_ATTENTE: "✅ Score enregistré pour ton équipe. Il sera validé quand l'autre capitaine aura "
                              "déclaré le même score.",
    L.DECLARATION_VALIDEE: "✅ Les deux capitaines ont déclaré le même score : résultat enregistré.",
    L.DECLARATION_DESACCORD: "⚠️ L'autre capitaine a déclaré un score différent : un admin va trancher. "
                             "Si tu t'es trompé, reclique sur le bouton pour corriger.",
}


def mp_fin_match(etat: dict, numero: int, match: dict, equipe_id: int) -> str:
    gagne = match["vainqueur"] == equipe_id
    stats = Q.statistiques(etat)[equipe_id]
    lignes = [
        f"🏁 **Match terminé** — qualifs {_titre(etat)}, ronde {numero}/{etat['nombre_de_rondes']}",
        _score(etat, match),
        ("✅ Victoire : **+1 point**" if gagne else "❌ Défaite : **+0 point**")
        + f" · total de **{_nom(etat, equipe_id)}** : **{_points(stats['points'])}**",
    ]
    if match.get("source_resultat") == L.SOURCE_ADMIN:
        lignes.append("*(résultat validé par un admin)*")
    if numero >= etat["nombre_de_rondes"]:
        lignes.append("🏆 C'était la dernière ronde : les qualifiés sont annoncés dès que tous les matchs sont "
                      "terminés.")
    return "\n".join(lignes)


def mp_correction(etat: dict, numero: int, match: dict, equipe_id: int, ancien: dict) -> str:
    return (f"✏️ **Score corrigé par un admin** — qualifs {_titre(etat)}, ronde {numero} : "
            f"{_nom(etat, match['equipe_a'])} {ancien['equipe_a']} - {ancien['equipe_b']} "
            f"{_nom(etat, match['equipe_b'])} devient {_score(etat, match)}.")


def mp_arret(etat: dict) -> str:
    return (f"🛑 **Les qualifs {_titre(etat)} sont arrêtées** par un admin. Les matchs en cours sont annulés : "
            "plus besoin de jouer ni de déclarer de score.")


def mp_fin_qualifs(etat: dict, equipe_id: int) -> str:
    groupe = Q.groupe_de(etat, equipe_id)
    rang = next((s["rang"] for s in Q.classement_groupe(etat, groupe) if s["id"] == equipe_id), None)
    if equipe_id in Q.ids_qualifies(etat):
        return (f"🎉 **Qualifs {_titre(etat)} terminées : ton équipe {_nom(etat, equipe_id)} est qualifiée** "
                f"({_rang(rang)} du groupe {groupe}) ! Les admins vous demanderont bientôt de valider votre "
                "participation au tournoi.")
    position = etat["attente_tournoi"].index(equipe_id) + 1 if equipe_id in etat["attente_tournoi"] else None
    attente = (f" Elle est **{_rang(position)}** sur la liste d'attente du tournoi : si une équipe qualifiée ne "
               "valide pas sa participation, une place peut se libérer.") if position else ""
    return (f"🏁 **Qualifs {_titre(etat)} terminées** : ton équipe **{_nom(etat, equipe_id)}** finit "
            f"{_rang(rang)} du groupe {groupe} et n'est pas qualifiée.{attente}")


# --------------------------------------------------------------------------- #
# Groupes, classements, matchs (récap public et commandes admins)
# --------------------------------------------------------------------------- #

def lignes_groupes(etat: dict) -> list[str]:
    lignes = []
    for groupe in Q.GROUPES:
        ids = etat["groupes"].get(groupe, [])
        lignes += [f"**Groupe {groupe}** ({len(ids)} équipes)"]
        lignes += [f"• **{_nom(etat, i)}**" for i in ids]
        lignes.append("")
    return lignes


def embeds_groupes(etat: dict) -> list[discord.Embed]:
    lignes = [f"{len(etat['equipes'])} équipes · {etat['nombre_de_rondes']} rondes · chaque équipe affronte "
              f"toutes celles de son groupe · les {Q.QUALIFIES_PAR_GROUPE} premiers de chaque groupe sont "
              "qualifiés.", ""] + lignes_groupes(etat)
    return _embeds(f"🎯 Qualifs {etat['titre']} — groupes", lignes, f"ID tournoi : {etat['tournoi_id']}")


def lignes_classement(etat: dict, groupe: str) -> list[str]:
    lignes = [f"**Groupe {groupe}**"]
    for s in Q.classement_groupe(etat, groupe):
        diff = s["buts_pour"] - s["buts_contre"]
        rang = MEDAILLES.get(s["rang"], f"`{s['rang']}.`")
        qualifie = f" {COCHE_QUALIFIE}" if s["rang"] <= Q.QUALIFIES_PAR_GROUPE else ""
        departage = f", conf. dir. {s['confrontations']}" if s["confrontations"] else ""
        lignes.append(f"{rang} **{escape_markdown(s['nom'])}**{qualifie} — **{_points(s['points'])}** "
                      f"({s['victoires']}V-{s['defaites']}D, diff {diff:+d}, {s['buts_pour']} buts{departage})")
    return lignes


def embeds_classement(etat: dict, groupe: str | None = None, titre: str | None = None) -> list[discord.Embed]:
    lignes = []
    for g in ([groupe] if groupe else Q.GROUPES):
        lignes += lignes_classement(etat, g) + [""]
    lignes.append(f"{COCHE_QUALIFIE} = places qualificatives (les {Q.QUALIFIES_PAR_GROUPE} premiers). Départage : "
                  "points, confrontations directes, différence de buts, buts marqués, tirage au sort.")
    return _embeds(titre or f"📊 Qualifs {etat['titre']} — classement", lignes, f"ID tournoi : {etat['tournoi_id']}")


STATUTS_MATCH = {L.MATCH_EN_ATTENTE: "⏳ pas commencé", L.MATCH_EN_COURS: "🎮 en cours",
                 L.MATCH_A_VALIDER: "📝 score attendu", L.MATCH_ANNULE: "🛑 annulé"}


def ligne_match(etat: dict, match: dict, avec_pp: bool = False) -> str:
    debut = f"`#{match['numero']}` Gr. {match['groupe']} · "
    if match["statut"] == L.MATCH_TERMINE:
        ligne = debut + _score(etat, match)
        if match.get("source_resultat") == L.SOURCE_ADMIN:
            ligne += " *(admin)*"
        return ligne
    ligne = (debut + f"**{_nom(etat, match['equipe_a'])}** 🆚 **{_nom(etat, match['equipe_b'])}** — "
             f"{STATUTS_MATCH.get(match['statut'], match['statut'])}")
    if match["statut"] == L.MATCH_A_VALIDER and match.get("declarations"):
        ligne += f" ({len(match['declarations'])}/2 déclaration{'s' if len(match['declarations']) > 1 else ''})"
    if avec_pp:
        ligne += f" · `{match['pp']['nom']}`"
    return ligne


def embeds_matchs(etat: dict, ronde: dict) -> list[discord.Embed]:
    """/qualif_matchs (admins, éphémère) : avec le nom de la partie privée (mot de passe = nom)."""
    lignes = [ligne_match(etat, m, avec_pp=True) for m in ronde["matchs"]]
    if ronde.get("exemptes"):
        lignes += ["", "😴 Exemptée" + ("s" if len(ronde["exemptes"]) > 1 else "") + " : "
                   + ", ".join(f"**{_nom(etat, i)}**" for i in ronde["exemptes"])]
    statut = "terminée" if ronde["statut"] == L.RONDE_TERMINEE else "en cours"
    return _embeds(f"🎯 Qualifs {etat['titre']} — ronde {ronde['numero']}/{etat['nombre_de_rondes']} ({statut})",
                   lignes, "Pour un score : /qualif_score (ronde en cours) ou /qualif_corriger · "
                           f"ID tournoi : {etat['tournoi_id']}")


def embeds_recap_ronde(etat: dict, ronde: dict) -> list[discord.Embed]:
    """Salon des résultats, à la fin de chaque ronde : scores de la ronde et classement des deux groupes."""
    lignes = [ligne_match(etat, m) for m in ronde["matchs"]]
    if ronde.get("exemptes"):
        lignes += ["😴 Exemptée" + ("s" if len(ronde["exemptes"]) > 1 else "") + " : "
                   + ", ".join(f"**{_nom(etat, i)}**" for i in ronde["exemptes"])]
    lignes.append("")
    for groupe in Q.GROUPES:
        lignes += lignes_classement(etat, groupe) + [""]
    if ronde["numero"] < etat["nombre_de_rondes"]:
        lignes.append(f"➡️ Ronde {ronde['numero'] + 1} dans un instant.")
    return _embeds(f"🎯 Qualifs {etat['titre']} — résultats de la ronde {ronde['numero']}/"
                   f"{etat['nombre_de_rondes']}", lignes, f"ID tournoi : {etat['tournoi_id']}")


def embeds_fin(etat: dict) -> list[discord.Embed]:
    lignes = ["**Qualifiés pour le tournoi**"]
    for groupe in Q.GROUPES:
        lignes.append(f"Groupe {groupe} : " + ", ".join(f"**{_nom(etat, i)}**" for i in etat["qualifies"][groupe]))
    if etat["attente_tournoi"]:
        lignes += ["", "**Liste d'attente du tournoi** (dans l'ordre)",
                   ", ".join(f"{n}. {_nom(etat, i)}" for n, i in enumerate(etat["attente_tournoi"], start=1))]
    lignes.append("")
    for groupe in Q.GROUPES:
        lignes += lignes_classement(etat, groupe) + [""]
    return _embeds(f"🏁 Qualifs {etat['titre']} — terminées", lignes, f"ID tournoi : {etat['tournoi_id']}")


def texte_lancement(etat: dict) -> str:
    return (f"🎯 **Les qualifs de {_titre(etat)} commencent !** {len(etat['equipes'])} équipes, 2 groupes, "
            f"{etat['nombre_de_rondes']} rondes. Les {Q.QUALIFIES_PAR_GROUPE} premiers de chaque groupe sont "
            "qualifiés pour le tournoi.")


def texte_journal_fin(etat: dict) -> str:
    qualifies = ", ".join(f"**{_nom(etat, i)}**" for i in Q.ids_qualifies(etat))
    return (f"🏁 Qualifs **{_titre(etat)}** terminées. Qualifiés : {qualifies}.\n"
            f"Prochaine étape : `/start_tournament_init id_tournoi:{etat['tournoi_id']} delai_confirmation:…` "
            "(les qualifiés valident leur participation, les autres sont en liste d'attente), puis "
            "`/start_tournament_rl`.")


def texte_salon_fin(etat: dict) -> str:
    qualifies = ", ".join(f"**{_nom(etat, i)}**" for i in Q.ids_qualifies(etat))
    return (f"🏁 Les qualifs sont terminées ! Qualifiés pour le tournoi : {qualifies}. Bravo à tous, et merci "
            "d'avoir joué 🍅")


def texte_journal_correction(etat: dict, numero: int, match: dict, ancien: dict, par: str,
                             qualifies_changes: bool) -> str:
    texte = (f"✏️ Qualifs **{_titre(etat)}**, ronde {numero}, match {match['numero']} : score corrigé par <@{par}> "
             f"({_nom(etat, match['equipe_a'])} {ancien['equipe_a']} - {ancien['equipe_b']} "
             f"{_nom(etat, match['equipe_b'])} → {_score(etat, match)}).")
    if qualifies_changes:
        texte += ("\n⚠️ Les qualifiés ont changé : "
                  + ", ".join(f"**{_nom(etat, i)}**" for i in Q.ids_qualifies(etat)) + ".")
    return texte


def texte_arret(etat: dict, par: str) -> str:
    return f"🛑 Les qualifs **{_titre(etat)}** ont été arrêtées par <@{par}>, sans qualifiés."


def texte_erreur(etat: dict) -> str:
    return (f"❌ Erreur inattendue pendant les qualifs **{_titre(etat)}** : elles sont en pause. "
            "Redémarre le bot pour les reprendre, ou arrête-les avec `/qualif_fin`.")


# --------------------------------------------------------------------------- #
# Alertes (LOG_CHANNEL)
# --------------------------------------------------------------------------- #

ALERTE_DESACCORD = "les deux capitaines n'ont pas déclaré le même score"
ALERTE_PAS_DE_CLIC = "le capitaine n'a pas cliqué sur « Partie privée créée » après {duree}"


def texte_alerte(etat: dict) -> str:
    return f"🚨 <@{etat['lance_par']}>"


def embeds_alerte_match(etat: dict, numero: int, match: dict, probleme: str) -> list[discord.Embed]:
    a, b = match["equipe_a"], match["equipe_b"]
    lignes = [
        f"**Problème :** {probleme}",
        "",
        "**Partie privée**",
        *_bloc_partie(match),
        f"Créée par : <@{Q.equipe(etat, a)['capitaine_id']}> (capitaine de **{_nom(etat, a)}**)",
    ]
    declarations = match.get("declarations") or {}
    if declarations:
        lignes += ["", "**Déclarations**"]
        for equipe_id in (a, b):
            if str(equipe_id) in declarations:
                score_a, score_b = L.score_declare(match, equipe_id)
                lignes.append(f"**{_nom(etat, equipe_id)}** : {_nom(etat, a)} {score_a} - {score_b} {_nom(etat, b)}")
            else:
                lignes.append(f"**{_nom(etat, equipe_id)}** : pas encore déclaré")
    lignes += [
        "",
        "**Pour entrer le score**",
        f"`/qualif_score id_tournoi:{etat['tournoi_id']} match:{match['numero']} gagnant:<{a} ou {b}> "
        "score_gagnant:… score_perdant:…`",
        f"(gagnant : **{a}** = {_nom(etat, a)}, **{b}** = {_nom(etat, b)})",
        "La ronde attend ce résultat ; les autres matchs continuent.",
    ]
    return _embeds(f"🚨 Qualifs {etat['titre']} — ronde {numero} — match {match['numero']}", lignes,
                   f"ID tournoi : {etat['tournoi_id']}", couleur=COULEUR_ALERTE)

