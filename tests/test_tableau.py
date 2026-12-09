from __future__ import annotations

import json
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from hub_mcp.config import Config
from hub_mcp.fiches import ErreurHub
from hub_mcp.tableau import donnees_tableau, exporter_pdf, main, rendre_html


FIXTURES = Path(__file__).parent / "fixtures"
HUB = FIXTURES / "hub-exemple"
VEILLE = FIXTURES / "veille-exemple"
MAINTENANT = datetime(2026, 12, 9, 19, 40)


def _config(hub: Path = HUB, veille: Path = VEILLE) -> Config:
    return Config(
        dossier=hub.parent,
        hub=hub,
        racines=(hub, veille),
        projet_courant="alpha",
        port=8765,
        veille=veille,
    )


def _veille_avec_base(tmp_path: Path) -> Path:
    veille = tmp_path / "veille"
    shutil.copytree(VEILLE, veille)
    base = sqlite3.connect(veille / "data" / "veille.sqlite3")
    base.execute("create table articles (id integer primary key)")
    base.executemany("insert into articles default values", [()] * 42)
    base.commit()
    base.close()
    return veille


def test_donnees_tableau_agrege_les_sources_et_les_ordonne(tmp_path):
    donnees = donnees_tableau(_config(veille=_veille_avec_base(tmp_path)), MAINTENANT)

    assert donnees["mis_a_jour"] == "9 déc. à 19 h 40"
    assert [item["quoi"] for item in donnees["attentes"]] == [
        "Choisir l'API de tri",
        "Vérifier le rapport",
        "Relire la vitrine",
        "Planifier la démo",
    ]
    assert [projet["nom"] for projet in donnees["projets"]] == [
        "alpha", "beta", "gamma", "delta", "epsilon"
    ]
    assert {
        cle: donnees["projets"][0][cle]
        for cle in ("phase", "etapes_faites", "etapes_total", "blocages")
    } == {"phase": "Phase 1", "etapes_faites": 2, "etapes_total": 5, "blocages": 2}
    assert donnees["projets"][1]["phase"] == "En parallèle"

    veille = donnees["veille"]
    assert veille is not None
    assert (veille["sources_ok"], veille["sources_total"]) == (15, 15)
    assert veille["articles"] == 42
    assert veille["nouveautes"] == 6
    assert [item["titre"] for item in veille["trouvailles"]] == [
        "Un harnais d'agent plus lisible",
        "Discussion Hacker News prioritaire",
        "Discussion Hacker News secondaire",
    ]
    assert all(item["source_id"] not in {"skills-sh", "mcp-registry"} for item in veille["trouvailles"])

    assert len(donnees["delegations"]) == 6
    assert donnees["delegations"][0] == {
        "agent": "Codex",
        "chantier": "tableau",
        "titre": "Finaliser le tableau",
        "mode": "développement",
        "resultat": "succès",
        "duree_minutes": 2,
    }
    assert donnees["delegations"][1]["duree_minutes"] == 1
    assert all(item["titre"] != "Tâche ancienne exclue" for item in donnees["delegations"])


def test_sources_absentes_masquent_les_blocs_sans_exception(tmp_path):
    donnees = donnees_tableau(_config(tmp_path / "hub-absent", tmp_path / "veille-absente"), MAINTENANT)
    assert donnees["attentes"] == []
    assert donnees["projets"] == []
    assert donnees["veille"] is None
    assert donnees["delegations"] == []


def test_rendre_html_est_autonome_fidele_et_echappe_les_textes(tmp_path):
    donnees = donnees_tableau(_config(veille=_veille_avec_base(tmp_path)), MAINTENANT)
    donnees["projets"][0]["prochaine_etape"] = '<script>alert("fiche")</script>'
    html = rendre_html(donnees)

    assert html.startswith("<!DOCTYPE html>")
    assert "Ce qui t'attend" in html
    assert ">Projets<" in html
    assert "Dernière veille — 9 décembre" in html
    assert ">Délégations récentes<" in html
    assert 'href="/tableau.pdf"' in html
    assert '<div class="note">' not in html
    assert "&lt;script&gt;alert(&quot;fiche&quot;)&lt;/script&gt;" in html
    assert '<script>alert("fiche")</script>' not in html
    ligne_alpha = next(ligne for ligne in re.findall(r"<tr>.*?</tr>", html, re.DOTALL) if ">alpha<" in ligne)
    assert ligne_alpha.count('<i class="faite"></i>') == 2
    assert ligne_alpha.count("<i></i>") == 3
    urls = re.findall(r'https?://[^"< ]+', html)
    assert urls == [
        "https://example.test/claude-harness",
        "https://example.test/hn-high",
        "https://example.test/hn-low",
        "https://github.com/heydamir/unslop",
    ]
    assert "<link" not in html and "@import" not in html


