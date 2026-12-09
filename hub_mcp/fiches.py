"""Lecture tolérante et modifications chirurgicales des fichiers du hub."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .masquage import MASQUE, masquer


_NOM_PROJET = re.compile(r"^[a-z0-9-]+$")
_TITRE_1 = re.compile(r"(?m)^#[ \t]+(.+?)[ \t]*\r?$")
_TITRE_2_LIGNE = re.compile(r"^##[ \t]+(.+?)[ \t]*$")
_OUVERTURE_FENCE = re.compile(r"^[ ]{0,3}(?P<marque>`{3,}|~{3,}).*$")
_ETAPE = re.compile(r"(?m)^(?P<numero>[1-9][0-9]*)\.[ \t]+\[(?P<faite>[ xX])\][ \t]+(?P<texte>[^\r\n]+)")
_PUCE = re.compile(r"(?m)^-[ \t]+(?P<texte>[^\r\n]+)")
_JOURNAL = re.compile(r"(?m)^-[ \t]+(?P<texte>\d{4}-\d{2}-\d{2}[ \t]*:[^\r\n]*)")
_CASE = re.compile(r"(?m)^-[ \t]+\[(?P<faite>[ xX])\][ \t]+(?P<texte>[^\r\n]+)")


class ErreurHub(Exception):
    """Erreur métier présentable telle quelle à l'utilisateur du hub."""


@dataclass(frozen=True)
class Section:
    titre: str
    texte: str


@dataclass(frozen=True)
class Etape:
    numero: int
    texte: str
    faite: bool


@dataclass(frozen=True)
class Fiche:
    nom: str
    titre: str
    sections: list[Section]

    def section(self, titre: str) -> Section | None:
        cherche = titre.strip().casefold()
        return next((section for section in self.sections if section.titre.strip().casefold() == cherche), None)

    @property
    def statut(self) -> str | None:
        section = self.section("Statut") or self.section("Prochaine étape")
        if section is None:
            return None
        texte = _premier_paragraphe(section.texte)
        return _tronquer_sur_un_mot(texte, 160) if texte else None

    @property
    def etapes(self) -> list[Etape]:
        section = self.section("Étapes")
        if section is None:
            return []
        return [
            Etape(int(match.group("numero")), match.group("texte").strip(), match.group("faite").lower() == "x")
            for match in _ETAPE.finditer(section.texte)
        ]

    @property
    def prochaine_etape(self) -> str | None:
        section = self.section("Prochaine étape")
        if section is None:
            return None
        texte = _joindre_lignes(section.texte)
        return texte or None

    @property
    def blocages(self) -> list[str]:
        section = self.section("Blocages")
        if section is None:
            return []
        puces = _elements_multilignes(section.texte, _PUCE)
        if puces:
            return [texte for texte in puces if not _est_blocage_leve(texte)]
        paragraphes = [
            _joindre_lignes(paragraphe)
            for paragraphe in re.split(r"(?:\r?\n)[ \t]*(?:\r?\n)+", section.texte.strip())
        ]
        return [p for p in paragraphes if p and p.rstrip(".").casefold() != "aucun"]

    @property
    def journal(self) -> list[str]:
        section = self.section("Journal")
        return _elements_multilignes(section.texte, _JOURNAL) if section else []


@dataclass(frozen=True)
class _PlageSection:
    titre: str
    debut: int
    corps: int
    fin: int


@dataclass(frozen=True)
class _Element:
    debut: int
    fin: int
    texte: str


def _joindre_lignes(texte: str) -> str:
    return " ".join(ligne.strip() for ligne in texte.splitlines() if ligne.strip())


def _premier_paragraphe(texte: str) -> str:
    lignes: list[str] = []
    commence = False
    for ligne in texte.splitlines():
        if ligne.strip():
            commence = True
            lignes.append(ligne.strip())
        elif commence:
            break
    return " ".join(lignes)


