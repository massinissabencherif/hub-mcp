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

from hub_mcp import skills as module_skills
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


def test_sous_dossier_symbolique_ignore(tmp_path):
    dossier = _copier_skill(tmp_path)
    exterieur = tmp_path / "exterieur"
    exterieur.mkdir()
    (exterieur / "secret.txt").write_text("hors skill", encoding="utf-8")
    (dossier / "docs-lies").symlink_to(exterieur, target_is_directory=True)

    skill = charger_skill(dossier)

    assert all(not fichier.chemin_relatif.startswith("docs-lies/") for fichier in skill.fichiers)


def test_dossier_skill_symbolique_refuse(tmp_path):
    reel = tmp_path / "reel" / "equipe-test"
    reel.parent.mkdir()
    shutil.copytree(FIXTURE_SKILLS / "equipe-test", reel)
    lien = tmp_path / "lien" / "equipe-test"
    lien.parent.mkdir()
    lien.symlink_to(reel, target_is_directory=True)

    with pytest.raises(ErreurHub, match="symbolique"):
        charger_skill(lien)


def test_charger_skill_refuse_plus_de_512_fichiers(tmp_path):
    dossier = tmp_path / "trop-grand"
    _ecrire_skill(dossier, "---\nname: trop-grand\ndescription: Test\n---\n")
    for numero in range(512):
        (dossier / f"f-{numero:03}.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ErreurHub, match="512"):
        charger_skill(dossier)


def test_limite_taille_sans_lecture(tmp_path, monkeypatch):
    dossier = tmp_path / "trop-lourd"
    _ecrire_skill(dossier, "---\nname: trop-lourd\ndescription: Test\n---\n")
    gros = dossier / "z.bin"
    gros.touch()
    with gros.open("r+b") as fichier:
        fichier.truncate(101)
    monkeypatch.setattr(module_skills, "MAX_OCTETS", 100)
    read_bytes_original = Path.read_bytes

    def lire_sous_surveillance(chemin):
        if chemin == gros:
            pytest.fail("le fichier dépassant la limite ne doit pas être lu")
        return read_bytes_original(chemin)

    monkeypatch.setattr(Path, "read_bytes", lire_sous_surveillance)

    with pytest.raises(ErreurHub, match="16 Mio"):
        charger_skill(dossier)


@pytest.mark.parametrize(
    ("nom", "contenu"),
    [
        ("non-utf8", b"\xff\xfe"),
        ("non-ferme", b"---\nname: non-ferme\ndescription: Test\n"),
        ("yaml-invalide", b"---\nname: yaml-invalide\ndescription: [\n---\n"),
        ("name-non-chaine", b"---\nname: 42\ndescription: Test\n---\n"),
        ("name-espaces", b"---\nname: '   '\ndescription: Test\n---\n"),
        ("description-vide", b"---\nname: description-vide\ndescription: ''\n---\n"),
        ("description-espaces", b"---\nname: description-espaces\ndescription: '   '\n---\n"),
    ],
)
def test_frontmatter_invalides(tmp_path, nom, contenu):
    dossier = tmp_path / nom
    dossier.mkdir()
    (dossier / "SKILL.md").write_bytes(contenu)

    with pytest.raises(ErreurHub):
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
            ressources_mcp = await client.list_resources(cache_mode="bypass")
            assert ressources_mcp.resources == []
            modeles = await client.list_resource_templates(cache_mode="bypass")
            assert [modele.uri_template for modele in modeles.resource_templates] == [
                "skill://{nom}/{+chemin}"
            ]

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


def test_lecture_fichier_ajoute_apres_demarrage(tmp_path):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        serveur = creer_serveur(FIXTURE_HUB, skills=[dossier])
        async with Client(serveur) as client:
            await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            nouveau = dossier / "docs" / "nouveau.md"
            nouveau.write_text("# Ajout à chaud\n", encoding="utf-8")

            liste = await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            entree = next(
                ressource
                for ressource in liste.skills[0]["resources"]
                if ressource["uri"] == "skill://equipe-test/docs/nouveau.md"
            )
            assert entree["digest"] == f"sha256:{hashlib.sha256(nouveau.read_bytes()).hexdigest()}"
            lu = await client.read_resource(entree["uri"], cache_mode="bypass")
            assert lu.contents[0].text == "# Ajout à chaud\n"

    asyncio.run(scenario())


def test_skill_repare_apres_demarrage_est_lisible(tmp_path):
    async def scenario():
        dossier = tmp_path / "repare"
        _ecrire_skill(dossier, "---\nname: repare\ndescription: '   '\n---\n")
        serveur = creer_serveur(FIXTURE_HUB, skills=[dossier])
        async with Client(serveur) as client:
            avant = await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            assert avant.skills == []

            contenu = "---\nname: repare\ndescription: Skill réparé\n---\n# Réparé\n"
            (dossier / "SKILL.md").write_text(contenu, encoding="utf-8")
            apres = await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            assert [skill["uri"] for skill in apres.skills] == ["skill://repare/SKILL.md"]
            lu = await client.read_resource("skill://repare/SKILL.md", cache_mode="bypass")
            assert lu.contents[0].text == contenu

    asyncio.run(scenario())


def test_lecture_fichier_supprime_renvoie_erreur(tmp_path):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        uri = "skill://equipe-test/docs/guide.md"
        async with Client(creer_serveur(FIXTURE_HUB, skills=[dossier])) as client:
            await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            (dossier / "docs" / "guide.md").unlink()
            with pytest.raises(MCPError) as erreur:
                await client.read_resource(uri, cache_mode="bypass")
            assert erreur.value.code == -32602

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "uri",
    [
        "skill://equipe-test/../autre/SKILL.md",
        "skill://equipe-test/%2e%2e/SKILL.md",
        "skill://equipe-test//etc/passwd",
        "skill://inconnu/SKILL.md",
        "file:///etc/passwd",
    ],
)
def test_uri_malveillantes_refusees(tmp_path, monkeypatch, uri):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        exterieur = tmp_path / "exterieur.txt"
        exterieur.write_text("ne pas lire", encoding="utf-8")
        read_bytes_original = Path.read_bytes

        def lire_sous_surveillance(chemin):
            if chemin == exterieur:
                pytest.fail("une URI ne doit jamais provoquer une lecture hors du skill")
            return read_bytes_original(chemin)

        monkeypatch.setattr(Path, "read_bytes", lire_sous_surveillance)
        async with Client(creer_serveur(FIXTURE_HUB, skills=[dossier])) as client:
            with pytest.raises(MCPError) as erreur:
                await client.read_resource(uri, cache_mode="bypass")
            assert erreur.value.code == -32602

    asyncio.run(scenario())


