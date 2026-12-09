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
from mcp.server.mcpserver.resources.templates import DEFAULT_RESOURCE_SECURITY, ResourceTemplate
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS, PaginatedRequestParams, RequestParams
from pydantic import PrivateAttr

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
    """Ressource éphémère dont le contenu et le MIME sont déterminés à la lecture."""

    _contenu: bytes = PrivateAttr()

    def __init__(self, contenu: bytes, **donnees: Any):
        super().__init__(**donnees)
        self._contenu = contenu

    async def read(self) -> str | bytes:
        if _mime_textuel(self.mime_type):
            try:
                return self._contenu.decode("utf-8")
            except UnicodeDecodeError:
                return self._contenu
        return self._contenu


class _ModeleRessourceSkill(ResourceTemplate):
    """Modèle sécurisé produisant une ressource indépendante par requête."""

    _lecture_uri: Callable[[str, str], tuple[bytes, str]] = PrivateAttr()

    @classmethod
    def creer(cls, lecture_uri: Callable[[str, str], tuple[bytes, str]]) -> _ModeleRessourceSkill:
        def parametres(nom: str, chemin: str) -> bytes:
            raise AssertionError("Le modèle crée directement sa ressource")

        modele = cls.from_function(
            parametres,
            uri_template="skill://{nom}/{+chemin}",
            name="fichier-skill",
            description="Fichier d'un skill servi par le hub",
            security=DEFAULT_RESOURCE_SECURITY,
        )
        modele._lecture_uri = lecture_uri
        return modele

    async def create_resource(self, uri: str, params: dict[str, Any], context: Any) -> Resource:
        nom = str(params["nom"])
        brut, mime = await asyncio.to_thread(self._lecture_uri, nom, uri)
        return _RessourceSkill(
            brut,
            uri=uri,
            name=f"{nom}/{params['chemin']}",
            description=f"Fichier du skill {nom}",
            mime_type=mime,
        )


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
    if not isinstance(donnees.get("name"), str) or not donnees["name"].strip():
        raise _erreur("le champ YAML 'name' est obligatoire et doit être une chaîne")
    if not isinstance(donnees.get("description"), str) or not donnees["description"].strip():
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


def _mime_textuel(mime: str) -> bool:
    mime = mime.casefold().split(";", 1)[0].strip()
    return (
        mime.startswith("text/")
        or mime in {"application/json", "application/xml"}
        or mime.endswith("+json")
        or mime.endswith("+xml")
    )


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


def _taille_fichier(chemin: Path, racine_resolue: Path) -> int:
    try:
        if chemin.is_symlink():
            raise OSError("lien symbolique refusé")
        resolu = chemin.resolve(strict=True)
        if not resolu.is_relative_to(racine_resolue):
            raise OSError("chemin hors du skill")
        informations = chemin.stat(follow_symlinks=False)
        if not stat.S_ISREG(informations.st_mode):
            raise OSError("fichier non ordinaire")
        return informations.st_size
    except OSError as exc:
        raise _erreur(f"impossible d'inspecter {chemin}") from exc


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
    except OSError as exc:
        raise _erreur(f"impossible de résoudre {dossier}") from exc

    chemins = _fichiers_ordinaires(dossier)
    if len(chemins) > MAX_FICHIERS:
        raise _erreur(f"plus de {MAX_FICHIERS} fichiers dans {dossier}")

    tailles: dict[Path, int] = {}
    octets_declares = 0
    for chemin in chemins:
        taille = _taille_fichier(chemin, racine_resolue)
        octets_declares += taille
        if octets_declares > MAX_OCTETS:
            raise _erreur(f"plus de 16 Mio de fichiers dans {dossier}")
        tailles[chemin] = taille

    try:
        brut_skill = skill_md.read_bytes()
    except OSError as exc:
        raise _erreur(f"impossible de lire {skill_md}") from exc
    donnees = _frontmatter(brut_skill, skill_md)
    nom = donnees["name"]
    if nom != racine_resolue.name:
        raise _erreur(f"le nom YAML {nom!r} diffère du dossier {racine_resolue.name!r}")

    fichiers: list[FichierSkill] = []
    octets = 0
    for chemin in chemins:
        try:
            taille = _taille_fichier(chemin, racine_resolue)
            octets_declares += taille - tailles[chemin]
            tailles[chemin] = taille
            if octets_declares > MAX_OCTETS:
                raise _erreur(f"plus de 16 Mio de fichiers dans {dossier}")
            brut = brut_skill if chemin == skill_md else chemin.read_bytes()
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

    def _charger_nom(self, nom: str) -> SkillServi | None:
        for dossier in self._dossiers:
            try:
                if dossier.resolve(strict=True).name != nom:
                    continue
                skill = charger_skill(dossier)
            except ErreurHub:
                continue
            except OSError:
                continue
            if skill.nom == nom:
                return skill
        return None

    def _lire_uri(self, nom: str, uri: str) -> tuple[bytes, str]:
        skill = self._charger_nom(nom)
        if skill is None:
            raise MCPError(INVALID_PARAMS, f"Aucun fichier de skill n'est servi à {uri}")
        return lire_fichier_skill([skill], uri)

    def installer_modele_ressources(self, serveur: Any) -> None:
        """Enregistre le modèle, non représentable par ``ResourceBinding`` en MCP 2.3."""
        modele = _ModeleRessourceSkill.creer(self._lire_uri)
        serveur._resource_manager._templates[modele.uri_template] = modele

    async def _lister(self, _ctx: Any, _params: _ParamsListeSkills) -> dict[str, Any]:
        skills = await asyncio.to_thread(self._catalogue)
        return {
            "resultType": "complete",
            "skills": [_skill_json(skill) for skill in skills],
            "ttlMs": TTL_MS,
            "cacheScope": "public",
        }

    async def _obtenir(self, _ctx: Any, params: _ParamsObtenirSkill) -> dict[str, Any]:
        skills = await asyncio.to_thread(self._catalogue)
        skill = next((skill for skill in skills if skill.uri == params.uri), None)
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
        return ()