def _tronquer_sur_un_mot(texte: str, limite: int) -> str:
    plat = " ".join(texte.split())
    if len(plat) <= limite:
        return plat
    prefixe = plat[: limite - 1].rstrip()
    if len(plat) > len(prefixe) and not plat[len(prefixe)].isspace():
        prefixe = prefixe.rsplit(" ", 1)[0]
    return prefixe.rstrip() + "…"


def _elements_multilignes(texte: str, motif: re.Pattern[str]) -> list[str]:
    """Extrait des éléments de premier niveau et rattache leurs lignes indentées."""
    return [element.texte for element in _elements_avec_plages(texte, motif)]


def _elements_avec_plages(texte: str, motif: re.Pattern[str]) -> list[_Element]:
    resultat: list[_Element] = []
    for match in motif.finditer(texte):
        morceaux = [match.group("texte").strip()]
        fin = match.end("texte")
        while True:
            suite = re.match(r"\r?\n[ \t]+(?P<texte>[^\r\n]+)", texte[fin:])
            if suite is None or not suite.group("texte").strip():
                break
            morceaux.append(suite.group("texte").strip())
            fin += suite.end("texte")
        resultat.append(_Element(match.start("texte"), fin, " ".join(morceaux)))
    return resultat


def _paragraphes_avec_plages(texte: str) -> list[_Element]:
    resultat: list[_Element] = []
    lignes = texte.splitlines(keepends=True)
    position = 0
    debut: int | None = None
    fin = 0
    morceaux: list[str] = []
    for ligne in [*lignes, ""]:
        contenu_ligne = ligne.rstrip("\r\n")
        if contenu_ligne.strip():
            if debut is None:
                debut = position + len(contenu_ligne) - len(contenu_ligne.lstrip(" \t"))
            morceaux.append(contenu_ligne.strip())
            fin = position + len(contenu_ligne.rstrip(" \t"))
        elif debut is not None:
            resultat.append(_Element(debut, fin, " ".join(morceaux)))
            debut = None
            morceaux = []
        position += len(ligne)
    return resultat


def _est_blocage_leve(texte: str) -> bool:
    return texte.lstrip().startswith("~~") and "~~" in texte.lstrip()[2:]


def _plages(contenu: str) -> list[_PlageSection]:
    titres: list[tuple[str, int, int]] = []
    fence: tuple[str, int] | None = None
    position = 0
    for ligne in contenu.splitlines(keepends=True):
        sans_fin = ligne.rstrip("\r\n")
        if fence is not None:
            caractere, longueur = fence
            if re.fullmatch(rf"[ ]{{0,3}}{re.escape(caractere)}{{{longueur},}}[ \t]*", sans_fin):
                fence = None
        else:
            ouverture = _OUVERTURE_FENCE.match(sans_fin)
            if ouverture:
                marque = ouverture.group("marque")
                fence = (marque[0], len(marque))
            else:
                titre = _TITRE_2_LIGNE.match(sans_fin)
                if titre:
                    titres.append((titre.group(1).strip(), position, position + len(ligne)))
        position += len(ligne)
    return [
        _PlageSection(
            titre=titre,
            debut=debut,
            corps=corps,
            fin=titres[index + 1][1] if index + 1 < len(titres) else len(contenu),
        )
        for index, (titre, debut, corps) in enumerate(titres)
    ]


def _plage(contenu: str, titre: str, *, ecriture: bool = False) -> _PlageSection | None:
    cherche = titre.casefold()
    trouvees = [p for p in _plages(contenu) if p.titre.casefold() == cherche]
    if ecriture and len(trouvees) > 1:
        raise ErreurHub(f"La fiche contient plusieurs sections « {titre} » ; écriture refusée.")
    return trouvees[0] if trouvees else None


def _nouvelle_ligne(contenu: str) -> str:
    return "\r\n" if "\r\n" in contenu else "\n"


def _corps_canonique(contenu: str, texte: str, *, fin_fichier: bool) -> str:
    nl = _nouvelle_ligne(contenu)
    texte = texte.strip(" \t\r\n")
    return nl + texte + nl if fin_fichier else nl + texte + nl + nl


