import asyncio
import base64
import hashlib
import shutil
from pathlib import Path
from typing import Literal

import pytest
from mcp.client import Client
from mcp.shared.exceptions import MCPError
from mcp_types import PaginatedRequestParams, Request, RequestParams
from pydantic import BaseModel, ConfigDict, Field

from hub_mcp.fiches import ErreurHub
from hub_mcp.serveur import creer_serveur
from hub_mcp.skills import charger_skill


FIXTURE_HUB = Path(__file__).parent / "fixtures" / "hub-exemple"
FIXTURE_SKILLS = Path(__file__).parent / "fixtures" / "skills"


class RequeteListeSkills(Request[PaginatedRequestParams | None, Literal["skills/list"]]):
    method: Literal["skills/list"] = "skills/list"
    params: PaginatedRequestParams | None = None


class ParamsSkill(RequestParams):
    uri: str


class RequeteSkill(Request[ParamsSkill, Literal["skills/get"]]):
    method: Literal["skills/get"] = "skills/get"
    params: ParamsSkill


class ReponseListeSkills(BaseModel):
    model_config = ConfigDict(extra="ignore")

    result_type: Literal["complete"] = Field(alias="resultType")
    skills: list[dict]
    ttl_ms: int = Field(alias="ttlMs")
    cache_scope: Literal["public"] = Field(alias="cacheScope")


class ReponseSkill(BaseModel):
    model_config = ConfigDict(extra="ignore")

    result_type: Literal["complete"] = Field(alias="resultType")
    skill: dict
    ttl_ms: int = Field(alias="ttlMs")
    cache_scope: Literal["public"] = Field(alias="cacheScope")


def _copier_skill(tmp_path: Path, nom: str = "equipe-test") -> Path:
    cible = tmp_path / nom
    shutil.copytree(FIXTURE_SKILLS / "equipe-test", cible)
    if nom != "equipe-test":
        skill_md = cible / "SKILL.md"
        skill_md.write_text(
            skill_md.read_text(encoding="utf-8").replace("name: equipe-test", f"name: {nom}"),
            encoding="utf-8",
        )
    return cible


def _ecrire_skill(dossier: Path, frontmatter: str | None) -> None:
    dossier.mkdir(parents=True)
    if frontmatter is not None:
        (dossier / "SKILL.md").write_text(frontmatter, encoding="utf-8")


def test_charger_skill_valide_transmet_frontmatter_et_fichiers_tries(tmp_path):
    dossier = _copier_skill(tmp_path)
    skill = charger_skill(dossier)

    assert skill.nom == "equipe-test"
    assert skill.dossier == dossier
    assert skill.uri == "skill://equipe-test/SKILL.md"
    assert skill.frontmatter == {
        "name": "equipe-test",
        "description": "Skill fictif pour les tests du serveur MCP",
        "tags": ["equipe", "test"],
        "metadata": {"public": True},
    }
    assert [f.chemin_relatif for f in skill.fichiers] == [
        "SKILL.md", "docs/guide.md", "exemple.py", "parametres.json",
    ]
    for fichier in skill.fichiers:
        brut = (dossier / fichier.chemin_relatif).read_bytes()
        assert fichier.uri == f"skill://equipe-test/{fichier.chemin_relatif}"
        assert fichier.digest == f"sha256:{hashlib.sha256(brut).hexdigest()}"
        assert fichier.size == len(brut)
    assert {f.chemin_relatif: f.mime for f in skill.fichiers} == {
        "SKILL.md": "text/markdown",
        "docs/guide.md": "text/markdown",
        "exemple.py": "text/x-python",
        "parametres.json": "application/json",
    }


@pytest.mark.parametrize(
    ("nom", "frontmatter"),
    [
        ("absent", None),
        ("sans-entete", "# Titre\n"),
        ("sans-description", "---\nname: sans-description\n---\n"),
        ("mauvais-nom", "---\nname: autre\ndescription: Test\n---\n"),
    ],
)
def test_charger_skill_refuse_les_skills_invalides(tmp_path, nom, frontmatter):
    dossier = tmp_path / nom
    _ecrire_skill(dossier, frontmatter)
    with pytest.raises(ErreurHub):
        charger_skill(dossier)


def test_charger_skill_refuse_un_skill_md_symbolique(tmp_path):
    source = tmp_path / "source.md"
    source.write_text("---\nname: lie\ndescription: Test\n---\n", encoding="utf-8")
    dossier = tmp_path / "lie"
    dossier.mkdir()
    (dossier / "SKILL.md").symlink_to(source)
    with pytest.raises(ErreurHub):
        charger_skill(dossier)


def test_charger_skill_ignore_caches_et_liens_symboliques(tmp_path):
    dossier = _copier_skill(tmp_path)
    (dossier / ".secret").write_text("caché", encoding="utf-8")
    (dossier / ".cache").mkdir()
    (dossier / ".cache" / "interne.txt").write_text("caché", encoding="utf-8")
    (dossier / "lien.txt").symlink_to(dossier / "docs" / "guide.md")

    skill = charger_skill(dossier)

    chemins = {f.chemin_relatif for f in skill.fichiers}
    assert ".secret" not in chemins
    assert ".cache/interne.txt" not in chemins
    assert "lien.txt" not in chemins


