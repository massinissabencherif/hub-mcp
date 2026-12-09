from pathlib import Path

import pytest

from hub_mcp.config import Config, charger_config, projet_de


def test_defauts_sans_fichier(tmp_path, monkeypatch):
    monkeypatch.setenv("LABO_IA_DIR", str(tmp_path))
    cfg = charger_config()
    assert cfg.dossier == tmp_path
    assert cfg.port == 8765
    assert cfg.projet_courant == "veille-ia"
    assert cfg.hub == Path.home() / "Desktop" / "hub"
    assert cfg.veille == Path.home() / "Desktop" / "veille-ia"
    assert cfg.skills == (Path.home() / "Desktop" / "labo-moniteur" / "skills" / "equipe-ia",)
    assert cfg.racines == (
        Path.home() / "Desktop" / "hub",
        Path.home() / "Desktop" / "veille-ia",
        Path.home() / "Desktop" / "labo-moniteur",
    )


def test_fichier_toml_et_tilde(tmp_path, monkeypatch):
    monkeypatch.setenv("LABO_IA_DIR", str(tmp_path))
    (tmp_path / "config.toml").write_text(
        'racines = ["~/x"]\nport = 9000\nprojet_courant = "app-langues"\n'
        'hub = "~/mon-hub"\nveille = "~/ma-veille"\nskills = ["~/skills/a", "~/skills/b"]\n',
        encoding="utf-8",
    )
    cfg = charger_config()
    assert cfg.racines == (Path.home() / "x",)
    assert cfg.port == 9000
    assert cfg.projet_courant == "app-langues"
    assert cfg.hub == Path.home() / "mon-hub"
    assert cfg.veille == Path.home() / "ma-veille"
    assert cfg.skills == (Path.home() / "skills" / "a", Path.home() / "skills" / "b")


@pytest.mark.parametrize(
    ("valeur", "attendu", "avertissement"),
    [
        ("[]", (), False),
        ('"~/a"', (Path.home() / "a",), False),
        ("42", (), True),
        ('["~/a", 3]', (Path.home() / "a",), True),
    ],
)
def test_config_skills_types(tmp_path, monkeypatch, caplog, valeur, attendu, avertissement):
    monkeypatch.setenv("LABO_IA_DIR", str(tmp_path))
    (tmp_path / "config.toml").write_text(f"skills = {valeur}\n", encoding="utf-8")

    cfg = charger_config()

    assert cfg.skills == attendu
    assert bool(caplog.records) is avertissement


def test_projet_de(tmp_path):
    (tmp_path / "hub").mkdir()
    (tmp_path / "veille-ia" / "src").mkdir(parents=True)
    (tmp_path / "ailleurs").mkdir()
    cfg = Config(
        dossier=tmp_path / ".labo-ia",
        hub=tmp_path / "hub",
        racines=(tmp_path / "hub", tmp_path / "veille-ia"),
        projet_courant="veille-ia",
        port=8765,
    )
    assert projet_de(tmp_path / "veille-ia" / "src", cfg) == "veille-ia"
    assert projet_de(tmp_path / "hub", cfg) == "hub"
    assert projet_de(tmp_path / "ailleurs", cfg) is None