def test_rendre_html_convertit_le_code_markdown_inline_et_echappe_son_contenu():
    html = rendre_html({
        "attentes": [{
            "quoi": "Se connecter",
            "pourquoi": "Lancer `claude auth <login>` maintenant",
            "quand": "Aujourd'hui",
        }],
    })

    assert "Lancer <code>claude auth &lt;login&gt;</code> maintenant" in html
    assert "code {" in html
    assert "font-family: ui-monospace" in html
    assert "background: var(--accent-pale)" in html
    assert "border-radius: var(--r-in)" in html


def test_rendre_html_affiche_non_renseignee_pour_une_prochaine_etape_absente():
    html = rendre_html({"projets": [{"nom": "alpha", "prochaine_etape": None}]})

    assert '<td class="prochaine non-renseignee">Non renseignée</td>' in html
    assert ".non-renseignee { color: var(--texte-3); }" in html


def test_rendre_html_tronque_une_prochaine_etape_longue_et_conserve_le_title():
    texte = (
        "Préparer une démonstration particulièrement détaillée du tableau de bord afin de montrer "
        "clairement toutes les informations utiles aux personnes qui suivent les différents projets "
        "du laboratoire"
    )
    html = rendre_html({"projets": [{"nom": "alpha", "prochaine_etape": texte}]})
    cellule = re.search(r'<td class="prochaine" title="([^"]+)">(.*?)</td>', html)

    assert cellule is not None
    assert cellule.group(1) == texte
    assert cellule.group(2).endswith("…")
    assert len(cellule.group(2)) <= 160
    assert cellule.group(2)[-2] != " "
    assert cellule.group(2) != texte


def test_rendre_html_prefixe_une_version_seule_du_changelog_claude_code():
    html = rendre_html({
        "veille": {
            "date_longue": "9 décembre",
            "trouvailles": [{
                "titre": "v2.1.340",
                "source_id": "claude-code-changelog",
                "source": "Changelog Claude Code",
                "date": "9 déc.",
            }],
        },
    })

    assert "<span>Claude Code v2.1.340</span>" in html


def test_rendre_html_affiche_le_chantier_et_le_titre_des_delegations():
    html = rendre_html({
        "delegations": [{
            "agent": "Codex",
            "chantier": "hub-mcp",
            "titre": "construction",
            "mode": "développement",
            "resultat": "succès",
            "duree_minutes": 8,
        }],
    })

    assert '<span class="titre">hub-mcp · construction' in html


def test_rendre_html_inclut_les_regles_d_impression_du_pdf():
    html = rendre_html({})

    assert "@page { margin: 16mm; }" in html
    impression = html.split("@media print {", 1)[1]
    assert ".bouton { display: none; }" in impression
    assert "body { background: #fff; }" in impression
    assert ".page { max-width: none; width: 100%; margin: 0; padding: 0; }" in impression
    assert ".bloc, tbody tr, .deleg { break-inside: avoid; }" in impression


def test_exporter_pdf_lance_chrome_avec_la_bonne_commande(tmp_path):
    chrome = tmp_path / "chrome-factice"
    journal = tmp_path / "arguments.json"
    capture = tmp_path / "capture.html"
    chrome.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        f"pathlib.Path({str(journal)!r}).write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
        f"pathlib.Path({str(capture)!r}).write_text(pathlib.Path(sys.argv[-1]).read_text(encoding='utf-8'), encoding='utf-8')\n"
        "sortie = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--print-to-pdf='))\n"
        "pathlib.Path(sortie).write_bytes(b'%PDF-1.4\\n%%EOF\\n')\n",
        encoding="utf-8",
    )
    chrome.chmod(0o755)
    sortie = tmp_path / "tableau.pdf"

    assert exporter_pdf("<!DOCTYPE html><p>Essai</p>", sortie, chrome) == sortie
    arguments = json.loads(journal.read_text(encoding="utf-8"))
    assert arguments[:4] == [
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={sortie}",
    ]
    assert Path(arguments[4]).suffix == ".html"
    assert capture.read_text(encoding="utf-8") == "<!DOCTYPE html><p>Essai</p>"
    assert sortie.read_bytes().startswith(b"%PDF")


def test_exporter_pdf_refuse_un_chrome_absent(tmp_path):
    with pytest.raises(ErreurHub, match="Chrome"):
        exporter_pdf("<p>Essai</p>", tmp_path / "sortie.pdf", tmp_path / "absent")


def test_main_html_ecrit_un_fichier(tmp_path, monkeypatch):
    dossier = tmp_path / "config"
    dossier.mkdir()
    (dossier / "config.toml").write_text(
        f'hub = "{HUB}"\nveille = "{VEILLE}"\nracines = []\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("LABO_IA_DIR", str(dossier))
    sortie = tmp_path / "sorties" / "tableau.html"

    assert main(["--html", str(sortie)]) == 0
    assert sortie.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