def _remplacer_corps(contenu: str, plage: _PlageSection, texte: str) -> str:
    corps = _corps_canonique(contenu, texte, fin_fichier=plage.fin == len(contenu))
    return contenu[: plage.corps] + corps + contenu[plage.fin :]


def _ajouter_au_corps(contenu: str, plage: _PlageSection, ligne: str) -> str:
    corps = contenu[plage.corps : plage.fin]
    nl = _nouvelle_ligne(contenu)
    lignes = corps.splitlines(keepends=True)
    derniere_utile = next(
        (index for index in range(len(lignes) - 1, -1, -1) if lignes[index].strip(" \t\r\n")),
        None,
    )
    section_suivante = plage.fin < len(contenu)
    if derniere_utile is None:
        nouveau_corps = nl + ligne + nl + (nl if section_suivante else "")
    else:
        prefixe = "".join(lignes[: derniere_utile + 1])
        suffixe = "".join(lignes[derniere_utile + 1 :])
        separation = "" if prefixe.endswith(("\n", "\r")) else nl
        if section_suivante and not suffixe:
            suffixe = nl
        nouveau_corps = prefixe + separation + ligne + nl + suffixe
    return contenu[: plage.corps] + nouveau_corps + contenu[plage.fin :]


def _inserer_section(contenu: str, position: int, titre: str, texte: str) -> str:
    nl = _nouvelle_ligne(contenu)
    prefixe = contenu[:position]
    if prefixe.endswith(nl + nl):
        separation = ""
    elif prefixe.endswith(nl):
        separation = nl
    elif prefixe:
        separation = nl + nl
    else:
        separation = ""
    apres = contenu[position:]
    fin = nl + nl if apres else nl
    section = f"{separation}## {titre}{nl}{nl}{texte.strip()}{fin}"
    return prefixe + section + apres


def _position_avant(contenu: str, titres: tuple[str, ...]) -> int:
    plages = _plages(contenu)
    cibles = {titre.casefold() for titre in titres}
    return next((p.debut for p in plages if p.titre.casefold() in cibles), len(contenu))


def _texte_sur_une_ligne(texte: str) -> str:
    return " ".join(texte.split()).strip()


def verifier_texte(texte: str) -> None:
    if not isinstance(texte, str) or not texte.strip():
        raise ErreurHub("Le texte ne peut pas être vide.")
    if len(texte) > 2_000:
        raise ErreurHub("Le texte dépasse la limite de 2 000 caractères.")
    if MASQUE in texte or "‹masqué" in texte or masquer(texte) != texte:
        raise ErreurHub("Le texte contient un secret potentiel ; écriture refusée.")


def lister_projets(hub: Path) -> list[str]:
    dossier = Path(hub) / "projets"
    if not dossier.is_dir():
        raise ErreurHub(f"Dossier des projets introuvable : {dossier}")
    return sorted(
        fichier.stem
        for fichier in dossier.iterdir()
        if (
            not fichier.is_symlink()
            and fichier.is_file()
            and fichier.suffix == ".md"
            and _NOM_PROJET.fullmatch(fichier.stem)
        )
    )


def lire_fiche(hub: Path, nom: str) -> Fiche:
    if not isinstance(nom, str) or not _NOM_PROJET.fullmatch(nom):
        raise ErreurHub(f"Nom de projet invalide : {nom!r}.")
    dossier = (Path(hub) / "projets").resolve()
    fichier = dossier / f"{nom}.md"
    try:
        valide = not fichier.is_symlink() and fichier.is_file() and fichier.resolve().parent == dossier
    except OSError:
        valide = False
    if not valide:
        raise ErreurHub(f"Projet inconnu : {nom}.")
    try:
        with fichier.open("r", encoding="utf-8", newline="") as flux:
            contenu = flux.read()
    except (OSError, UnicodeError) as exc:
        raise ErreurHub(f"Impossible de lire la fiche {nom} : {exc}") from exc
    titre = _TITRE_1.search(contenu)
    if titre is None:
        raise ErreurHub(f"La fiche {nom} n'a pas de titre principal.")
    sections = [Section(p.titre, contenu[p.corps : p.fin]) for p in _plages(contenu)]
    return Fiche(nom=nom, titre=titre.group(1).strip(), sections=sections)


