"""Chargement et exposition de skills via l'extension MCP officielle Skills."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import os
import stat
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from mcp.server.extension import Extension, MethodBinding, ResourceBinding
from mcp.server.mcpserver.resources import Resource
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS, PaginatedRequestParams, RequestParams

from .fiches import ErreurHub


logger = logging.getLogger(__name__)

IDENTIFIANT_EXTENSION = "io.modelcontextprotocol/skills"
VERSION_PROTOCOLE = "2026-07-28"
MAX_FICHIERS = 512
MAX_OCTETS = 16 * 1024 * 1024
TTL_MS = 60_000


@dataclass(frozen=True)
class FichierSkill:
    chemin_relatif: str
    uri: str
    digest: str
    size: int
    mime: str


@dataclass(frozen=True)
class SkillServi:
    nom: str
    dossier: Path
    uri: str
    frontmatter: dict
    fichiers: tuple[FichierSkill, ...]


class _ParamsListeSkills(PaginatedRequestParams):
    """Paramètres de skills/list ; le curseur est accepté mais non paginé."""


class _ParamsObtenirSkill(RequestParams):
    uri: str


class _RessourceSkill(Resource):
    """Ressource dont le contenu et le MIME sont déterminés à chaque lecture."""

    def __init__(self, lecture: Callable[[], tuple[bytes, str]], **donnees: Any):
        super().__init__(**donnees)
        self._lecture = lecture

    async def read(self) -> str | bytes:
        brut, mime = await asyncio.to_thread(self._lecture)
        self.mime_type = mime
        return brut if mime == "application/octet-stream" else brut.decode("utf-8")


def _erreur(message: str) -> ErreurHub:
    return ErreurHub(f"Skill invalide : {message}")


def _frontmatter(brut: bytes, fichier: Path) -> dict:
    try:
        texte = brut.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _erreur(f"{fichier} n'est pas encodé en UTF-8") from exc

    lignes = texte.splitlines(keepends=True)
    if not lignes or lignes[0].rstrip("\r\n") != "---":
        raise _erreur(f"{fichier} ne commence pas par un en-tête YAML")
    fin = next(
        (index for index, ligne in enumerate(lignes[1:], start=1) if ligne.rstrip("\r\n") == "---"),
        None,
    )
    if fin is None:
        raise _erreur(f"l'en-tête YAML de {fichier} n'est pas fermé")
    try:
        donnees = yaml.safe_load("".join(lignes[1:fin]))
    except yaml.YAMLError as exc:
        raise _erreur(f"l'en-tête YAML de {fichier} est illisible") from exc
    if not isinstance(donnees, dict):
        raise _erreur(f"l'en-tête YAML de {fichier} doit être un objet")
    if not isinstance(donnees.get("name"), str):
        raise _erreur("le champ YAML 'name' est obligatoire et doit être une chaîne")
    if not isinstance(donnees.get("description"), str):
        raise _erreur("le champ YAML 'description' est obligatoire et doit être une chaîne")
    return donnees


def _mime(chemin: Path, brut: bytes) -> str:
    try:
        brut.decode("utf-8")
    except UnicodeDecodeError:
        return "application/octet-stream"
    suffixe = chemin.suffix.casefold()
    if suffixe == ".md":
        return "text/markdown"
    if suffixe == ".py":
        return "text/x-python"
    if suffixe == ".json":
        return "application/json"
    devine, _ = mimetypes.guess_type(chemin.name)
    return devine or "text/plain"


def _fichiers_ordinaires(dossier: Path) -> list[Path]:
    fichiers: list[Path] = []
    for racine, dossiers, noms in os.walk(dossier, topdown=True, followlinks=False):
        chemin_racine = Path(racine)
        dossiers[:] = sorted(
            nom
            for nom in dossiers
            if not nom.startswith(".") and not (chemin_racine / nom).is_symlink()
        )
        for nom in noms:
            if nom.startswith("."):
                continue
            chemin = chemin_racine / nom
            if chemin.is_symlink():
                continue
            try:
                mode = chemin.stat(follow_symlinks=False).st_mode
            except OSError as exc:
                raise _erreur(f"impossible d'inspecter {chemin}") from exc
            if stat.S_ISREG(mode):
                fichiers.append(chemin)
    return sorted(fichiers, key=lambda chemin: chemin.relative_to(dossier).as_posix())


def charger_skill(dossier: Path) -> SkillServi:
    """Charge et valide un dossier de skill, sans suivre aucun lien symbolique."""
    dossier = Path(dossier).expanduser()
    if dossier.is_symlink() or not dossier.is_dir():
        raise _erreur(f"dossier absent, non ordinaire ou symbolique : {dossier}")
    skill_md = dossier / "SKILL.md"
    if skill_md.is_symlink() or not skill_md.is_file():
        raise _erreur(f"SKILL.md est absent ou symbolique dans {dossier}")

    try:
        racine_resolue = dossier.resolve(strict=True)
        brut_skill = skill_md.read_bytes()
    except OSError as exc:
        raise _erreur(f"impossible de lire {skill_md}") from exc
    donnees = _frontmatter(brut_skill, skill_md)
    nom = donnees["name"]
    if nom != dossier.name:
        raise _erreur(f"le nom YAML {nom!r} diffère du dossier {dossier.name!r}")

    chemins = _fichiers_ordinaires(dossier)
    if len(chemins) > MAX_FICHIERS:
        raise _erreur(f"plus de {MAX_FICHIERS} fichiers dans {dossier}")

    fichiers: list[FichierSkill] = []
    octets = 0
    for chemin in chemins:
        try:
            resolu = chemin.resolve(strict=True)
            if not resolu.is_relative_to(racine_resolue):
                raise _erreur(f"{chemin} sort du dossier du skill")
            brut = chemin.read_bytes()
        except ErreurHub:
            raise
        except OSError as exc:
            raise _erreur(f"impossible de lire {chemin}") from exc
        octets += len(brut)
        if octets > MAX_OCTETS:
            raise _erreur(f"plus de 16 Mio de fichiers dans {dossier}")
        relatif = chemin.relative_to(dossier).as_posix()
        fichiers.append(FichierSkill(
            chemin_relatif=relatif,
            uri=f"skill://{nom}/{relatif}",
            digest=f"sha256:{hashlib.sha256(brut).hexdigest()}",
            size=len(brut),
            mime=_mime(chemin, brut),
        ))

    return SkillServi(
        nom=nom,
        dossier=dossier,
        uri=f"skill://{nom}/SKILL.md",
        frontmatter=donnees,
        fichiers=tuple(fichiers),
    )


def catalogue(dossiers: Iterable[Path]) -> list[SkillServi]:
    """Retourne les skills valides ; chaque entrée invalide est ignorée et consignée."""
    resultat: list[SkillServi] = []
    uris: set[str] = set()
    for dossier in dossiers:
        try:
            skill = charger_skill(Path(dossier))
            if skill.uri in uris:
                raise _erreur(f"URI de skill dupliquée : {skill.uri}")
            uris.add(skill.uri)
            resultat.append(skill)
        except Exception as exc:
            logger.warning("Skill ignoré (%s) : %s", dossier, exc)
    return resultat


def lire_fichier_skill(skills: list[SkillServi], uri: str) -> tuple[bytes, str]:
    """Relit un fichier servi et renvoie ses octets courants et son type MIME."""
    for skill in skills:
        fichier = next((f for f in skill.fichiers if f.uri == uri), None)
        if fichier is None:
            continue
        chemin = skill.dossier / fichier.chemin_relatif
        try:
            racine = skill.dossier.resolve(strict=True)
            if chemin.is_symlink():
                raise OSError("lien symbolique refusé")
            resolu = chemin.resolve(strict=True)
            if not resolu.is_relative_to(racine):
                raise OSError("chemin hors du skill")
            mode = chemin.stat(follow_symlinks=False).st_mode
            if not stat.S_ISREG(mode):
                raise OSError("fichier non ordinaire")
            brut = chemin.read_bytes()
        except OSError as exc:
            raise MCPError(INVALID_PARAMS, f"Aucun fichier de skill n'est servi à {uri}") from exc
        return brut, _mime(chemin, brut)
    raise MCPError(INVALID_PARAMS, f"Aucun fichier de skill n'est servi à {uri}")


def _skill_json(skill: SkillServi) -> dict[str, Any]:
    return {
        "uri": skill.uri,
        "frontmatter": skill.frontmatter,
        "resources": [
            {"uri": fichier.uri, "digest": fichier.digest, "size": fichier.size}
            for fichier in skill.fichiers
        ],
    }


class ExtensionSkills(Extension):
    """Extension ``io.modelcontextprotocol/skills`` adossée à des dossiers locaux."""

    identifier = IDENTIFIANT_EXTENSION

    def __init__(self, dossiers: Iterable[Path]):
        self._dossiers = tuple(Path(dossier).expanduser() for dossier in dossiers)

    def settings(self) -> dict[str, Any]:
        return {}

    def _catalogue(self) -> list[SkillServi]:
        return catalogue(self._dossiers)

    async def _lister(self, _ctx: Any, _params: _ParamsListeSkills) -> dict[str, Any]:
        return {
            "resultType": "complete",
            "skills": [_skill_json(skill) for skill in self._catalogue()],
            "ttlMs": TTL_MS,
            "cacheScope": "public",
        }

    async def _obtenir(self, _ctx: Any, params: _ParamsObtenirSkill) -> dict[str, Any]:
        skill = next((skill for skill in self._catalogue() if skill.uri == params.uri), None)
        if skill is None:
            raise MCPError(INVALID_PARAMS, f"Aucun skill n'est servi à {params.uri}")
        return {
            "resultType": "complete",
            "skill": _skill_json(skill),
            "ttlMs": TTL_MS,
            "cacheScope": "public",
        }

    def methods(self) -> Sequence[MethodBinding]:
        versions = frozenset({VERSION_PROTOCOLE})
        return (
            MethodBinding("skills/list", _ParamsListeSkills, self._lister, versions),
            MethodBinding("skills/get", _ParamsObtenirSkill, self._obtenir, versions),
        )

    def resources(self) -> Sequence[ResourceBinding]:
        liaisons: list[ResourceBinding] = []
        for skill in self._catalogue():
            for fichier in skill.fichiers:
                uri = fichier.uri

                ressource = _RessourceSkill(
                    lambda uri_fichier=uri: lire_fichier_skill(self._catalogue(), uri_fichier),
                    uri=uri,
                    name=f"{skill.nom}/{fichier.chemin_relatif}",
                    description=f"Fichier du skill {skill.nom}",
                    mime_type=fichier.mime,
                )
                liaisons.append(ResourceBinding(ressource))
        return tuple(liaisons)
