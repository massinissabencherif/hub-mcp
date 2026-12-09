import difflib
from datetime import date
from pathlib import Path

import pytest

from hub_mcp.fiches import (
    ErreurHub,
    ajouter_blocage,
    ajouter_decision,
    cocher_etape,
    lever_blocage,
    lire_decisions,
    lire_fiche,
    lire_roadmap,
    lister_projets,
    noter,
    remplacer_prochaine_etape,
    verifier_texte,
)


HUB = Path(__file__).parent / "fixtures" / "hub-exemple"


def _contenu(nom: str) -> str:
    return (HUB / "projets" / f"{nom}.md").read_text(encoding="utf-8")


def _lignes_modifiees(avant: str, apres: str) -> list[str]:
    return [
        ligne
        for ligne in difflib.unified_diff(avant.splitlines(), apres.splitlines())
        if ligne.startswith(("+", "-")) and not ligne.startswith(("+++", "---"))
    ]


def test_lire_les_cinq_formes_de_fiches():
    assert lister_projets(HUB) == ["alpha", "beta", "delta", "epsilon", "gamma"]
    alpha = lire_fiche(HUB, "alpha")
    assert alpha.titre == "Projet — Alpha, collecte automatisée (phase 1)"
    assert alpha.statut == "Étapes 1 et 2 terminées le 2026-12-09."
    assert [(e.numero, e.faite) for e in alpha.etapes] == [
        (1, True), (2, True), (3, False), (4, False), (5, False)
    ]
    assert alpha.prochaine_etape == "Étape 3 : tri et résumé par l'IA."
    assert len(alpha.blocages) == 2
    assert alpha.journal[-1] == "2026-12-09 : étapes 1 et 2 terminées."

    beta = lire_fiche(HUB, "beta")
    assert beta.statut == "Publier le dépôt."
    assert beta.blocages == []
    for nom in ("gamma", "delta", "epsilon"):
        assert lire_fiche(HUB, nom).blocages == []


@pytest.mark.parametrize("nom", ["../x", "Alpha", "inconnu"])
def test_nom_de_projet_invalide(nom):
    with pytest.raises(ErreurHub):
        lire_fiche(HUB, nom)


def test_roadmap_et_questions_multilignes():
    resultat = lire_roadmap(HUB)
    assert [p["titre"] for p in resultat["phases"]] == [
        "Phase 0 — Fondations",
        "Phase 1 — Collecte automatisée → `projets/alpha.md`",
        "Phase 2 — Application d'entraînement → `projets/gamma.md`",
    ]
    assert len(resultat["phases"][0]["cases"]) == 3
    assert resultat["phases"][0]["cases"][0]["faite"] is True
    assert len(resultat["questions"]) == 3
    assert "modèle économique recommandé" in resultat["questions"][1]["texte"]


def test_decisions_et_filtre_insensible_a_la_casse():
    assert len(lire_decisions(HUB)) == 3
    resultat = lire_decisions(HUB, "ROBOTS")
    assert resultat == [{
        "date": "2026-12-09",
        "decision": "On respecte robots.txt, sans contournement",
        "pourquoi": "Collecte durable et défendable",
    }]


def test_ecritures_chirurgicales_et_sections_absentes():
    jour = date(2026, 12, 10)

    alpha = _contenu("alpha")
    nouveau = noter(alpha, "nouvelle note", jour)
    assert _lignes_modifiees(alpha, nouveau) == ["+- 2026-12-10 : nouvelle note"]

    nouveau = remplacer_prochaine_etape(alpha, "Faire le lot suivant.")
    assert "## Architecture\n\n```\nsources → collecteurs → base → rapport\n```" in nouveau
    assert "## Prochaine étape\n\nFaire le lot suivant." in nouveau

    nouveau = ajouter_blocage(alpha, "Une dépendance manque")
    assert "+- Une dépendance manque" in _lignes_modifiees(alpha, nouveau)

    nouveau = lever_blocage(alpha, 1, jour, "filtre prévu")
    assert "- ~~**Classements sans date** → filtrer avant l'IA.~~ — levé le 2026-12-10 : filtre prévu" in nouveau
    assert len(lire_fiche_depuis_texte(nouveau).blocages) == 1

    nouveau = cocher_etape(alpha, 3, True)
    assert _lignes_modifiees(alpha, nouveau) == [
        "-3. [ ] Tri et résumé par l'IA", "+3. [x] Tri et résumé par l'IA"
    ]

    gamma = _contenu("gamma")
    nouveau = ajouter_blocage(gamma, "Choisir une API")
    assert nouveau.index("## Prochaine étape") < nouveau.index("## Blocages") < nouveau.index("## Journal")

    epsilon = _contenu("epsilon")
    nouveau = noter(epsilon, "première note", jour)
    assert nouveau.endswith("## Journal\n\n- 2026-12-10 : première note\n")

    decisions = (HUB / "decisions.md").read_text(encoding="utf-8")
    nouveau = ajouter_decision(decisions, "Choix local", "Plus rapide", jour)
    assert _lignes_modifiees(decisions, nouveau) == [
        "+| 2026-12-10 | Choix local | Plus rapide |"
    ]


def lire_fiche_depuis_texte(contenu: str):
    """Utilitaire sans modifier la fixture suivie."""
    import tempfile
    with tempfile.TemporaryDirectory() as dossier:
        hub = Path(dossier)
        (hub / "projets").mkdir()
        (hub / "projets" / "x.md").write_text(contenu, encoding="utf-8")
        return lire_fiche(hub, "x")


@pytest.mark.parametrize("fonction,args", [
    (cocher_etape, (99, True)),
    (lever_blocage, (99, date(2026, 12, 10), "")),
])
def test_numero_invalide(fonction, args):
    with pytest.raises(ErreurHub):
        fonction(_contenu("alpha"), *args)


@pytest.mark.parametrize("texte", [
    "sk-abcdefghijklmnopqrstuvwx",
    'password="‹masqué›"',
    "x" * 2001,
])
def test_verifier_texte_refuse_secret_et_longueur(texte):
    with pytest.raises(ErreurHub):
        verifier_texte(texte)

