"""Écriture et commit isolé d'un fichier autorisé du hub."""

from __future__ import annotations

import difflib
import fcntl
import re
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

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
        cible = (racine / chemin_relatif).resolve(strict=True)
        cible.relative_to(racine)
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


def _position_dans_courant(base: list[str], courant: list[str], position: int) -> int | None:
    comparaison = difflib.SequenceMatcher(a=base, b=courant, autojunk=False)
    for bloc in comparaison.get_matching_blocks():
        if bloc.a <= position <= bloc.a + bloc.size:
            return bloc.b + (position - bloc.a)
    return None


def _fusionner_changement_concurrent(base: str, propose: str, courant: str) -> str:
    """Réapplique au contenu courant le diff calculé avant la prise du verrou."""
    if base == courant:
        return propose
    base_lignes = base.splitlines(keepends=True)
    propose_lignes = propose.splitlines(keepends=True)
    courant_lignes = courant.splitlines(keepends=True)
    changements = [
        opcode
        for opcode in difflib.SequenceMatcher(a=base_lignes, b=propose_lignes, autojunk=False).get_opcodes()
        if opcode[0] != "equal"
    ]
    resultat = list(courant_lignes)
    operations: list[tuple[int, int, list[str]]] = []
    for _, debut_base, fin_base, debut_nouveau, fin_nouveau in changements:
        debut_courant = _position_dans_courant(base_lignes, courant_lignes, debut_base)
        fin_courant = _position_dans_courant(base_lignes, courant_lignes, fin_base)
        if debut_courant is None or fin_courant is None:
            raise ErreurHub("La fiche a changé pendant l'écriture ; modification concurrente à recommencer.")
        if base_lignes[debut_base:fin_base] != courant_lignes[debut_courant:fin_courant]:
            raise ErreurHub("La même zone de la fiche a changé pendant l'écriture.")
        operations.append((debut_courant, fin_courant, propose_lignes[debut_nouveau:fin_nouveau]))
    for debut, fin, remplacement in reversed(operations):
        resultat[debut:fin] = remplacement
    return "".join(resultat)


def ecrire_et_commiter(hub: Path, relatif: str, nouveau_contenu: str, message: str) -> str:
    """Écrit un fichier autorisé et crée un commit qui ne contient que ce fichier."""
    hub = Path(hub)
    relatif, cible = _relatif_autorise(hub, relatif)
    if not isinstance(nouveau_contenu, str):
        raise ErreurHub("Le nouveau contenu doit être du texte.")
    verifier_texte(message)
    try:
        base_avant_verrou = cible.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ErreurHub(f"Impossible de lire {relatif} : {exc}") from exc

    with _verrou(hub):
        etat = _commande_git(hub, "status", "--porcelain", "--", relatif).stdout.strip()
        if etat:
            raise ErreurHub(f"Écriture refusée : {relatif} contient déjà des modifications non commitées.")
        try:
            original = cible.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ErreurHub(f"Impossible de relire {relatif} : {exc}") from exc
        final = _fusionner_changement_concurrent(base_avant_verrou, nouveau_contenu, original)
        if final == original:
            raise ErreurHub(f"Aucune modification à commiter dans {relatif}.")
        try:
            cible.write_text(final, encoding="utf-8")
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
                cible.write_text(original, encoding="utf-8")
            except OSError:
                pass
            if isinstance(exc, ErreurHub):
                raise
            raise ErreurHub(f"Impossible d'écrire {relatif} : {exc}") from exc
        return _commande_git(hub, "rev-parse", "--short", "HEAD").stdout.strip()
