"""Écriture et commit isolé d'un fichier autorisé du hub."""

from __future__ import annotations

import fcntl
import re
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

from .fiches import ErreurHub, verifier_texte


_PROJET = re.compile(r"projets/[a-z0-9-]+\.md")
_VERROUS_THREADS: dict[str, threading.Lock] = {}
_GARDE_VERROUS = threading.Lock()


def _commande_git(hub: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *arguments],
            cwd=hub,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
        raise ErreurHub(f"Commande git impossible : {detail}") from exc


def _relatif_autorise(hub: Path, relatif: str) -> tuple[str, Path]:
    if not isinstance(relatif, str):
        raise ErreurHub("Le chemin du fichier est invalide.")
    chemin_relatif = Path(relatif)
    if chemin_relatif.is_absolute() or relatif != chemin_relatif.as_posix():
        raise ErreurHub(f"Écriture interdite hors du hub : {relatif!r}.")
    if relatif != "decisions.md" and not _PROJET.fullmatch(relatif):
        raise ErreurHub(f"Écriture non autorisée dans le hub : {relatif}.")
    try:
        racine = hub.resolve(strict=True)
        candidate = racine / chemin_relatif
        if candidate.is_symlink():
            raise ErreurHub(f"Lien symbolique interdit pour l'écriture : {relatif}.")
        cible = candidate.resolve(strict=True)
        cible.relative_to(racine)
    except ErreurHub:
        raise
    except (OSError, ValueError) as exc:
        raise ErreurHub(f"Fichier du hub introuvable ou non autorisé : {relatif}.") from exc
    if not cible.is_file():
        raise ErreurHub(f"Fichier du hub introuvable : {relatif}.")
    if relatif.startswith("projets/") and cible.parent != (racine / "projets"):
        raise ErreurHub(f"Fiche de projet non autorisée : {relatif}.")
    if relatif == "decisions.md" and cible.parent != racine:
        raise ErreurHub("Le fichier decisions.md doit être à la racine du hub.")
    return relatif, cible


@contextmanager
def _verrou(hub: Path) -> Iterator[None]:
    git = hub / ".git"
    if not git.is_dir():
        raise ErreurHub(f"Le hub n'est pas un dépôt git : {hub}")
    chemin = str((git / "hub-mcp.lock").resolve())
    with _GARDE_VERROUS:
        verrou_thread = _VERROUS_THREADS.setdefault(chemin, threading.Lock())
    with verrou_thread:
        try:
            with open(chemin, "a", encoding="utf-8") as fichier_verrou:
                fcntl.flock(fichier_verrou.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fichier_verrou.fileno(), fcntl.LOCK_UN)
        except OSError as exc:
            raise ErreurHub(f"Impossible de verrouiller le hub : {exc}") from exc


def _lire_exactement(cible: Path, relatif: str) -> str:
    try:
        with cible.open("r", encoding="utf-8", newline="") as flux:
            return flux.read()
    except (OSError, UnicodeError) as exc:
        raise ErreurHub(f"Impossible de lire {relatif} : {exc}") from exc


def _ecrire_exactement(cible: Path, contenu: str) -> None:
    with cible.open("w", encoding="utf-8", newline="") as flux:
        flux.write(contenu)


def modifier_et_commiter(
    hub: Path,
    relatif: str,
    transformer: Callable[[str], str],
    message: str,
) -> tuple[str, str]:
    """Transforme et commite un fichier dans une unique section critique."""
    hub = Path(hub)
    if not callable(transformer):
        raise ErreurHub("La transformation du fichier est invalide.")
    verifier_texte(message)

    with _verrou(hub):
        relatif, cible = _relatif_autorise(hub, relatif)
        original = _lire_exactement(cible, relatif)
        etat = _commande_git(hub, "status", "--porcelain", "--", relatif).stdout.strip()
        if etat:
            raise ErreurHub(f"Écriture refusée : {relatif} contient déjà des modifications non commitées.")
        try:
            final = transformer(original)
        except ErreurHub:
            raise
        except Exception as exc:
            raise ErreurHub(f"Impossible de transformer {relatif} : {exc}") from exc
        if not isinstance(final, str):
            raise ErreurHub("La transformation doit produire du texte.")
        if final == original:
            raise ErreurHub(f"Aucune modification à commiter dans {relatif}.")
        try:
            _ecrire_exactement(cible, final)
            _commande_git(
                hub,
                "commit",
                "--only",
                "--no-gpg-sign",
                "-m",
                message,
                "--",
                relatif,
            )
        except (OSError, UnicodeError, ErreurHub) as exc:
            try:
                _ecrire_exactement(cible, original)
            except OSError:
                pass
            if isinstance(exc, ErreurHub):
                raise
            raise ErreurHub(f"Impossible d'écrire {relatif} : {exc}") from exc
        commit = _commande_git(hub, "rev-parse", "--short", "HEAD").stdout.strip()
        return final, commit


def ecrire_et_commiter(hub: Path, relatif: str, nouveau_contenu: str, message: str) -> str:
    """Écrit un contenu déjà calculé ; préférer ``modifier_et_commiter`` en concurrence."""
    if not isinstance(nouveau_contenu, str):
        raise ErreurHub("Le nouveau contenu doit être du texte.")
    _, commit = modifier_et_commiter(hub, relatif, lambda _: nouveau_contenu, message)
    return commit
