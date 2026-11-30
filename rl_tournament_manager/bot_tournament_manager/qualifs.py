"""Déroulement des qualifications (/qualif_*) : validation des participations, rondes, MP, scores.

Une tâche asyncio par qualifs en cours, comme pour un tournoi (deroulement.py). L'état est relu et
réécrit dans data/qualifs/<id>.json à chaque étape : si le bot redémarre, reprendre() relance les
qualifs là où elles en étaient.

  1. /qualif_init : crée le salon de discussion et envoie le bouton « Valider ma participation » aux
     équipes inscrites (liste d'attente qui monte à la fin du délai, comme /start_tournament_init) ;
  2. /qualif_start : 2 groupes tirés au hasard, calendrier « chacun contre tous » (logique_qualifs.py) ;
  3. chaque ronde, tous les matchs en même temps : MP au capitaine qui crée la partie privée
     (tomato_<2 chiffres>, bouton « Partie privée créée »), MP aux autres joueurs, qui reçoivent le nom et
     le mot de passe au clic. DELAI_DECLARATION_QUALIF (5 min) après le clic, les deux capitaines reçoivent
     le bouton « Déclarer le score ». Mêmes scores : validé ; sinon alerte et /qualif_score ;
  4. quand tous les scores d'une ronde sont validés : récap public (SALON_RESULTATS), pause, ronde suivante ;
  5. après la dernière ronde : 4 qualifiés par groupe. /start_tournament_init les reprend.
"""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from . import logique as L
from . import logique_qualifs as Q
from . import messages as M
from . import messages_qualifs as MQ
from .deroulement import _attendre, _secondes_restantes, maintenant
from .stockage import Stockage

if TYPE_CHECKING:
    from .deroulement import Messagerie
    from .simulation import Simulation

log = logging.getLogger(__name__)


