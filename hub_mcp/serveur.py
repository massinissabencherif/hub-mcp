"""Serveur MCP stdio donnant accès au hub local."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Callable, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .config import charger_config
from .fiches import (
    ErreurHub,
    Fiche,
    ajouter_blocage as ajouter_blocage_texte,
    ajouter_decision,
    cocher_etape as cocher_etape_texte,
    lever_blocage as lever_blocage_texte,
    lire_decisions,
    lire_fiche,
    lire_roadmap,
    lister_projets,
    noter as noter_texte,
    remplacer_prochaine_etape,
)
from .git import ecrire_et_commiter


T = TypeVar("T")


def _metier(fonction: Callable[[], T]) -> T:
    try:
        return fonction()
    except ErreurHub as exc:
        raise ToolError(str(exc)) from exc


def _fiche_dict(fiche: Fiche) -> dict:
    return {
        "nom": fiche.nom,
        "titre": fiche.titre,
        "sections": [{"titre": section.titre, "texte": section.texte} for section in fiche.sections],
        "statut": fiche.statut,
        "etapes": [
            {"numero": etape.numero, "texte": etape.texte, "faite": etape.faite}
            for etape in fiche.etapes
        ],
        "prochaine_etape": fiche.prochaine_etape,
        "blocages": fiche.blocages,
        "journal": fiche.journal,
    }


def _contenu_fiche(hub: Path, nom: str) -> tuple[Path, str]:
    lire_fiche(hub, nom)  # validation centralisée du nom et de l'existence
    fichier = hub / "projets" / f"{nom}.md"
    try:
        return fichier, fichier.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ErreurHub(f"Impossible de lire la fiche {nom} : {exc}") from exc


def creer_serveur(hub: Path | None = None) -> MCPServer:
    racine = Path(hub) if hub is not None else charger_config().hub
    serveur = MCPServer("hub", description="Lecture et mise à jour structurée du hub des projets.")

    @serveur.tool(name="projets", description="Liste les projets, leur état, leur progression et leurs blocages.")
    def outil_projets() -> list[dict]:
        def action() -> list[dict]:
            resultat = []
            for nom in lister_projets(racine):
                fiche = lire_fiche(racine, nom)
                etapes = fiche.etapes
                resultat.append({
                    "nom": nom,
                    "titre": fiche.titre,
                    "statut": fiche.statut,
                    "progression": (
                        f"{sum(etape.faite for etape in etapes)} / {len(etapes)}" if etapes else None
                    ),
                    "prochaine_etape": fiche.prochaine_etape,
                    "nombre_blocages": len(fiche.blocages),
                })
            return resultat
        return _metier(action)

    @serveur.tool(name="projet", description="Lit une fiche de projet complète, sans modifier le hub.")
    def outil_projet(nom: str) -> dict:
        return _metier(lambda: _fiche_dict(lire_fiche(racine, nom)))

    @serveur.tool(name="roadmap", description="Lit les phases et les questions ouvertes de la feuille de route.")
    def outil_roadmap() -> dict:
        return _metier(lambda: lire_roadmap(racine))

    @serveur.tool(name="decisions", description="Lit les décisions d'architecture, avec un filtre textuel facultatif.")
    def outil_decisions(recherche: str = "") -> list[dict]:
        return _metier(lambda: lire_decisions(racine, recherche))

    @serveur.tool(name="noter", description="Ajoute une entrée datée au journal d'un projet et la commite.")
    def outil_noter(projet: str, texte: str) -> dict:
        def action() -> dict:
            _, contenu = _contenu_fiche(racine, projet)
            jour = date.today()
            nouveau = noter_texte(contenu, texte, jour)
            commit = ecrire_et_commiter(
                racine, f"projets/{projet}.md", nouveau, f"hub-mcp : note au journal ({projet})"
            )
            return {"projet": projet, "journal": f"{jour.isoformat()} : {' '.join(texte.split())}", "commit": commit}
        return _metier(action)

    @serveur.tool(name="prochaine_etape", description="Remplace uniquement la prochaine étape d'un projet et la commite.")
    def outil_prochaine_etape(projet: str, texte: str) -> dict:
        def action() -> dict:
            _, contenu = _contenu_fiche(racine, projet)
            nouveau = remplacer_prochaine_etape(contenu, texte)
            commit = ecrire_et_commiter(
                racine, f"projets/{projet}.md", nouveau, f"hub-mcp : prochaine étape ({projet})"
            )
            return {"projet": projet, "prochaine_etape": texte, "commit": commit}
        return _metier(action)

    @serveur.tool(name="ajouter_blocage", description="Ajoute un blocage sans effacer l'historique du projet, puis le commite.")
    def outil_ajouter_blocage(projet: str, texte: str) -> dict:
        def action() -> dict:
            _, contenu = _contenu_fiche(racine, projet)
            nouveau = ajouter_blocage_texte(contenu, texte)
            commit = ecrire_et_commiter(
                racine, f"projets/{projet}.md", nouveau, f"hub-mcp : blocage ajouté ({projet})"
            )
            return {"projet": projet, "blocage_ajoute": texte, "commit": commit}
        return _metier(action)

    @serveur.tool(name="lever_blocage", description="Raye un blocage actif, avec date et note facultative, puis le commite.")
    def outil_lever_blocage(projet: str, numero: int, note: str = "") -> dict:
        def action() -> dict:
            _, contenu = _contenu_fiche(racine, projet)
            jour = date.today()
            nouveau = lever_blocage_texte(contenu, numero, jour, note)
            commit = ecrire_et_commiter(
                racine, f"projets/{projet}.md", nouveau, f"hub-mcp : blocage levé ({projet})"
            )
            return {"projet": projet, "blocage_leve": numero, "date": jour.isoformat(), "note": note, "commit": commit}
        return _metier(action)

    @serveur.tool(name="cocher_etape", description="Coche ou décoche une étape numérotée d'un projet, puis la commite.")
    def outil_cocher_etape(projet: str, numero: int, fait: bool = True) -> dict:
        def action() -> dict:
            _, contenu = _contenu_fiche(racine, projet)
            nouveau = cocher_etape_texte(contenu, numero, fait)
            verbe = "cochée" if fait else "décochée"
            commit = ecrire_et_commiter(
                racine, f"projets/{projet}.md", nouveau, f"hub-mcp : étape {numero} {verbe} ({projet})"
            )
            return {"projet": projet, "etape": numero, "faite": fait, "commit": commit}
        return _metier(action)

    @serveur.tool(name="decider", description="Ajoute une décision datée et sa justification dans decisions.md, puis la commite.")
    def outil_decider(decision: str, pourquoi: str) -> dict:
        def action() -> dict:
            try:
                contenu = (racine / "decisions.md").read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise ErreurHub(f"Impossible de lire decisions.md : {exc}") from exc
            jour = date.today()
            nouveau = ajouter_decision(contenu, decision, pourquoi, jour)
            commit = ecrire_et_commiter(
                racine, "decisions.md", nouveau, "hub-mcp : décision ajoutée"
            )
            return {"date": jour.isoformat(), "decision": decision, "pourquoi": pourquoi, "commit": commit}
        return _metier(action)

    return serveur


def main() -> None:
    creer_serveur().run()


if __name__ == "__main__":
    main()
