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
    from hub_mcp.git import modifier_et_commiter

    hub = _hub_git(tmp_path)

    def ajouter(texte: str) -> str:
        _, commit = modifier_et_commiter(
            hub,
            "projets/alpha.md",
            lambda contenu: noter(contenu, texte, date(2026, 12, 10)),
            f"hub-mcp : {texte} (alpha)",
        )
        return commit

    with ThreadPoolExecutor(max_workers=2) as pool:
        commits = list(pool.map(ajouter, ["note A", "note B"]))
    assert len(set(commits)) == 2
    final = (hub / "projets" / "alpha.md").read_text(encoding="utf-8")
    assert "note A" in final and "note B" in final
    assert _git(hub, "rev-list", "--count", "HEAD") == "3"


def test_dix_transformations_sous_verrou_font_dix_commits_sans_doublon(tmp_path):
    from datetime import date
    from hub_mcp.git import modifier_et_commiter

    hub = _hub_git(tmp_path)
    cible = hub / "projets" / "epsilon.md"  # pas encore de Journal

    def ajouter(index: int) -> str:
        _, commit = modifier_et_commiter(
            hub,
            "projets/epsilon.md",
            lambda contenu: noter(contenu, f"note {index}", date(2026, 12, 10)),
            f"hub-mcp : note {index} (epsilon)",
        )
        return commit

    with ThreadPoolExecutor(max_workers=10) as pool:
        commits = list(pool.map(ajouter, range(10)))
    final = cible.read_text(encoding="utf-8")
    assert len(set(commits)) == 10
    assert final.count("## Journal") == 1
    assert final.count("- 2026-12-10 : note ") == 10
    assert all(f"note {index}" in final for index in range(10))
    assert _git(hub, "rev-list", "--count", "HEAD") == "11"


def test_fins_de_ligne_crlf_sont_conservees_bout_en_bout(tmp_path):
    from datetime import date
    from hub_mcp.git import modifier_et_commiter

    hub = _hub_git(tmp_path)
    cible = hub / "projets" / "epsilon.md"
    crlf = cible.read_bytes().replace(b"\n", b"\r\n")
    cible.write_bytes(crlf)
    _git(hub, "add", "projets/epsilon.md")
    _git(hub, "commit", "-q", "--no-gpg-sign", "-m", "crlf")
    modifier_et_commiter(
        hub,
        "projets/epsilon.md",
        lambda contenu: noter(contenu, "note CRLF", date(2026, 12, 10)),
        "hub-mcp : crlf (epsilon)",
    )
    donnees = cible.read_bytes()
    assert b"\r\n" in donnees
    assert b"\n" not in donnees.replace(b"\r\n", b"")
    ajouts, suppressions, _ = _git(hub, "show", "--numstat", "--format=", "HEAD").split("\t")
    assert int(ajouts) > 0
    assert suppressions == "0"


def test_liens_symboliques_sont_ignores_en_lecture_et_refuses_en_ecriture(tmp_path):
    from hub_mcp.fiches import lister_projets
    from hub_mcp.git import modifier_et_commiter

    hub = _hub_git(tmp_path)
    (hub / "projets" / "alias.md").symlink_to("alpha.md")
    (hub / "projets" / "externe.md").symlink_to(tmp_path / "hors-hub.md")
    (tmp_path / "hors-hub.md").write_text("extérieur", encoding="utf-8")
    assert "alias" not in lister_projets(hub)
    assert "externe" not in lister_projets(hub)
    avant = (hub / "projets" / "alpha.md").read_text(encoding="utf-8")
    with pytest.raises(ErreurHub, match="symbolique"):
        modifier_et_commiter(hub, "projets/alias.md", lambda _: "écrasé", "interdit")
    assert (hub / "projets" / "alpha.md").read_text(encoding="utf-8") == avant

