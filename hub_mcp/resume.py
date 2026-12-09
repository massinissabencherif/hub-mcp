"""Résumé léger injecté par le hook SessionStart de Claude Code."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

from .config import Config, charger_config, projet_de
from .fiches import ErreurHub, lire_fiche, lire_roadmap, lister_projets


_RAPPEL = (
    "Outils hub : projets, projet, roadmap, decisions, noter, prochaine_etape, "
    "ajouter_blocage, lever_blocage, cocher_etape, decider."
)


def _raccourcir(texte: str | None, limite: int = 180) -> str:
    if not texte:
        return "non renseigné"
    plat = " ".join(texte.split())
    return plat if len(plat) <= limite else plat[: limite - 1].rstrip() + "…"


def resume(hub: Path) -> str:
    lignes = ["État des projets du hub :"]
    try:
        projets = lister_projets(hub)
    except ErreurHub:
        projets = []
    for nom in projets:
        try:
            fiche = lire_fiche(hub, nom)
        except ErreurHub:
            continue
        etapes = fiche.etapes
        progression = ""
        if etapes:
            progression = f"{sum(etape.faite for etape in etapes)} / {len(etapes)} étapes — "
        blocages = len(fiche.blocages)
        ligne = f"- {nom} — {progression}{_raccourcir(fiche.statut)}"
        if fiche.section("Statut") is not None:
            ligne += f" — prochaine : {_raccourcir(fiche.prochaine_etape)}"
        lignes.append(f"{ligne} — {blocages} blocage(s)")

    try:
        ouvertes = [question for question in lire_roadmap(hub)["questions"] if not question["faite"]]
    except ErreurHub:
        ouvertes = []
    if ouvertes:
        lignes.append("Questions ouvertes :")
        lignes.extend(f"- {_raccourcir(question['texte'])}" for question in ouvertes)

    # La ligne d'aide doit rester présente même si un futur hub dépasse la limite.
    lignes = lignes[:39]
    if lignes and lignes[-1] == "Questions ouvertes :":
        lignes.pop()
    lignes.append(_RAPPEL)
    return "\n".join(lignes)


def _dossier_secours() -> Path:
    valeur = os.environ.get("LABO_IA_DIR")
    return Path(valeur).expanduser() if valeur else Path.home() / ".labo-ia"


def _journaliser(exc: BaseException, cfg: Config | None) -> None:
    dossier = cfg.dossier if cfg is not None else _dossier_secours()
    try:
        dossier.mkdir(parents=True, exist_ok=True)
        horodatage = datetime.now().astimezone().isoformat(timespec="seconds")
        with (dossier / "hub-mcp-erreurs.log").open("a", encoding="utf-8") as journal:
            journal.write(f"{horodatage} — {type(exc).__name__}: {exc}\n")
    except OSError:
        pass


def main() -> int:
    cfg: Config | None = None
    try:
        charge = sys.stdin.read()
        evenement = json.loads(charge)
        cwd = evenement.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            raise ValueError("Le JSON du hook ne contient pas de champ cwd valide.")
        cfg = charger_config()
        if projet_de(Path(cwd), cfg) is not None:
            texte = resume(cfg.hub)
            if texte:
                print(texte)
    except Exception as exc:  # le hook ne doit jamais empêcher l'ouverture de la session
        _journaliser(exc, cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
