"""Serveur MCP stdio donnant accès au hub local."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Annotated, Callable, TypeVar

from mcp.server import MCPServer
from mcp.server.caching import CacheHint
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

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
from .git import modifier_et_commiter
from .skills import ExtensionSkills


T = TypeVar("T")
NomProjet = Annotated[str, Field(description="Nom du projet, tel qu'affiché par l'outil projets.")]
Texte = Annotated[str, Field(description="Texte à enregistrer, limité à 2 000 caractères et sans secret.")]
Recherche = Annotated[str, Field(description="Texte facultatif recherché dans les décisions.")]
NumeroBlocage = Annotated[
    int,
    Field(ge=1, description="Numéro de 1 à N parmi les blocages actifs uniquement."),
]
NoteBlocage = Annotated[
    str,
    Field(description="Note facultative ajoutée à la mention de résolution du blocage."),
]
NumeroEtape = Annotated[
    int,
    Field(ge=1, description="Numéro N. affiché au début de l'étape dans la fiche."),
]
EtatEtape = Annotated[bool, Field(description="Vrai pour cocher l'étape, faux pour la décocher.")]
Decision = Annotated[str, Field(description="Décision à ajouter au registre, sans secret.")]
Pourquoi = Annotated[str, Field(description="Justification de la décision, sans secret.")]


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


def creer_serveur(
    hub: Path | None = None,
    skills: Iterable[Path] | None = None,
) -> MCPServer:
    cfg = charger_config() if hub is None or skills is None else None
    racine = Path(hub) if hub is not None else cfg.hub
    dossiers_skills = tuple(skills) if skills is not None else cfg.skills
    extension_skills = ExtensionSkills(dossiers_skills)
    serveur = MCPServer(
        "hub",
        description="Lecture et mise à jour structurée du hub des projets.",
        extensions=[extension_skills],
        cache_hints={"resources/read": CacheHint(ttl_ms=60_000, scope="public")},
    )
    extension_skills.installer_modele_ressources(serveur)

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
    def outil_projet(nom: NomProjet) -> dict:
        return _metier(lambda: _fiche_dict(lire_fiche(racine, nom)))

    @serveur.tool(name="roadmap", description="Lit les phases et les questions ouvertes de la feuille de route.")
    def outil_roadmap() -> dict:
        return _metier(lambda: lire_roadmap(racine))

    @serveur.tool(name="decisions", description="Lit les décisions d'architecture, avec un filtre textuel facultatif.")
    def outil_decisions(recherche: Recherche = "") -> list[dict]:
        return _metier(lambda: lire_decisions(racine, recherche))

    @serveur.tool(name="noter", description="Ajoute une entrée datée au journal d'un projet et la commite.")
    def outil_noter(projet: NomProjet, texte: Texte) -> dict:
        def action() -> dict:
            jour = date.today()
            _, commit = modifier_et_commiter(
                racine,
                f"projets/{projet}.md",
                lambda contenu: noter_texte(contenu, texte, jour),
                f"hub-mcp : note au journal ({projet})",
            )
            return {"projet": projet, "journal": f"{jour.isoformat()} : {' '.join(texte.split())}", "commit": commit}
        return _metier(action)

    @serveur.tool(name="prochaine_etape", description="Remplace uniquement la prochaine étape d'un projet et la commite.")
    def outil_prochaine_etape(projet: NomProjet, texte: Texte) -> dict:
        def action() -> dict:
            _, commit = modifier_et_commiter(
                racine,
                f"projets/{projet}.md",
                lambda contenu: remplacer_prochaine_etape(contenu, texte),
                f"hub-mcp : prochaine étape ({projet})",
            )
            return {"projet": projet, "prochaine_etape": " ".join(texte.split()), "commit": commit}
        return _metier(action)

    @serveur.tool(name="ajouter_blocage", description="Ajoute un blocage sans effacer l'historique du projet, puis le commite.")
    def outil_ajouter_blocage(projet: NomProjet, texte: Texte) -> dict:
        def action() -> dict:
            _, commit = modifier_et_commiter(
                racine,
                f"projets/{projet}.md",
                lambda contenu: ajouter_blocage_texte(contenu, texte),
                f"hub-mcp : blocage ajouté ({projet})",
            )
            return {"projet": projet, "blocage_ajoute": " ".join(texte.split()), "commit": commit}
        return _metier(action)

    @serveur.tool(name="lever_blocage", description="Raye un blocage actif, avec date et note facultative, puis le commite.")
    def outil_lever_blocage(
        projet: NomProjet,
        numero: NumeroBlocage,
        note: NoteBlocage = "",
    ) -> dict:
        def action() -> dict:
            jour = date.today()
            _, commit = modifier_et_commiter(
                racine,
                f"projets/{projet}.md",
                lambda contenu: lever_blocage_texte(contenu, numero, jour, note),
                f"hub-mcp : blocage levé ({projet})",
            )
            return {
                "projet": projet,
                "blocage_leve": numero,
                "date": jour.isoformat(),
                "note": note.strip(),
                "commit": commit,
            }
        return _metier(action)

    @serveur.tool(name="cocher_etape", description="Coche ou décoche une étape numérotée d'un projet, puis la commite.")
    def outil_cocher_etape(
        projet: NomProjet,
        numero: NumeroEtape,
        fait: EtatEtape = True,
    ) -> dict:
        def action() -> dict:
            verbe = "cochée" if fait else "décochée"
            _, commit = modifier_et_commiter(
                racine,
                f"projets/{projet}.md",
                lambda contenu: cocher_etape_texte(contenu, numero, fait),
                f"hub-mcp : étape {numero} {verbe} ({projet})",
            )
            return {"projet": projet, "etape": numero, "faite": fait, "commit": commit}
        return _metier(action)

    @serveur.tool(name="decider", description="Ajoute une décision datée et sa justification dans decisions.md, puis la commite.")
    def outil_decider(decision: Decision, pourquoi: Pourquoi) -> dict:
        def action() -> dict:
            jour = date.today()
            _, commit = modifier_et_commiter(
                racine,
                "decisions.md",
                lambda contenu: ajouter_decision(contenu, decision, pourquoi, jour),
                "hub-mcp : décision ajoutée",
            )
            return {"date": jour.isoformat(), "decision": decision, "pourquoi": pourquoi, "commit": commit}
        return _metier(action)

    return serveur


def main() -> None:
    creer_serveur().run()


if __name__ == "__main__":
    main()