def test_charger_skill_refuse_plus_de_512_fichiers(tmp_path):
    dossier = tmp_path / "trop-grand"
    _ecrire_skill(dossier, "---\nname: trop-grand\ndescription: Test\n---\n")
    for numero in range(512):
        (dossier / f"f-{numero:03}.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ErreurHub, match="512"):
        charger_skill(dossier)


def test_protocole_skills_et_resources(tmp_path):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        serveur = creer_serveur(FIXTURE_HUB, skills=[dossier])
        async with Client(serveur) as client:
            assert client.protocol_version == "2026-07-28"
            assert client.server_capabilities.resources is not None
            assert client.server_capabilities.extensions == {
                "io.modelcontextprotocol/skills": {}
            }

            liste = await client.session.send_request(
                RequeteListeSkills(params=PaginatedRequestParams(cursor="ignoré")),
                ReponseListeSkills,
            )
            attendu = charger_skill(dossier)
            ressources = [
                {"uri": f.uri, "digest": f.digest, "size": f.size}
                for f in attendu.fichiers
            ]
            skill_attendu = {
                "uri": attendu.uri,
                "frontmatter": attendu.frontmatter,
                "resources": ressources,
            }
            assert liste.model_dump(by_alias=True) == {
                "resultType": "complete",
                "skills": [skill_attendu],
                "ttlMs": 60000,
                "cacheScope": "public",
            }

            obtenu = await client.session.send_request(
                RequeteSkill(params=ParamsSkill(uri=attendu.uri)),
                ReponseSkill,
            )
            assert obtenu.model_dump(by_alias=True) == {
                "resultType": "complete",
                "skill": skill_attendu,
                "ttlMs": 60000,
                "cacheScope": "public",
            }

            guide = next(f for f in attendu.fichiers if f.chemin_relatif == "docs/guide.md")
            lu = await client.read_resource(guide.uri, cache_mode="bypass")
            contenu = lu.contents[0]
            assert contenu.mime_type == "text/markdown"
            assert contenu.text.encode("utf-8") == (dossier / "docs" / "guide.md").read_bytes()
            assert f"sha256:{hashlib.sha256(contenu.text.encode()).hexdigest()}" == guide.digest
            assert lu.result_type == "complete"
            assert lu.ttl_ms == 60000
            assert lu.cache_scope == "public"

            binaire = dossier / "donnees.bin"
            binaire.write_bytes(b"\xff\x00\x80")
            # Un nouveau serveur découvre aussi les nouveaux fichiers et les sert en blob.
        async with Client(creer_serveur(FIXTURE_HUB, skills=[dossier])) as client:
            liste = await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            entree = next(r for r in liste.skills[0]["resources"] if r["uri"].endswith("donnees.bin"))
            lu = await client.read_resource(entree["uri"], cache_mode="bypass")
            assert lu.contents[0].mime_type == "application/octet-stream"
            assert base64.b64decode(lu.contents[0].blob) == b"\xff\x00\x80"
    asyncio.run(scenario())


def test_erreurs_inconnues_et_digest_renouvele(tmp_path):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        chemin = dossier / "docs" / "guide.md"
        async with Client(creer_serveur(FIXTURE_HUB, skills=[dossier])) as client:
            with pytest.raises(MCPError) as get_inconnu:
                await client.session.send_request(
                    RequeteSkill(params=ParamsSkill(uri="skill://inconnu/SKILL.md")),
                    ReponseSkill,
                )
            assert get_inconnu.value.code == -32602

            with pytest.raises(MCPError) as lecture_inconnue:
                await client.read_resource("skill://equipe-test/inconnu.txt", cache_mode="bypass")
            assert lecture_inconnue.value.code == -32602

            avant = await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            digest_avant = next(
                r["digest"] for r in avant.skills[0]["resources"] if r["uri"].endswith("docs/guide.md")
            )
            chemin.write_text("contenu modifié\n", encoding="utf-8")
            apres = await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            digest_apres = next(
                r["digest"] for r in apres.skills[0]["resources"] if r["uri"].endswith("docs/guide.md")
            )
            assert digest_apres != digest_avant
            assert digest_apres == f"sha256:{hashlib.sha256(chemin.read_bytes()).hexdigest()}"
            relu = await client.read_resource("skill://equipe-test/docs/guide.md", cache_mode="bypass")
            assert relu.contents[0].text.encode("utf-8") == chemin.read_bytes()
            chemin.write_bytes(b"\xff\x00\x80")
            relu_binaire = await client.read_resource(
                "skill://equipe-test/docs/guide.md", cache_mode="bypass"
            )
            assert relu_binaire.contents[0].mime_type == "application/octet-stream"
            assert base64.b64decode(relu_binaire.contents[0].blob) == b"\xff\x00\x80"
    asyncio.run(scenario())


def test_les_dix_outils_existants_restent_disponibles(tmp_path):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        async with Client(creer_serveur(FIXTURE_HUB, skills=[dossier])) as client:
            outils = await client.list_tools(cache_mode="bypass")
            assert len(outils.tools) == 10
    asyncio.run(scenario())