def _lire_fichier(hub: Path, relatif: str) -> str:
    fichier = Path(hub) / relatif
    try:
        with fichier.open("r", encoding="utf-8", newline="") as flux:
            return flux.read()
    except (OSError, UnicodeError) as exc:
        raise ErreurHub(f"Impossible de lire {relatif} : {exc}") from exc


def lire_roadmap(hub: Path) -> dict:
    contenu = _lire_fichier(hub, "ROADMAP.md")
    phases_section = _plage(contenu, "Phases")
    phases: list[dict] = []
    if phases_section:
        corps = contenu[phases_section.corps : phases_section.fin]
        titres = list(re.finditer(r"(?m)^###[ \t]+(.+?)[ \t]*(?:\r?\n|$)", corps))
        for index, titre in enumerate(titres):
            fin = titres[index + 1].start() if index + 1 < len(titres) else len(corps)
            texte_phase = corps[titre.end() : fin]
            cases = [
                {"texte": texte, "faite": match.group("faite").lower() == "x"}
                for match, texte in _matches_avec_suite(texte_phase, _CASE)
            ]
            lignes_texte = []
            dans_case = False
            for ligne in texte_phase.splitlines():
                if _CASE.match(ligne):
                    dans_case = True
                    continue
                if dans_case and ligne.startswith((" ", "\t")):
                    continue
                dans_case = False
                if ligne.strip():
                    lignes_texte.append(ligne.strip())
            phases.append({
                "titre": titre.group(1).strip(),
                "cases": cases,
                "texte": " ".join(lignes_texte),
            })

    questions_section = _plage(contenu, "Questions ouvertes")
    questions = []
    if questions_section:
        corps = contenu[questions_section.corps : questions_section.fin]
        questions = [
            {"texte": texte, "faite": match.group("faite").lower() == "x"}
            for match, texte in _matches_avec_suite(corps, _CASE)
        ]
    return {"phases": phases, "questions": questions}


def _matches_avec_suite(texte: str, motif: re.Pattern[str]) -> list[tuple[re.Match[str], str]]:
    matches = list(motif.finditer(texte))
    resultat = []
    for index, match in enumerate(matches):
        fin = matches[index + 1].start() if index + 1 < len(matches) else len(texte)
        suite = []
        for ligne in texte[match.end() : fin].splitlines():
            if ligne.startswith((" ", "\t")) and ligne.strip():
                suite.append(ligne.strip())
            elif ligne.strip():
                break
        resultat.append((match, " ".join([match.group("texte").strip(), *suite])))
    return resultat


def _cellules_tableau(ligne: str) -> list[str]:
    texte = ligne.strip()
    if not (texte.startswith("|") and texte.endswith("|")):
        return []
    cellules = re.split(r"(?<!\\)\|", texte[1:-1])
    return [cellule.strip().replace(r"\|", "|") for cellule in cellules]


def lire_decisions(hub: Path, recherche: str = "") -> list[dict]:
    contenu = _lire_fichier(hub, "decisions.md")
    decisions = []
    for ligne in contenu.splitlines():
        cellules = _cellules_tableau(ligne)
        if len(cellules) < 3 or cellules[0].casefold() == "date" or re.fullmatch(r":?-+:?", cellules[0]):
            continue
        decisions.append({"date": cellules[0], "decision": cellules[1], "pourquoi": cellules[2]})
    terme = recherche.strip().casefold()
    if terme:
        decisions = [d for d in decisions if terme in " ".join(d.values()).casefold()]
    return decisions


