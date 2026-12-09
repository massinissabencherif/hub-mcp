import asyncio
import json
import shutil
import subprocess
from pathlib import Path

from mcp.client import Client

from hub_mcp.serveur import creer_serveur


FIXTURE = Path(__file__).parent / "fixtures" / "hub-exemple"
OUTILS = {
    "projets", "projet", "roadmap", "decisions", "noter", "prochaine_etape",
    "ajouter_blocage", "lever_blocage", "cocher_etape", "decider",
}


def _hub_git(tmp_path: Path) -> Path:
    hub = tmp_path / "hub"
    shutil.copytree(FIXTURE, hub)
    subprocess.run(["git", "init", "-q"], cwd=hub, check=True)
    subprocess.run(["git", "config", "user.name", "Tests"], cwd=hub, check=True)
    subprocess.run(["git", "config", "user.email", "tests@example.invalid"], cwd=hub, check=True)
    subprocess.run(["git", "add", "."], cwd=hub, check=True)
    subprocess.run(["git", "commit", "-q", "--no-gpg-sign", "-m", "initial"], cwd=hub, check=True)
    return hub


def _json(resultat):
    return json.loads(resultat.content[0].text)


def test_dix_outils_et_lecture_bout_en_bout(tmp_path):
    async def scenario():
        async with Client(creer_serveur(_hub_git(tmp_path))) as client:
            outils = await client.list_tools()
            assert {outil.name for outil in outils.tools} == OUTILS
            assert all(outil.description for outil in outils.tools)
            projets = await client.call_tool("projets", {})
            assert len(projets.content) == 5
            assert _json(projets)["nom"] == "alpha"
            alpha = await client.call_tool("projet", {"nom": "alpha"})
            assert _json(alpha)["nom"] == "alpha"
    asyncio.run(scenario())


def test_noter_commite_et_erreurs_restent_des_resultats(tmp_path):
    async def scenario():
        hub = _hub_git(tmp_path)
        async with Client(creer_serveur(hub)) as client:
            resultat = await client.call_tool("noter", {"projet": "alpha", "texte": "note MCP"})
            assert resultat.is_error is False
            assert "note MCP" in (hub / "projets" / "alpha.md").read_text(encoding="utf-8")
            inconnu = await client.call_tool("projet", {"nom": "inconnu"})
            assert inconnu.is_error is True
            avant = subprocess.run(
                ["git", "rev-list", "--count", "HEAD"], cwd=hub, check=True,
                capture_output=True, text=True,
            ).stdout.strip()
            secret = await client.call_tool("noter", {
                "projet": "alpha", "texte": "sk-abcdefghijklmnopqrstuvwx"
            })
            assert secret.is_error is True
            apres = subprocess.run(
                ["git", "rev-list", "--count", "HEAD"], cwd=hub, check=True,
                capture_output=True, text=True,
            ).stdout.strip()
            assert avant == apres
    asyncio.run(scenario())


def test_tous_les_outils_d_ecriture(tmp_path):
    async def scenario():
        hub = _hub_git(tmp_path)
        async with Client(creer_serveur(hub)) as client:
            appels = [
                ("prochaine_etape", {"projet": "alpha", "texte": "Valider le lot."}),
                ("ajouter_blocage", {"projet": "gamma", "texte": "Choisir le modèle"}),
                ("lever_blocage", {"projet": "alpha", "numero": 1, "note": "planifié"}),
                ("cocher_etape", {"projet": "alpha", "numero": 3, "fait": True}),
                ("decider", {"decision": "Rester local", "pourquoi": "Démarrage rapide"}),
            ]
            for outil, arguments in appels:
                resultat = await client.call_tool(outil, arguments)
                assert resultat.is_error is False, resultat.content
                assert _json(resultat)["commit"]
        alpha = (hub / "projets" / "alpha.md").read_text(encoding="utf-8")
        assert "Valider le lot." in alpha and "3. [x]" in alpha and "levé le" in alpha
        assert "## Blocages" in (hub / "projets" / "gamma.md").read_text(encoding="utf-8")
        assert "Rester local" in (hub / "decisions.md").read_text(encoding="utf-8")
    asyncio.run(scenario())


def test_schema_decrit_chaque_parametre_et_la_semantique_des_numeros(tmp_path):
    async def scenario():
        async with Client(creer_serveur(_hub_git(tmp_path))) as client:
            outils = {outil.name: outil for outil in (await client.list_tools()).tools}
            for outil in outils.values():
                for nom, schema in outil.input_schema.get("properties", {}).items():
                    assert schema.get("description"), f"{outil.name}.{nom} sans description"
            lever = outils["lever_blocage"].input_schema["properties"]["numero"]["description"]
            cocher = outils["cocher_etape"].input_schema["properties"]["numero"]["description"]
            assert "1" in lever and "actifs" in lever
            assert "N." in cocher
    asyncio.run(scenario())