def test_lien_symbolique_remplace_apres_demarrage(tmp_path):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        guide = dossier / "docs" / "guide.md"
        exterieur = tmp_path / "exterieur.md"
        exterieur.write_text("contenu extérieur", encoding="utf-8")
        async with Client(creer_serveur(FIXTURE_HUB, skills=[dossier])) as client:
            await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            guide.unlink()
            guide.symlink_to(exterieur)
            with pytest.raises(MCPError) as erreur:
                await client.read_resource("skill://equipe-test/docs/guide.md", cache_mode="bypass")
            assert erreur.value.code == -32602

    asyncio.run(scenario())


def test_binaire_ascii_renvoye_en_blob(tmp_path):
    async def scenario():
        dossier = _copier_skill(tmp_path)
        image = dossier / "image.png"
        image.write_bytes(b"ASCII seulement")
        async with Client(creer_serveur(FIXTURE_HUB, skills=[dossier])) as client:
            lu = await client.read_resource("skill://equipe-test/image.png", cache_mode="bypass")
            assert lu.contents[0].mime_type == "image/png"
            assert base64.b64decode(lu.contents[0].blob) == b"ASCII seulement"

    asyncio.run(scenario())


def test_catalogue_mixte_serveur_demarre(tmp_path):
    async def scenario():
        valide = tmp_path / "a" / "equipe-test"
        valide.parent.mkdir()
        shutil.copytree(FIXTURE_SKILLS / "equipe-test", valide)
        doublon = tmp_path / "b" / "equipe-test"
        doublon.parent.mkdir()
        shutil.copytree(FIXTURE_SKILLS / "equipe-test", doublon)
        invalide = tmp_path / "invalide"
        _ecrire_skill(invalide, "---\nname: invalide\ndescription: ' '\n---\n")
        absent = tmp_path / "absent"

        serveur = creer_serveur(
            FIXTURE_HUB,
            skills=[valide, absent, invalide, doublon],
        )
        async with Client(serveur) as client:
            liste = await client.session.send_request(RequeteListeSkills(), ReponseListeSkills)
            assert [skill["uri"] for skill in liste.skills] == ["skill://equipe-test/SKILL.md"]
            lu = await client.read_resource("skill://equipe-test/SKILL.md", cache_mode="bypass")
            assert "name: equipe-test" in lu.contents[0].text
            outils = await client.list_tools(cache_mode="bypass")
            assert len(outils.tools) == 10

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