def noter(contenu: str, texte: str, jour: date) -> str:
    verifier_texte(texte)
    entree = f"- {jour.isoformat()} : {_texte_sur_une_ligne(texte)}"
    journal = _plage(contenu, "Journal", ecriture=True)
    if journal:
        return _ajouter_au_corps(contenu, journal, entree)
    return _inserer_section(contenu, len(contenu), "Journal", entree)


def remplacer_prochaine_etape(contenu: str, texte: str) -> str:
    verifier_texte(texte)
    texte = _texte_sur_une_ligne(texte)
    section = _plage(contenu, "Prochaine étape", ecriture=True)
    if section:
        return _remplacer_corps(contenu, section, texte)
    position = _position_avant(contenu, ("Blocages", "Journal"))
    return _inserer_section(contenu, position, "Prochaine étape", texte)


def ajouter_blocage(contenu: str, texte: str) -> str:
    verifier_texte(texte)
    ligne = f"- {_texte_sur_une_ligne(texte)}"
    section = _plage(contenu, "Blocages", ecriture=True)
    if section:
        corps = contenu[section.corps : section.fin]
        corps = re.sub(r"(?im)^[ \t]*Aucun\.?[ \t]*(?:\r?\n|$)", "", corps)
        provisoire = contenu[: section.corps] + corps + contenu[section.fin :]
        section = _plage(provisoire, "Blocages", ecriture=True)
        assert section is not None
        return _ajouter_au_corps(provisoire, section, ligne)
    prochaine = _plage(contenu, "Prochaine étape")
    position = prochaine.fin if prochaine else _position_avant(contenu, ("Journal",))
    return _inserer_section(contenu, position, "Blocages", ligne)


def lever_blocage(contenu: str, numero: int, jour: date, note: str = "") -> str:
    note = note.strip()
    if note:
        verifier_texte(note)
    section = _plage(contenu, "Blocages", ecriture=True)
    if section is None:
        raise ErreurHub("La fiche ne contient aucun blocage actif.")
    corps = contenu[section.corps : section.fin]
    elements = _elements_avec_plages(corps, _PUCE)
    if not elements:
        elements = _paragraphes_avec_plages(corps)
    actifs = [
        element
        for element in elements
        if element.texte.rstrip(".").casefold() != "aucun" and not _est_blocage_leve(element.texte)
    ]
    if numero < 1 or numero > len(actifs):
        raise ErreurHub(f"Blocage actif n° {numero} introuvable.")
    element = actifs[numero - 1]
    texte = element.texte
    suffixe = f" — levé le {jour.isoformat()}"
    if note:
        suffixe += f" : {_texte_sur_une_ligne(note)}"
    remplace = f"~~{texte}~~{suffixe}"
    debut = section.corps + element.debut
    fin = section.corps + element.fin
    return contenu[:debut] + remplace + contenu[fin:]


def cocher_etape(contenu: str, numero: int, fait: bool) -> str:
    section = _plage(contenu, "Étapes", ecriture=True)
    if section is None:
        raise ErreurHub("La fiche ne contient pas de section Étapes.")
    corps = contenu[section.corps : section.fin]
    match = next((m for m in _ETAPE.finditer(corps) if int(m.group("numero")) == numero), None)
    if match is None:
        raise ErreurHub(f"Étape n° {numero} introuvable.")
    position = section.corps + match.start("faite")
    return contenu[:position] + ("x" if fait else " ") + contenu[position + 1 :]


def ajouter_decision(contenu: str, decision: str, pourquoi: str, jour: date) -> str:
    verifier_texte(decision)
    verifier_texte(pourquoi)
    def cellule(texte: str) -> str:
        return _texte_sur_une_ligne(texte).replace("|", r"\|")
    ligne = f"| {jour.isoformat()} | {cellule(decision)} | {cellule(pourquoi)} |"
    fin_utile = len(contenu.rstrip(" \t\r\n"))
    suffixe = contenu[fin_utile:]
    nl = _nouvelle_ligne(contenu)
    return contenu[:fin_utile] + nl + ligne + suffixe
