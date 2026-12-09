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
        "En parallèle — outil d'équipe → `projets/beta.md`",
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


def test_statut_joint_le_premier_paragraphe_et_tronque_sur_un_mot(tmp_path):
    hub = tmp_path / "hub"
    (hub / "projets").mkdir(parents=True)
    long = " ".join(["avancement"] * 30)
    (hub / "projets" / "alpha.md").write_text(
        f"# Alpha\n\n## Statut\n\nPremière ligne\n{long} seconde ligne utile\n\nParagraphe ignoré.\n",
        encoding="utf-8",
    )
    statut = lire_fiche(hub, "alpha").statut
    assert statut is not None
    assert statut.startswith("Première ligne avancement")
    assert "seconde ligne utile" not in statut  # au-delà de la limite, mais le paragraphe a été joint avant coupe
    assert len(statut) <= 160
    assert statut.endswith("…")
    assert not statut[:-1].endswith("avanc")


@pytest.mark.parametrize("dangereux", ["Nouvelle étape\n## Journal", "Milieu ## Statut\nfin", "commande\n```"])
def test_toutes_les_ecritures_aplatissent_la_structure_markdown(dangereux):
    jour = date(2026, 12, 10)
    alpha = _contenu("alpha")
    decisions = (HUB / "decisions.md").read_text(encoding="utf-8")
    operations = [
        (alpha, remplacer_prochaine_etape(alpha, dangereux)),
        (alpha, noter(alpha, dangereux, jour)),
        (alpha, ajouter_blocage(alpha, dangereux)),
        (alpha, lever_blocage(alpha, 1, jour, dangereux)),
        (decisions, ajouter_decision(decisions, dangereux, "raison", jour)),
    ]
    for avant, resultat in operations:
        assert resultat.count("\n## Journal") == avant.count("\n## Journal")
        assert resultat.count("\n```") == avant.count("\n```")
        assert " ".join(dangereux.split()) in resultat


def test_lever_blocage_prend_une_puce_multiligne_et_un_paragraphe_libre():
    jour = date(2026, 12, 10)
    multiligne = "# Alpha\n\n## Blocages\n\n- Premier blocage à traiter\n  avec sa continuation.\n- Second.\n"
    resultat = lever_blocage(multiligne, 1, jour, "résolu")
    assert "- ~~Premier blocage à traiter avec sa continuation.~~ — levé le 2026-12-10 : résolu" in resultat
    assert "\n  avec sa continuation" not in resultat

    paragraphe = "# Alpha\n\n## Blocages\n\nUn blocage libre\nsur deux lignes.\n"
    resultat = lever_blocage(paragraphe, 1, jour)
    assert "~~Un blocage libre sur deux lignes.~~ — levé le 2026-12-10" in resultat


def test_titres_dans_blocs_de_code_ne_sont_pas_des_sections():
    contenu = (
        "# Alpha\n\n## Architecture\n\n```md\n## Journal\n```\n\n"
        "## Prochaine étape\n\n```sh\n## commentaire\necho ok\n```\n\n"
        "## Journal\n\n- 2026-12-09 : vraie note\n"
    )
    note = noter(contenu, "nouvelle note", date(2026, 12, 10))
    assert "```md\n## Journal\n```" in note
    assert note.index("nouvelle note") > note.rindex("## Journal")
    remplace = remplacer_prochaine_etape(contenu, "Faire la suite")
    assert "## Prochaine étape\n\nFaire la suite\n\n## Journal" in remplace
    assert "## commentaire" not in remplace


def test_ajout_dans_section_compacte_preserve_titre_et_espaces_existants():
    compact = "# Alpha\n\n## Blocages\nAucun\n## Journal\n- 2026-12-09 : note   \n"
    resultat = ajouter_blocage(compact, "Bug X")
    assert "- Bug X\n\n## Journal" in resultat
    assert "- Bug X## Journal" not in resultat

    resultat = noter(compact, "note 2", date(2026, 12, 10))
    assert "- 2026-12-09 : note   \n- 2026-12-10 : note 2" in resultat


def test_ecriture_refuse_une_section_cible_en_double():
    contenu = "# Alpha\n\n## Journal\n\n- ancien\n\n## Journal\n\n- doublon\n"
    with pytest.raises(ErreurHub, match="plusieurs sections"):
        noter(contenu, "nouveau", date(2026, 12, 10))


def test_note_facultative_faite_d_espaces_est_ignoree():
    resultat = lever_blocage(_contenu("alpha"), 1, date(2026, 12, 10), "   ")
    assert "— levé le 2026-12-10\n" in resultat
    assert "— levé le 2026-12-10 :" not in resultat


@pytest.mark.parametrize("aucun", ["Aucun", "aucun.", "AUCUN"])
def test_aucun_sans_point_et_sans_casse_n_est_pas_un_blocage(aucun, tmp_path):
    hub = tmp_path / "hub"
    (hub / "projets").mkdir(parents=True)
    contenu = f"# Alpha\n\n## Blocages\n\n{aucun}\n\n## Journal\n"
    (hub / "projets" / "alpha.md").write_text(contenu, encoding="utf-8")
    assert lire_fiche(hub, "alpha").blocages == []
    resultat = ajouter_blocage(contenu, "Bug")
    assert aucun not in resultat
    assert "- Bug\n\n## Journal" in resultat

