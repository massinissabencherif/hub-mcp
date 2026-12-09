"""Configuration du labo (partagée avec labo-moniteur), lue dans <dossier>/config.toml (dossier = $LABO_IA_DIR sinon ~/.labo-ia)."""

from __future__ import annotations

import logging
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PORT_DEFAUT = 8765
PROJET_DEFAUT = "veille-ia"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Config:
    dossier: Path
    hub: Path
    racines: tuple[Path, ...]
    projet_courant: str
    port: int
    veille: Path = field(default_factory=lambda: Path.home() / "Desktop" / "veille-ia")
    skills: tuple[Path, ...] = field(default_factory=lambda: (
        Path.home() / "Desktop" / "labo-moniteur" / "skills" / "equipe-ia",
    ))


def _chemin(valeur: str) -> Path:
    return Path(valeur).expanduser()


def _dossier_base() -> Path:
    env = os.environ.get("LABO_IA_DIR")
    return _chemin(env) if env else Path.home() / ".labo-ia"


def _charger_chemins_skills(valeur: object) -> tuple[Path, ...]:
    if isinstance(valeur, str):
        return (_chemin(valeur),)
    if not isinstance(valeur, list):
        logger.warning("La clé 'skills' doit être une chaîne ou une liste de chaînes ; valeur ignorée")
        return ()

    chemins: list[Path] = []
    for index, chemin in enumerate(valeur):
        if isinstance(chemin, str):
            chemins.append(_chemin(chemin))
        else:
            logger.warning("L'entrée skills[%d] n'est pas une chaîne ; valeur ignorée", index)
    return tuple(chemins)


def charger_config() -> Config:
    """Charge la configuration ; un fichier absent donne les valeurs par défaut."""
    dossier = _dossier_base()
    donnees: dict = {}
    fichier = dossier / "config.toml"
    if fichier.is_file():
        with fichier.open("rb") as f:
            donnees = tomllib.load(f)

    bureau = Path.home() / "Desktop"
    hub = _chemin(donnees["hub"]) if "hub" in donnees else bureau / "hub"
    if "racines" in donnees:
        racines = tuple(_chemin(r) for r in donnees["racines"])
    else:
        racines = (hub, bureau / "veille-ia", bureau / "labo-moniteur")

    return Config(
        dossier=dossier,
        hub=hub,
        racines=racines,
        projet_courant=str(donnees.get("projet_courant", PROJET_DEFAUT)),
        port=int(donnees.get("port", PORT_DEFAUT)),
        veille=_chemin(donnees["veille"]) if "veille" in donnees else bureau / "veille-ia",
        skills=(
            _charger_chemins_skills(donnees["skills"])
            if "skills" in donnees
            else (bureau / "labo-moniteur" / "skills" / "equipe-ia",)
        ),
    )


def projet_de(cwd: Path, cfg: Config) -> str | None:
    """Nom du dossier racine du labo qui contient `cwd`, ou None s'il est hors labo."""
    try:
        courant = Path(cwd).expanduser().resolve()
    except OSError:
        return None
    for racine in cfg.racines:
        try:
            racine_resolue = racine.expanduser().resolve()
        except OSError:
            continue
        if courant == racine_resolue or racine_resolue in courant.parents:
            return racine_resolue.name
    return None