class GestionnaireQualifs:
    def __init__(
        self,
        stockage: Stockage,
        messagerie: Messagerie,
        *,
        pause_entre_rondes: float = 60,
        rappel_clic_pp: float = 180,
        attente_clic_pp_max: float = 600,
        delai_declaration: float = 300,
        rng: random.Random | None = None,
        simulation: Simulation | None = None,
    ) -> None:
        self.stockage = stockage
        self.messagerie = messagerie
        self.pause_entre_rondes = pause_entre_rondes
        self.rappel_clic_pp = rappel_clic_pp
        self.attente_clic_pp_max = attente_clic_pp_max
        self.delai_declaration = delai_declaration  # DELAI_DECLARATION_QUALIF : clic → bouton du score
        self.rng = rng or random.Random()
        # SIMULATION=1 : on se sert seulement de ses réglages (délais, désaccords, AUTO_VALIDATION).
        self.simulation = simulation
        self._taches: dict[str, asyncio.Task] = {}
        self._taches_matchs: dict[tuple[str, int, int], asyncio.Task] = {}
        self._taches_confirmation: dict[str, asyncio.Task] = {}
        self._taches_simulation: set[asyncio.Task] = set()
        self._toutes_validees: dict[str, asyncio.Event] = {}
        self._validations: dict[str, asyncio.Event] = {}
        self._pp_creees: dict[tuple[str, int, int], asyncio.Event] = {}

    # ------------------------------------------------------------------- #
    # /qualif_init
    # ------------------------------------------------------------------- #

    async def initialiser(self, tournoi_id: str, *, serveur_id: str, par: str, delai_confirmation: float) -> dict:
        """Salon de discussion + validation des participations des équipes inscrites.
        Relancer après des qualifs finies (terminées ou arrêtées) archive les anciennes."""
        tournoi_id = tournoi_id.strip()
        async with self.stockage.verrou(tournoi_id):
            tournoi = self.stockage.charger_inscription(tournoi_id)
            if tournoi is None or tournoi.get("serveur_id") != serveur_id:
                raise Q.ErreurQualifs(f"Aucun tournoi avec l'ID `{tournoi_id}` sur ce serveur.")
            etat_tournoi = self.stockage.charger_etat(tournoi_id)
            if etat_tournoi and etat_tournoi["statut"] == L.EN_COURS:
                raise Q.ErreurQualifs("Le tournoi est déjà lancé : plus de qualifs possibles.")
            ancien = self.stockage.charger_qualifs(tournoi_id)
            if Q.est_active(ancien):
                raise Q.ErreurQualifs("Des qualifs sont déjà en cours pour ce tournoi. Arrête-les d'abord avec "
                                      "`/qualif_fin`.")
            equipes = [e for e in tournoi.get("equipes", []) if e.get("statut") == L.INSCRITE and e.get("joueurs")
                       and all(j.get("statut") == L.CONFIRME for j in e["joueurs"])]
            equipes.sort(key=lambda e: e["id"])
            attente = L.equipes_en_attente(tournoi)
            if len(equipes) + len(attente) < Q.MIN_EQUIPES:
                raise Q.ErreurQualifs(f"Il faut au moins {Q.MIN_EQUIPES} équipes pour les qualifs : il y a "
                                      f"{len(equipes)} équipe(s) inscrite(s) et {len(attente)} en liste d'attente.")
        ancien_salon = (ancien or {}).get("salon_discussion_id")
        if ancien_salon and not await self.messagerie.salon_existe(ancien_salon):
            ancien_salon = None

        fin = (datetime.now() + timedelta(minutes=delai_confirmation)).isoformat()
        etat = Q.nouvelles_qualifs(tournoi, equipes, attente=attente, par=par, maintenant=maintenant(),
                                   delai_confirmation=delai_confirmation, fin_confirmation=fin)
        if ancien_salon:  # anciennes qualifs : on garde leur salon, les joueurs d'aujourd'hui y ont accès
            etat["salon_discussion_id"] = str(ancien_salon)
            for equipe in etat["equipes"].values():
                for joueur in equipe["joueurs"]:
                    await self.messagerie.changer_acces_salon(etat, ajouter=joueur["id"])
        else:
            try:
                # Sans « nombre_de_rondes », le message d'accueil ne parle pas de rounds (groupes pas tirés).
                salon_id = await self.messagerie.creer_salon_discussion(
                    {cle: valeur for cle, valeur in etat.items() if cle != "nombre_de_rondes"})
            except Exception:
                log.exception("Qualifs %s : impossible de créer le salon de discussion", tournoi_id)
                salon_id = None
            if not salon_id:
                raise Q.ErreurQualifs("Le salon n'a pas pu être créé : la raison est dans la console et "
                                      "`LOG_CHANNEL`.")
            etat["salon_discussion_id"] = str(salon_id)
        async with self.stockage.verrou(tournoi_id):
            if ancien:
                self.stockage.archiver_qualifs(tournoi_id, ancien.get("init_le") or maintenant())
            self.stockage.sauvegarder_qualifs(etat)
        await self.messagerie.message_salon(etat["salon_discussion_id"], MQ.TEXTE_INIT, mentionner_here=True)
        log.info("Qualifs %s : %s équipe(s) doivent valider leur participation avant %s (%s en liste d'attente)",
                 tournoi_id, len(etat["equipes"]), fin[11:16], len(attente))
        await self._envoyer_confirmations(etat)
        self._lancer_confirmation(tournoi_id)
        return etat

    async def valider_participation(self, tournoi_id: str, equipe_id: int, *, par: str) -> str:
        """Bouton « Valider ma participation » des qualifs. Renvoie la réponse (éphémère)."""
        async with self.stockage.verrou(tournoi_id):
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.INIT:
                raise Q.ErreurQualifs("Ces qualifs n'attendent plus de validation.")
            nouvelle = L.valider_participation(etat, equipe_id, par, maintenant=maintenant())
            if nouvelle:
                self.stockage.sauvegarder_qualifs(etat)
        if nouvelle:
            log.info("Qualifs %s : participation de l'équipe %s validée par %s", tournoi_id, equipe_id, par)
            for joueur in etat["equipes"][str(equipe_id)]["joueurs"]:
                if joueur["id"] != str(par):
                    await self.messagerie.mp(etat, joueur["id"], M.mp_validation_equipe(etat, equipe_id, par))
            if L.toutes_validees(etat):
                self._toutes_validees.setdefault(tournoi_id, asyncio.Event()).set()
        return MQ.reponse_validation(etat, equipe_id, nouvelle)

    async def _envoyer_confirmations(self, etat: dict, equipes: list[dict] | None = None) -> None:
        for equipe in equipes if equipes is not None else sorted(etat["equipes"].values(), key=lambda e: e["id"]):
            for joueur in equipe["joueurs"]:
                await self.messagerie.mp(etat, joueur["id"], MQ.mp_confirmation(etat, equipe["id"]),
                                         qualif=("conf", equipe["id"]))
        if equipes is None:
            for position, equipe in enumerate(etat["confirmation"]["attente"], start=1):
                for joueur in equipe["joueurs"]:
                    await self.messagerie.mp(etat, joueur["id"], MQ.mp_liste_attente(etat, equipe, position))
        if self.simulation is not None and self.simulation.auto_validation:
            for equipe in equipes if equipes is not None else list(etat["equipes"].values()):
                self._simuler(self._simuler_validation(etat["tournoi_id"], equipe["id"], equipe["capitaine_id"]))

    def _lancer_confirmation(self, tournoi_id: str) -> None:
        tache = self._taches_confirmation.get(tournoi_id)
        if tache is not None and not tache.done():
            return
        self._toutes_validees[tournoi_id] = asyncio.Event()
        tache = asyncio.create_task(self._attendre_confirmation(tournoi_id), name=f"qualifs-conf-{tournoi_id}")
        self._taches_confirmation[tournoi_id] = tache
        tache.add_done_callback(lambda t: self._taches_confirmation.pop(tournoi_id, None)
                                if self._taches_confirmation.get(tournoi_id) is t else None)

    async def attendre_confirmation(self, tournoi_id: str) -> None:
        """Tests : attend la fin de la validation des participations."""
        tache = self._taches_confirmation.get(tournoi_id)
        if tache is not None:
            await tache

    async def _attendre_confirmation(self, tournoi_id: str) -> None:
        try:
            etat = self.stockage.charger_qualifs(tournoi_id)
            while etat is not None and etat["statut"] == Q.INIT and L.confirmation_en_cours(etat):
                evenement = self._toutes_validees.setdefault(tournoi_id, asyncio.Event())
                if L.toutes_validees(etat):
                    evenement.set()
                try:
                    restant = max(0.0, (datetime.fromisoformat(etat["confirmation"]["fin"])
                                        - datetime.now()).total_seconds())
                except ValueError:
                    restant = 0.0
                await _attendre(evenement, restant)
                evenement.clear()
                await self._terminer_confirmation(tournoi_id)
                etat = self.stockage.charger_qualifs(tournoi_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Qualifs %s : erreur à la fin de la validation des participations", tournoi_id)

    async def _terminer_confirmation(self, tournoi_id: str) -> None:
        """Fin d'un délai : places perdues, liste d'attente qui monte (même règle que /start_tournament_init)."""
        async with self.stockage.verrou(tournoi_id):
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.INIT or not L.confirmation_en_cours(etat):
                return
            fin = (datetime.now() + timedelta(minutes=etat["confirmation"]["delai_minutes"])).isoformat()
            perdues, promues = L.terminer_confirmation(etat, fin_suivante=fin)
            self.stockage.sauvegarder_qualifs(etat)
        termine = etat["confirmation"]["terminee"]
        log.info("Qualifs %s : fin d'un délai de validation (%s place(s) perdue(s), %s équipe(s) montée(s))",
                 tournoi_id, len(perdues), len(promues))
        for equipe in perdues:
            for joueur in equipe["joueurs"]:
                await self.messagerie.mp(etat, joueur["id"], MQ.mp_place_perdue(etat, equipe))
                await self.messagerie.changer_acces_salon(etat, retirer=joueur["id"])
        for equipe in promues:
            for joueur in equipe["joueurs"]:
                await self.messagerie.changer_acces_salon(etat, ajouter=joueur["id"])
        if promues:
            await self._envoyer_confirmations(etat, promues)
            for position, equipe in enumerate(etat["confirmation"]["attente"], start=1):
                for joueur in equipe["joueurs"]:
                    await self.messagerie.mp(etat, joueur["id"], M.mp_toujours_en_attente(etat, equipe, position))
        if not termine:
            await self.messagerie.journal(M.texte_vague_confirmation(etat, perdues, promues))
            return
        bilan = MQ.texte_fin_confirmation(etat, perdues, promues)
        await self.messagerie.message_salon(etat["salon_discussion_id"], bilan)
        await self.messagerie.journal(bilan)

    # ------------------------------------------------------------------- #
    # /qualif_start
    # ------------------------------------------------------------------- #

    async def demarrer(self, tournoi_id: str, *, serveur_id: str, par: str) -> dict:
        tournoi_id = tournoi_id.strip()
        async with self.stockage.verrou(tournoi_id):
            etat = self._qualifs_du_serveur(tournoi_id, serveur_id)
            Q.demarrer(etat, self.rng, par=par, maintenant=maintenant())
            self.stockage.sauvegarder_qualifs(etat)
        log.info("Qualifs %s lancées par %s : %s équipes, %s rondes", tournoi_id, par, len(etat["equipes"]),
                 etat["nombre_de_rondes"])
        await self.messagerie.resultats(etat, texte=M.SEPARATEUR + "\n" + MQ.texte_lancement(etat),
                                        embeds=MQ.embeds_groupes(etat))
        await self.messagerie.message_salon(etat["salon_discussion_id"], MQ.texte_lancement(etat))
        self._lancer(tournoi_id)
        return etat

    # ------------------------------------------------------------------- #
    # Boutons des MP
    # ------------------------------------------------------------------- #

    async def signaler_pp_creee(self, tournoi_id: str, numero: int, match_numero: int, *, par: str) -> str:
        """Clic « Partie privée créée » du capitaine : les autres joueurs reçoivent le nom et le mot de passe."""
        async with self.stockage.verrou(tournoi_id):
            etat = self._qualifs_en_cours(tournoi_id)
            match = Q.trouver_match(Q.trouver_ronde(etat, numero), match_numero)
            equipe_a = Q.equipe(etat, match["equipe_a"])
            if par != equipe_a["capitaine_id"]:
                raise Q.ErreurQualifs(f"Seul le capitaine de {equipe_a['nom']} peut utiliser ce bouton.")
            nouveau = L.marquer_pp_creee(match, par=par, maintenant=maintenant())
            if nouveau:
                self.stockage.sauvegarder_qualifs(etat)
        evenement = self._pp_creees.get((tournoi_id, numero, match_numero))
        if evenement is not None:
            evenement.set()
        if nouveau:
            log.info("Qualifs %s, ronde %s, match %s : partie privée créée (clic de %s)", tournoi_id, numero,
                     match_numero, par)
            for equipe_id in (match["equipe_a"], match["equipe_b"]):
                for joueur in Q.equipe(etat, equipe_id)["joueurs"]:
                    if joueur["id"] != par:
                        await self.messagerie.mp(etat, joueur["id"], MQ.mp_pp_creee(etat, numero, match, equipe_id))
        return MQ.reponse_pp_creee(nouveau, match)

    async def declarer_score(self, tournoi_id: str, numero: int, match_numero: int, equipe_id: int,
                             buts_equipe: int, buts_adversaire: int, *, par: str) -> str:
        """Bouton « Déclarer le score » (capitaines). Renvoie la réponse à afficher."""
        async with self.stockage.verrou(tournoi_id):
            etat = self._qualifs_en_cours(tournoi_id)
            if str(equipe_id) not in etat["equipes"] or not any(
                    j["id"] == par for j in Q.equipe(etat, equipe_id)["joueurs"]):
                raise Q.ErreurQualifs("Tu ne joues pas dans cette équipe.")
            match = Q.trouver_match(Q.trouver_ronde(etat, numero), match_numero)
            issue = Q.declarer_score(match, equipe_id, buts_equipe, buts_adversaire, par=par, maintenant=maintenant())
            self.stockage.sauvegarder_qualifs(etat)
        log.info("Qualifs %s, ronde %s, match %s : l'équipe %s déclare %s-%s (%s)", tournoi_id, numero, match_numero,
                 equipe_id, buts_equipe, buts_adversaire, issue)
        if issue == L.DECLARATION_VALIDEE:
            await self._annoncer_fin_match(etat, numero, match)
            self._validation(tournoi_id).set()
        elif issue == L.DECLARATION_DESACCORD:
            await self.messagerie.alerte(etat, texte=MQ.texte_alerte(etat),
                                         embeds=MQ.embeds_alerte_match(etat, numero, match, MQ.ALERTE_DESACCORD))
            for e_id, capitaine in zip((match["equipe_a"], match["equipe_b"]), Q.capitaines(etat, match)):
                await self.messagerie.mp(etat, capitaine, MQ.mp_desaccord(etat, numero, match, e_id),
                                         qualif=("score", numero, match_numero, e_id))
        return MQ.REPONSES_DECLARATION[issue]

    # ------------------------------------------------------------------- #
    # Commandes admins
    # ------------------------------------------------------------------- #

    async def saisir_score(self, tournoi_id: str, match_numero: int, gagnant_id: int, score_gagnant: int,
                           score_perdant: int, *, serveur_id: str, par: str) -> tuple[dict, dict]:
        """/qualif_score : résultat d'un match de la ronde en cours."""
        tournoi_id = tournoi_id.strip()
        async with self.stockage.verrou(tournoi_id):
            etat = self._qualifs_du_serveur(tournoi_id, serveur_id)
            ronde = Q.ronde_actuelle(etat)
            if etat["statut"] != Q.EN_COURS or ronde is None or ronde["statut"] != L.RONDE_EN_COURS:
                raise Q.ErreurQualifs("Aucune ronde en cours : pour changer un score déjà validé, utilise "
                                      "`/qualif_corriger`.")
            match = Q.trouver_match(ronde, match_numero)
            Q.saisir_score(match, gagnant_id, score_gagnant, score_perdant, par=par, maintenant=maintenant())
            self.stockage.sauvegarder_qualifs(etat)
        tache = self._taches_matchs.get((tournoi_id, ronde["numero"], match_numero))
        if tache is not None and tache is not asyncio.current_task():
            tache.cancel()
        log.info("Qualifs %s, ronde %s, match %s : score saisi par %s", tournoi_id, ronde["numero"], match_numero, par)
        await self._annoncer_fin_match(etat, ronde["numero"], match)
        self._validation(tournoi_id).set()
        return etat, match

    async def corriger_score(self, tournoi_id: str, numero: int, match_numero: int, gagnant_id: int,
                             score_gagnant: int, score_perdant: int, *, serveur_id: str,
                             par: str) -> tuple[dict, dict, dict, bool]:
        """/qualif_corriger : change le score d'un match terminé (n'importe quelle ronde).
        Renvoie (état, match, ancien score, qualifiés changés)."""
        tournoi_id = tournoi_id.strip()
        async with self.stockage.verrou(tournoi_id):
            etat = self._qualifs_du_serveur(tournoi_id, serveur_id)
            if etat["statut"] not in (Q.EN_COURS, Q.TERMINEES):
                raise Q.ErreurQualifs("Ces qualifs ne sont pas lancées (ou ont été arrêtées).")
            match = Q.trouver_match(Q.trouver_ronde(etat, numero), match_numero)
            ancien = Q.corriger_score(match, gagnant_id, score_gagnant, score_perdant, par=par,
                                      maintenant=maintenant())
            qualifies_changes = Q.recalculer_qualifies(etat)
            self.stockage.sauvegarder_qualifs(etat)
        log.info("Qualifs %s, ronde %s, match %s : score corrigé par %s (%s → %s)", tournoi_id, numero,
                 match_numero, par, ancien, match["score"])
        for equipe_id in (match["equipe_a"], match["equipe_b"]):
            for joueur in Q.equipe(etat, equipe_id)["joueurs"]:
                await self.messagerie.mp(etat, joueur["id"], MQ.mp_correction(etat, numero, match, equipe_id, ancien))
        await self.messagerie.journal(MQ.texte_journal_correction(etat, numero, match, ancien, par, qualifies_changes))
        return etat, match, ancien, qualifies_changes

    async def arreter(self, tournoi_id: str, *, serveur_id: str, par: str) -> dict:
        """/qualif_fin : tout s'arrête, sans qualifiés (les matchs en cours sont annulés)."""
        tournoi_id = tournoi_id.strip()
        async with self.stockage.verrou(tournoi_id):
            etat = self._qualifs_du_serveur(tournoi_id, serveur_id)
            etait_lancees = etat["statut"] == Q.EN_COURS
            Q.arreter(etat, par=par, maintenant=maintenant())
            self.stockage.sauvegarder_qualifs(etat)
        await self._annuler_taches(tournoi_id)
        log.info("Qualifs %s arrêtées par %s", tournoi_id, par)
        texte = MQ.texte_arret(etat, par)
        await self.messagerie.message_salon(etat["salon_discussion_id"], texte)
        await self.messagerie.journal(texte)
        if etait_lancees:
            await self.messagerie.resultats(etat, texte=texte)
            for equipe in etat["equipes"].values():
                for joueur in equipe["joueurs"]:
                    await self.messagerie.mp(etat, joueur["id"], MQ.mp_arret(etat))
        return etat

    # ------------------------------------------------------------------- #
    # Démarrage / arrêt du bot
    # ------------------------------------------------------------------- #

    def reprendre(self) -> list[str]:
        """Relance les qualifs en cours et les validations pas finies (au démarrage du bot)."""
        repris = []
        for etat in self.stockage.lister_qualifs():
            if etat.get("statut") == Q.EN_COURS:
                self._lancer(etat["tournoi_id"])
                repris.append(f"{etat['tournoi_id']} (qualifs)")
            elif etat.get("statut") == Q.INIT and L.confirmation_en_cours(etat):
                self._lancer_confirmation(etat["tournoi_id"])
                repris.append(f"{etat['tournoi_id']} (validation des participations aux qualifs)")
        return repris

    async def attendre(self, tournoi_id: str) -> None:
        """Tests : attend la fin des qualifs."""
        tache = self._taches.get(tournoi_id)
        if tache is not None:
            await tache

    async def fermer(self) -> None:
        taches = (list(self._taches.values()) + list(self._taches_matchs.values())
                  + list(self._taches_confirmation.values()) + list(self._taches_simulation))
        for tache in taches:
            tache.cancel()
        await asyncio.gather(*taches, return_exceptions=True)

    # ------------------------------------------------------------------- #
    # Boucle des rondes
    # ------------------------------------------------------------------- #

    def est_actif(self, tournoi_id: str) -> bool:
        tache = self._taches.get(tournoi_id)
        return tache is not None and not tache.done()

    def _lancer(self, tournoi_id: str) -> None:
        if not self.est_actif(tournoi_id):
            self._taches[tournoi_id] = asyncio.create_task(self._boucle(tournoi_id), name=f"qualifs-{tournoi_id}")

    async def _boucle(self, tournoi_id: str) -> None:
        try:
            await self.messagerie.pret()
            while (numero := await self._prochaine_ronde(tournoi_id)) is not None:
                await self._jouer_ronde(tournoi_id, numero)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Erreur dans les qualifs %s", tournoi_id)
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat:
                await self.messagerie.alerte(etat, texte=MQ.texte_erreur(etat))
        finally:
            if self._taches.get(tournoi_id) is asyncio.current_task():
                del self._taches[tournoi_id]

    async def _prochaine_ronde(self, tournoi_id: str) -> int | None:
        """Numéro de la ronde à jouer (la crée si besoin), ou None si les qualifs sont finies."""
        async with self.stockage.verrou(tournoi_id):
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.EN_COURS:
                return None
            ronde = Q.ronde_actuelle(etat)
            if ronde and ronde["statut"] == L.RONDE_EN_COURS:
                return ronde["numero"]  # reprise après un redémarrage
            fini = len(etat["rondes"]) >= etat["nombre_de_rondes"]
            if fini:
                Q.terminer(etat, maintenant())
                self.stockage.sauvegarder_qualifs(etat)
        if fini:
            await self._annoncer_fin(etat)
            return None

        if etat["rondes"] and self.pause_entre_rondes > 0:
            await asyncio.sleep(self.pause_entre_rondes)

        async with self.stockage.verrou(tournoi_id):
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.EN_COURS:
                return None
            ronde = Q.nouvelle_ronde(etat, self.rng, maintenant())
            self.stockage.sauvegarder_qualifs(etat)
        log.info("Qualifs %s : ronde %s/%s (%s matchs)", tournoi_id, ronde["numero"], etat["nombre_de_rondes"],
                 len(ronde["matchs"]))
        for equipe_id in ronde["exemptes"]:
            for joueur in Q.equipe(etat, equipe_id)["joueurs"]:
                await self.messagerie.mp(etat, joueur["id"], MQ.mp_exempte(etat, ronde["numero"], equipe_id))
        return ronde["numero"]

    async def _jouer_ronde(self, tournoi_id: str, numero: int) -> None:
        etat = self.stockage.charger_qualifs(tournoi_id)
        ronde = Q.trouver_ronde(etat, numero)
        taches = []
        for match in ronde["matchs"]:
            if match["statut"] == L.MATCH_A_VALIDER:
                self._simuler_declarations(etat, numero, match)  # reprise après un redémarrage
            if match["statut"] in L.MATCHS_A_JOUER:
                cle = (tournoi_id, numero, match["numero"])
                tache = asyncio.create_task(self._jouer_match(tournoi_id, numero, match["numero"]),
                                            name=f"qualifs-match-{tournoi_id}-{numero}-{match['numero']}")
                self._taches_matchs[cle] = tache
                tache.add_done_callback(lambda t, cle=cle: self._taches_matchs.pop(cle, None)
                                        if self._taches_matchs.get(cle) is t else None)
                taches.append(tache)
        if taches:
            await asyncio.gather(*taches, return_exceptions=True)

        # Les matchs « à valider » attendent les déclarations des capitaines ou un admin.
        validation = self._validation(tournoi_id)
        while True:
            validation.clear()
            async with self.stockage.verrou(tournoi_id):
                etat = self.stockage.charger_qualifs(tournoi_id)
                if etat is None or etat["statut"] != Q.EN_COURS:
                    return
                ronde = Q.trouver_ronde(etat, numero)
                termine = L.ronde_complete(ronde)
                if termine:
                    L.terminer_ronde(ronde, maintenant())
                    self.stockage.sauvegarder_qualifs(etat)
            if termine:
                log.info("Qualifs %s : ronde %s terminée", tournoi_id, numero)
                await self.messagerie.resultats(etat, embeds=MQ.embeds_recap_ronde(etat, ronde))
                return
            await validation.wait()

    async def _jouer_match(self, tournoi_id: str, numero: int, match_numero: int) -> None:
        async with self.stockage.verrou(tournoi_id):
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.EN_COURS:
                return
            match = Q.trouver_match(Q.trouver_ronde(etat, numero), match_numero)
            if match["statut"] not in L.MATCHS_A_JOUER:
                return
            reprise = match["statut"] == L.MATCH_EN_COURS
            match["statut"] = L.MATCH_EN_COURS
            match["debut"] = match["debut"] or maintenant()
            self.stockage.sauvegarder_qualifs(etat)

        cle = (tournoi_id, numero, match_numero)
        evenement = self._pp_creees.setdefault(cle, asyncio.Event())  # avant les MP : le clic peut être rapide
        try:
            if not (reprise and match.get("chrono_declaration")):
                await self._envoyer_infos_match(etat, numero, match, reprise)
            await self._attendre_pp_creee(tournoi_id, numero, match_numero, evenement)
        finally:
            if self._pp_creees.get(cle) is evenement:
                del self._pp_creees[cle]

        async with self.stockage.verrou(tournoi_id):
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.EN_COURS:
                return
            match = Q.trouver_match(Q.trouver_ronde(etat, numero), match_numero)
            if match["statut"] != L.MATCH_EN_COURS:
                return  # score saisi par un admin entre-temps
            deja_note = bool(match.get("chrono_declaration"))
            depart = L.demarrer_chrono_declaration(match, maintenant())
            if not deja_note:
                self.stockage.sauvegarder_qualifs(etat)

        await asyncio.sleep(_secondes_restantes(depart, self.delai_declaration))

        async with self.stockage.verrou(tournoi_id):
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.EN_COURS:
                return
            match = Q.trouver_match(Q.trouver_ronde(etat, numero), match_numero)
            if match["statut"] != L.MATCH_EN_COURS:
                return
            L.ouvrir_declarations(match)
            self.stockage.sauvegarder_qualifs(etat)
        log.info("Qualifs %s, ronde %s, match %s : score demandé aux capitaines", tournoi_id, numero, match_numero)
        for equipe_id, capitaine in zip((match["equipe_a"], match["equipe_b"]), Q.capitaines(etat, match)):
            await self.messagerie.mp(etat, capitaine, MQ.mp_declaration(etat, numero, match, equipe_id),
                                     secours=MQ.secours_declaration(etat, numero, match),
                                     qualif=("score", numero, match_numero, equipe_id))
        self._simuler_declarations(etat, numero, match)

    async def _envoyer_infos_match(self, etat: dict, numero: int, match: dict, reprise: bool) -> None:
        secours = MQ.secours_infos_match(etat, numero, match)
        capitaine_id = Q.equipe(etat, match["equipe_a"])["capitaine_id"]
        bouton = None if match.get("pp_creee_le") else ("pp", numero, match["numero"])
        await self.messagerie.mp(etat, capitaine_id, MQ.mp_creation(etat, numero, match, reprise), secours,
                                 qualif=bouton)
        for equipe_id in (match["equipe_a"], match["equipe_b"]):
            for joueur in Q.equipe(etat, equipe_id)["joueurs"]:
                if joueur["id"] != capitaine_id:
                    await self.messagerie.mp(etat, joueur["id"],
                                             MQ.mp_rejoindre(etat, numero, match, equipe_id, reprise), secours)
        if bouton and self.simulation is not None:
            self._simuler(self._simuler_clic(etat["tournoi_id"], numero, match["numero"], capitaine_id))

    async def _attendre_pp_creee(self, tournoi_id: str, numero: int, match_numero: int,
                                 evenement: asyncio.Event) -> None:
        """Attend le clic du capitaine. Sans clic : rappel après RAPPEL_CLIC_PP, puis après
        ATTENTE_CLIC_PP_MAX, alerte dans LOG_CHANNEL et le délai avant le score démarre quand même."""
        def en_attente() -> tuple[dict, dict] | None:
            etat = self.stockage.charger_qualifs(tournoi_id)
            if etat is None or etat["statut"] != Q.EN_COURS:
                return None
            match = Q.trouver_match(Q.trouver_ronde(etat, numero), match_numero)
            if match.get("pp_creee_le") or match.get("chrono_declaration") or match["statut"] != L.MATCH_EN_COURS:
                return None
            return etat, match

        if en_attente() is None:
            return
        rappel = min(self.rappel_clic_pp, self.attente_clic_pp_max)
        if await _attendre(evenement, rappel):
            return
        if rappel < self.attente_clic_pp_max:
            trouve = en_attente()
            if trouve is None:
                return
            etat, match = trouve
            await self.messagerie.mp(etat, Q.equipe(etat, match["equipe_a"])["capitaine_id"],
                                     MQ.mp_rappel_creation(etat, numero, match,
                                                           M.duree(self.attente_clic_pp_max - rappel)),
                                     qualif=("pp", numero, match_numero))
            if await _attendre(evenement, self.attente_clic_pp_max - rappel):
                return
        trouve = en_attente()
        if trouve is None:
            return
        etat, match = trouve
        log.info("Qualifs %s, ronde %s, match %s : pas de clic « Partie privée créée », le délai démarre quand même",
                 tournoi_id, numero, match_numero)
        await self.messagerie.alerte(etat, texte=MQ.texte_alerte(etat), embeds=MQ.embeds_alerte_match(
            etat, numero, match, MQ.ALERTE_PAS_DE_CLIC.format(duree=M.duree(self.attente_clic_pp_max))))

    async def _annoncer_fin_match(self, etat: dict, numero: int, match: dict) -> None:
        for equipe_id in (match["equipe_a"], match["equipe_b"]):
            texte = MQ.mp_fin_match(etat, numero, match, equipe_id)
            for joueur in Q.equipe(etat, equipe_id)["joueurs"]:
                await self.messagerie.mp(etat, joueur["id"], texte)

    async def _annoncer_fin(self, etat: dict) -> None:
        log.info("Qualifs %s terminées : qualifiés %s", etat["tournoi_id"], Q.ids_qualifies(etat))
        await self.messagerie.resultats(etat, embeds=MQ.embeds_fin(etat))
        await self.messagerie.message_salon(etat["salon_discussion_id"], MQ.texte_salon_fin(etat))
        await self.messagerie.journal(MQ.texte_journal_fin(etat))
        for equipe in etat["equipes"].values():
            texte = MQ.mp_fin_qualifs(etat, equipe["id"])
            for joueur in equipe["joueurs"]:
                await self.messagerie.mp(etat, joueur["id"], texte)

    # ------------------------------------------------------------------- #
    # Mode simulation (SIMULATION=1) : clics, validations et scores automatiques
    # ------------------------------------------------------------------- #

    def _simuler(self, coro) -> None:
        tache = asyncio.create_task(coro)
        self._taches_simulation.add(tache)
        tache.add_done_callback(self._taches_simulation.discard)

    async def _simuler_clic(self, tournoi_id: str, numero: int, match_numero: int, capitaine: str) -> None:
        await asyncio.sleep(self.simulation.delai_clic)
        try:
            await self.signaler_pp_creee(tournoi_id, numero, match_numero, par=capitaine)
        except L.ErreurTournoi as erreur:
            log.info("[simulation] Qualifs %s : clic ignoré (%s)", tournoi_id, erreur)

    async def _simuler_validation(self, tournoi_id: str, equipe_id: int, capitaine: str) -> None:
        await asyncio.sleep(self.simulation.delai_clic)
        try:
            await self.valider_participation(tournoi_id, equipe_id, par=capitaine)
        except L.ErreurTournoi as erreur:
            log.info("[simulation] Qualifs %s : validation ignorée (%s)", tournoi_id, erreur)

    def _simuler_declarations(self, etat: dict, numero: int, match: dict) -> None:
        if self.simulation is None:
            return
        from .simulation import score_au_hasard, score_different

        score_a = score_au_hasard(self.simulation.rng)
        desaccord = self.simulation.rng.random() < self.simulation.proba_desaccord
        score_b = score_different(score_a, self.simulation.rng) if desaccord else score_a
        for equipe_id, capitaine, (a, b) in zip((match["equipe_a"], match["equipe_b"]), Q.capitaines(etat, match),
                                                (score_a, score_b)):
            pour, contre = (a, b) if equipe_id == match["equipe_a"] else (b, a)
            self._simuler(self._simuler_declaration(etat["tournoi_id"], numero, match["numero"], equipe_id,
                                                    pour, contre, capitaine))

    async def _simuler_declaration(self, tournoi_id: str, numero: int, match_numero: int, equipe_id: int,
                                   pour: int, contre: int, par: str) -> None:
        await asyncio.sleep(self.simulation.delai_declaration)
        try:
            await self.declarer_score(tournoi_id, numero, match_numero, equipe_id, pour, contre, par=par)
        except L.ErreurTournoi as erreur:
            log.info("[simulation] Qualifs %s : déclaration ignorée (%s)", tournoi_id, erreur)

    # ------------------------------------------------------------------- #

    def _qualifs_du_serveur(self, tournoi_id: str, serveur_id: str) -> dict:
        etat = self.stockage.charger_qualifs(tournoi_id)
        if etat is None or etat.get("serveur_id") != serveur_id:
            raise Q.ErreurQualifs(f"Pas de qualifs pour le tournoi `{tournoi_id}` sur ce serveur "
                                  "(commence par `/qualif_init`).")
        return etat

    def _qualifs_en_cours(self, tournoi_id: str) -> dict:
        etat = self.stockage.charger_qualifs(tournoi_id)
        if etat is None:
            raise Q.ErreurQualifs("Ces qualifs n'existent plus.")
        if etat["statut"] != Q.EN_COURS:
            raise Q.ErreurQualifs("Ces qualifs ne sont plus en cours.")
        return etat

    def _validation(self, tournoi_id: str) -> asyncio.Event:
        return self._validations.setdefault(tournoi_id, asyncio.Event())

    async def _annuler_taches(self, tournoi_id: str) -> None:
        taches = [t for cle, t in self._taches_matchs.items() if cle[0] == tournoi_id]
        for dico in (self._taches, self._taches_confirmation):
            tache = dico.pop(tournoi_id, None)
            if tache is not None:
                taches.append(tache)
        taches = [t for t in taches if t is not asyncio.current_task()]
        for tache in taches:
            tache.cancel()
        await asyncio.gather(*taches, return_exceptions=True)
        self._toutes_validees.pop(tournoi_id, None)
        self._validations.pop(tournoi_id, None)
