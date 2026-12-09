import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from hub_mcp.fiches import ErreurHub, noter
from hub_mcp.git import ecrire_et_commiter


FIXTURE = Path(__file__).parent / "fixtures" / "hub-exemple"


def _git(hub: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=hub, check=True, capture_output=True, text=True
    ).stdout.strip()


def _hub_git(tmp_path: Path) -> Path:
    hub = tmp_path / "hub"
    shutil.copytree(FIXTURE, hub)
    _git(hub, "init", "-q")
    _git(hub, "config", "user.name", "Tests")
    _git(hub, "config", "user.email", "tests@example.invalid")
    _git(hub, "add", ".")
    _git(hub, "commit", "-q", "--no-gpg-sign", "-m", "initial")
    return hub


def test_un_commit_ne_contenant_que_la_fiche(tmp_path):
    hub = _hub_git(tmp_path)
    autre = hub / "projets" / "beta.md"
    autre.write_text(autre.read_text(encoding="utf-8") + "\nlocal\n", encoding="utf-8")
    cible = hub / "projets" / "alpha.md"
    nouveau = cible.read_text(encoding="utf-8").replace("Étape 3", "Étape trois", 1)
    commit = ecrire_et_commiter(hub, "projets/alpha.md", nouveau, "hub-mcp : test (alpha)")
    assert len(commit) >= 7
    assert _git(hub, "show", "--pretty=", "--name-only", "HEAD") == "projets/alpha.md"
    assert _git(hub, "status", "--short") == "M projets/beta.md"


def test_un_autre_fichier_indexe_n_est_pas_embarque(tmp_path):
    hub = _hub_git(tmp_path)
    autre = hub / "projets" / "beta.md"
    autre.write_text(autre.read_text(encoding="utf-8") + "\nindexé\n", encoding="utf-8")
    _git(hub, "add", "projets/beta.md")
    cible = hub / "projets" / "alpha.md"
    nouveau = cible.read_text(encoding="utf-8").replace("Étape 3", "Étape trois", 1)
    ecrire_et_commiter(hub, "projets/alpha.md", nouveau, "hub-mcp : test (alpha)")
    assert _git(hub, "show", "--pretty=", "--name-only", "HEAD") == "projets/alpha.md"
    assert _git(hub, "diff", "--cached", "--name-only") == "projets/beta.md"


def test_refus_si_la_cible_est_modifiee(tmp_path):
    hub = _hub_git(tmp_path)
    cible = hub / "projets" / "alpha.md"
    cible.write_text(cible.read_text(encoding="utf-8") + "\nlocal\n", encoding="utf-8")
    avant = cible.read_text(encoding="utf-8")
    with pytest.raises(ErreurHub):
        ecrire_et_commiter(hub, "projets/alpha.md", "remplacement", "interdit")
    assert cible.read_text(encoding="utf-8") == avant
    assert _git(hub, "rev-list", "--count", "HEAD") == "1"


@pytest.mark.parametrize("relatif", ["../ailleurs.md", "ROADMAP.md", "/tmp/x"])
def test_refus_ecriture_hors_liste_blanche(tmp_path, relatif):
    hub = _hub_git(tmp_path)
    with pytest.raises(ErreurHub):
        ecrire_et_commiter(hub, relatif, "x", "interdit")


def test_deux_ecritures_paralleles_font_deux_commits_sans_perte(tmp_path):
    from datetime import date

    hub = _hub_git(tmp_path)

    def ajouter(texte: str) -> str:
        cible = hub / "projets" / "alpha.md"
        contenu = cible.read_text(encoding="utf-8")
        nouveau = noter(contenu, texte, date(2026, 12, 10))
        return ecrire_et_commiter(hub, "projets/alpha.md", nouveau, f"hub-mcp : {texte} (alpha)")

    with ThreadPoolExecutor(max_workers=2) as pool:
        commits = list(pool.map(ajouter, ["note A", "note B"]))
    assert len(set(commits)) == 2
    final = (hub / "projets" / "alpha.md").read_text(encoding="utf-8")
    assert "note A" in final and "note B" in final
    assert _git(hub, "rev-list", "--count", "HEAD") == "3"

