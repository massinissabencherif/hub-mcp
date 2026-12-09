import json
import os
import subprocess
import sys
import time
from pathlib import Path

from hub_mcp.resume import main, resume


HUB = Path(__file__).parent / "fixtures" / "hub-exemple"


def test_resume_court_complet():
    texte = resume(HUB)
    assert len(texte.splitlines()) <= 40
    for nom in ("alpha", "beta", "gamma", "delta", "epsilon"):
        assert sum(nom in ligne for ligne in texte.splitlines()) == 1
    assert "Nom de domaine" in texte
    assert "API d'IA" in texte
    assert "Dépôts publics ou privés" not in texte
    assert "Outils hub" in texte


def test_main_hors_racine_et_json_invalide(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.toml").write_text(
        f'hub = "{HUB}"\nracines = ["{tmp_path / "labo"}"]\n', encoding="utf-8"
    )
    monkeypatch.setenv("LABO_IA_DIR", str(config))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO(json.dumps({"cwd": str(tmp_path / "ailleurs")})))
    assert main() == 0
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO("pas du json"))
    assert main() == 0
    assert capsys.readouterr().out == ""


def test_main_journalise_les_exceptions(tmp_path, monkeypatch):
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.toml").write_text('hub = 42\n', encoding="utf-8")
    monkeypatch.setenv("LABO_IA_DIR", str(config))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO('{}'))
    assert main() == 0
    assert (config / "hub-mcp-erreurs.log").read_text(encoding="utf-8").strip()


def test_module_sous_300_ms(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.toml").write_text(
        f'hub = "{HUB}"\nracines = ["{tmp_path}"]\n', encoding="utf-8"
    )
    env = os.environ.copy()
    env["LABO_IA_DIR"] = str(config)
    debut = time.perf_counter()
    resultat = subprocess.run(
        [sys.executable, "-m", "hub_mcp.resume"],
        input=json.dumps({"cwd": str(tmp_path)}), text=True, capture_output=True,
        env=env, cwd=Path(__file__).parents[1], timeout=1, check=True,
    )
    duree = time.perf_counter() - debut
    assert resultat.stdout
    assert duree < 0.3
    assert "mcp" not in resultat.stderr.lower()
