"""Tableau de bord autonome du labo : agrégation, HTML et export PDF."""

from __future__ import annotations

import argparse
import html as html_lib
import json
import math
import re
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from .config import Config, charger_config
from .fiches import ErreurHub, lire_fiche, lire_roadmap, lister_projets


CHROME_DEFAUT = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
_DATE_DOSSIER = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_DELEGATION = re.compile(r"^(\d{4}-\d{2}-\d{2}-\d{4})(?:-|$)")
_ATTENTE = re.compile(r"^[ \t]*-[ \t]+\[[ \t]\][ \t]+(.+?)[ \t]+—[ \t]+(.+?)[ \t]+—[ \t]+(.+?)[ \t]*$")
_RAPPORT_OK = re.compile(r"\*\*[ \t]*(\d+)[ \t]*/[ \t]*(\d+)[ \t]+OK[ \t]*\*\*", re.IGNORECASE)
_PHASE = re.compile(r"\(phase[ \t]+(\d+)\)", re.IGNORECASE)
_PROJET_ROADMAP = re.compile(r"projets/([a-z0-9-]+)\.md")
_CODE_INLINE = re.compile(r"`([^`\r\n]+)`")
_VERSION_CLAUDE_CODE = re.compile(r"^v\d+(?:\.\d+)+$", re.IGNORECASE)

_MOIS_COURTS = (
    "janv.", "févr.", "mars", "avr.", "mai", "juin",
    "juil.", "août", "sept.", "oct.", "nov.", "déc.",
)
_MOIS_LONGS = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)
_CLASSEMENTS = {"skills-sh", "claude-code-marketplaces", "mcp-registry", "github-trending"}
_SOURCES_PRIORITAIRES = {
    "claude-code-changelog", "anthropic-news", "anthropic-engineering", "claude-blog"
}
_NOMS_SOURCES = {
    "claude-code-changelog": "Changelog Claude Code",
    "anthropic-news": "Anthropic News",
    "anthropic-engineering": "Anthropic Engineering",
    "claude-blog": "Blog Claude",
    "openai-news": "OpenAI News",
    "servicenow-docs": "Documentation ServiceNow",
    "servicenow-news": "Actualité IA de ServiceNow",
    "mcp-registry": "Registre MCP officiel",
    "skills-sh": "skills.sh",
    "claude-code-marketplaces": "Claude Code Marketplaces",
    "github-trending": "GitHub Trending",
    "hacker-news": "Hacker News",
    "ainews": "AINews",
    "latent-space": "Latent Space",
    "simon-willison": "Simon Willison",
}


def _lire_texte(chemin: Path) -> str | None:
    try:
        return chemin.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _date_courte(jour: date) -> str:
    return f"{jour.day} {_MOIS_COURTS[jour.month - 1]}"


def _date_longue(jour: date) -> str:
    return f"{jour.day} {_MOIS_LONGS[jour.month - 1]}"


def _instant_local(maintenant: datetime | None) -> datetime:
    instant = maintenant if maintenant is not None else datetime.now().astimezone()
    if instant.tzinfo is not None:
        try:
            instant = instant.astimezone()
        except (OSError, ValueError):
            pass
    return instant


def _mis_a_jour(maintenant: datetime | None) -> str:
    instant = _instant_local(maintenant)
    return f"{_date_courte(instant.date())} à {instant.hour} h {instant.minute:02d}"


def _attentes(hub: Path) -> list[dict]:
    contenu = _lire_texte(hub / "attentes.md")
    if contenu is None:
        return []
    resultat = []
    for ligne in contenu.splitlines():
        match = _ATTENTE.match(ligne)
        if match is None:
            continue
        resultat.append({
            "quoi": match.group(1).strip(),
            "pourquoi": match.group(2).strip(),
            "quand": match.group(3).strip(),
        })
        if len(resultat) == 4:
            break
    return resultat


def _phases_roadmap(hub: Path) -> dict[str, str]:
    try:
        roadmap = lire_roadmap(hub)
    except Exception:
        return {}
    resultat: dict[str, str] = {}
    for phase in roadmap.get("phases", []):
        if not isinstance(phase, dict) or not isinstance(phase.get("titre"), str):
            continue
        titre = phase["titre"]
        numero = re.search(r"\bPhase[ \t]+(\d+)\b", titre, re.IGNORECASE)
        libelle = f"Phase {numero.group(1)}" if numero else None
        if libelle is None and "en parallèle" in titre.casefold():
            libelle = "En parallèle"
        if libelle is None:
            continue
        for nom in _PROJET_ROADMAP.findall(titre):
            resultat[nom] = libelle
    return resultat


def _numero_phase(phase: str | None) -> int:
    if phase:
        match = re.fullmatch(r"Phase[ \t]+(\d+)", phase, re.IGNORECASE)
        if match:
            return int(match.group(1))
        if phase.casefold() == "en parallèle":
            return 10_000
    return 10_001


def _projets(hub: Path) -> list[dict]:
    phases = _phases_roadmap(hub)
    try:
        noms = lister_projets(hub)
    except Exception:
        return []
    resultat = []
    for nom in noms:
        try:
            fiche = lire_fiche(hub, nom)
        except Exception:
            continue
        phase_titre = _PHASE.search(fiche.titre)
        phase = f"Phase {phase_titre.group(1)}" if phase_titre else phases.get(nom)
        etapes = fiche.etapes
        faites = sum(etape.faite for etape in etapes)
        en_cours = bool(etapes) and any(not etape.faite for etape in etapes)
        resultat.append({
            "nom": fiche.nom,
            "phase": phase,
            "etapes_faites": faites,
            "etapes_total": len(etapes),
            "statut": fiche.statut,
            "prochaine_etape": fiche.prochaine_etape,
            "blocages": len(fiche.blocages),
            "_en_cours": en_cours,
        })
    resultat.sort(key=lambda projet: (
        not projet["_en_cours"],
        _numero_phase(projet["phase"]),
        projet["nom"],
    ))
    for projet in resultat:
        projet.pop("_en_cours", None)
    return resultat


def _dernier_dossier_veille(veille: Path) -> tuple[Path, date] | None:
    dossier = veille / "data"
    try:
        candidats = []
        for chemin in dossier.iterdir():
            if not chemin.is_dir() or not _DATE_DOSSIER.fullmatch(chemin.name):
                continue
            try:
                jour = date.fromisoformat(chemin.name)
            except ValueError:
                continue
            candidats.append((chemin, jour))
    except OSError:
        return None
    return max(candidats, key=lambda item: item[1]) if candidats else None


def _date_article(valeur: object) -> datetime | None:
    if not isinstance(valeur, str) or not valeur.strip():
        return None
    texte = valeur.strip()
    if texte.endswith("Z"):
        texte = texte[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(texte)
    except ValueError:
        return None


def _cle_date_article(article: dict) -> float:
    instant = _date_article(article.get("date"))
    if instant is None:
        return float("-inf")
    try:
        return instant.timestamp()
    except (OSError, OverflowError, ValueError):
        return float("-inf")


def _points_hn(article: dict) -> float:
    extra = article.get("extra")
    valeur = extra.get("points", 0) if isinstance(extra, dict) else 0
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return 0


def _nom_source(source_id: str) -> str:
    if source_id in _NOMS_SOURCES:
        return _NOMS_SOURCES[source_id]
    return " ".join(mot.upper() if len(mot) <= 3 else mot.capitalize() for mot in source_id.split("-"))


def _titre_veille(titre: object, source_id: object) -> str:
    texte = str(titre or "Sans titre")
    if source_id == "claude-code-changelog" and _VERSION_CLAUDE_CODE.fullmatch(texte.strip()):
        return f"Claude Code {texte.strip()}"
    return texte


def _trouvailles(articles: list[object], jour_collecte: date) -> list[dict]:
    eligibles = [
        article for article in articles
        if isinstance(article, dict)
        and isinstance(article.get("source_id"), str)
        and article["source_id"] not in _CLASSEMENTS
    ]
    prioritaires = sorted(
        (a for a in eligibles if a["source_id"] in _SOURCES_PRIORITAIRES),
        key=_cle_date_article,
        reverse=True,
    )
    hacker_news = sorted(
        (a for a in eligibles if a["source_id"] == "hacker-news"),
        key=lambda a: (_points_hn(a), _cle_date_article(a)),
        reverse=True,
    )
    autres = sorted(
        (
            a for a in eligibles
            if a["source_id"] not in _SOURCES_PRIORITAIRES and a["source_id"] != "hacker-news"
        ),
        key=_cle_date_article,
        reverse=True,
    )
    resultat = []
    for article in [*prioritaires, *hacker_news, *autres][:3]:
        source_id = article["source_id"]
        instant = _date_article(article.get("date"))
        resultat.append({
            "titre": _titre_veille(article.get("titre"), source_id),
            "lien": str(article.get("url") or ""),
            "source_id": source_id,
            "source": _nom_source(source_id),
            "date": _date_courte(instant.date() if instant is not None else jour_collecte),
        })
    return resultat


def _nombre_articles(veille: Path) -> int | None:
    chemin = veille / "data" / "veille.sqlite3"
    if not chemin.is_file():
        return None
    connexion: sqlite3.Connection | None = None
    try:
        uri = chemin.resolve().as_uri() + "?mode=ro"
        connexion = sqlite3.connect(uri, uri=True)
        ligne = connexion.execute("select count(*) from articles").fetchone()
        return int(ligne[0]) if ligne is not None else None
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return None
    finally:
        if connexion is not None:
            connexion.close()


def _veille(cfg: Config) -> dict | None:
    chemin_veille = Path(cfg.veille) if cfg.veille is not None else Path.home() / "Desktop" / "veille-ia"
    dernier = _dernier_dossier_veille(chemin_veille)
    if dernier is None:
        return None
    dossier, jour = dernier

    sources_ok = sources_total = None
    rapport = _lire_texte(dossier / "rapport.md")
    if rapport is not None:
        match = _RAPPORT_OK.search(rapport)
        if match:
            sources_ok, sources_total = int(match.group(1)), int(match.group(2))

    nouveautes: int | None = None
    trouvailles: list[dict] = []
    contenu_json = _lire_texte(dossier / "nouveautes.json")
    if contenu_json is not None:
        try:
            articles = json.loads(contenu_json)
        except (json.JSONDecodeError, TypeError, ValueError):
            articles = None
        if isinstance(articles, list):
            nouveautes = len(articles)
            trouvailles = _trouvailles(articles, jour)

    return {
        "date": jour.isoformat(),
        "date_longue": _date_longue(jour),
        "sources_ok": sources_ok,
        "sources_total": sources_total,
        "articles": _nombre_articles(chemin_veille),
        "nouveautes": nouveautes,
        "trouvailles": trouvailles,
    }


def _cellules_tableau(ligne: str) -> list[str]:
    texte = ligne.strip()
    if not (texte.startswith("|") and texte.endswith("|")):
        return []
    return [cellule.strip().replace(r"\|", "|") for cellule in re.split(r"(?<!\\)\|", texte[1:-1])]


def _champs_rapport(contenu: str) -> dict[str, str]:
    resultat = {}
    for ligne in contenu.splitlines():
        cellules = _cellules_tableau(ligne)
        if len(cellules) != 2 or not cellules[0] or re.fullmatch(r"-+", cellules[0]):
            continue
        resultat[cellules[0].casefold()] = cellules[1]
    return resultat


def _minutes(valeur: str) -> int | None:
    secondes = re.search(r"(\d+(?:[.,]\d+)?)[ \t]*s(?:ec(?:onde)?s?)?\b", valeur, re.IGNORECASE)
    if secondes:
        nombre = float(secondes.group(1).replace(",", ".")) / 60
        return int(math.floor(nombre + 0.5))
    minutes = re.search(r"(\d+(?:[.,]\d+)?)[ \t]*min(?:ute)?s?\b", valeur, re.IGNORECASE)
    if minutes:
        return int(math.floor(float(minutes.group(1).replace(",", ".")) + 0.5))
    return None


def _delegations(hub: Path) -> list[dict]:
    racine = hub / "delegations"
    try:
        chemins = list(racine.glob("*/*/rapport.md"))
    except OSError:
        return []
    dates = []
    for chemin in chemins:
        match = _DATE_DELEGATION.match(chemin.parent.name)
        if match:
            dates.append((match.group(1), chemin.parent.name, chemin))
    resultat = []
    for _, _, chemin in sorted(dates, reverse=True):
        contenu = _lire_texte(chemin)
        if contenu is None:
            continue
        champs = _champs_rapport(contenu)
        agent = champs.get("agent")
        titre = champs.get("titre")
        mode = champs.get("mode")
        brut_resultat = champs.get("résultat") or champs.get("resultat")
        duree = _minutes(champs.get("durée") or champs.get("duree") or "")
        if not all((agent, titre, mode, brut_resultat)) or duree is None:
            continue
        normalise = brut_resultat.casefold()
        if "succès" in normalise or "succes" in normalise:
            resultat_delegation = "succès"
        elif "échec" in normalise or "echec" in normalise:
            resultat_delegation = "échec"
        else:
            resultat_delegation = brut_resultat
        resultat.append({
            "agent": agent,
            "chantier": chemin.parent.parent.name,
            "titre": titre,
            "mode": mode,
            "resultat": resultat_delegation,
            "duree_minutes": duree,
        })
        if len(resultat) == 6:
            break
    return resultat


def donnees_tableau(cfg: Config, maintenant: datetime | None = None) -> dict:
    """Agrège les sources du tableau sans propager leurs erreurs de lecture."""
    try:
        hub = Path(cfg.hub)
    except (TypeError, ValueError):
        hub = Path()
    try:
        attentes = _attentes(hub)
    except Exception:
        attentes = []
    try:
        projets = _projets(hub)
    except Exception:
        projets = []
    try:
        veille = _veille(cfg)
    except Exception:
        veille = None
    try:
        delegations = _delegations(hub)
    except Exception:
        delegations = []
    return {
        "mis_a_jour": _mis_a_jour(maintenant),
        "attentes": attentes,
        "projets": projets,
        "veille": veille,
        "delegations": delegations,
    }


_CSS = """
  :root {
    --fond: #f6f5f2; --surface: #ffffff; --trait: #e3e1db; --trait-fort: #cfccc4;
    --texte: #1e1d1a; --texte-2: #5f5c55; --texte-3: #8a867d;
    --accent: #2c5a85; --accent-pale: #e8eef4; --alerte: #8f2d2d;
    --r: 8px; --r-in: 4px;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--fond); color: var(--texte);
         font: 14px/20px -apple-system, "SF Pro Text", "Segoe UI", system-ui, sans-serif;
         font-variant-numeric: tabular-nums; }
  .note { max-width: 1120px; margin: 24px auto 0; padding: 16px 20px; background: #fffdf6;
          border: 1px dashed var(--trait-fort); border-radius: var(--r); color: var(--texte-2); font-size: 13px; }
  .note b { color: var(--texte); font-weight: 600; }
  .note ul { margin: 8px 0 0; padding-left: 18px; }
  .page { max-width: 1120px; margin: 0 auto; padding: 32px 0 48px; }
  header { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 24px; }
  h1 { font-size: 20px; line-height: 28px; font-weight: 600; margin: 0; }
  .meta { color: var(--texte-3); font-size: 13px; }
  .bouton { font: inherit; font-size: 13px; padding: 6px 12px; border: 1px solid var(--trait-fort);
            background: var(--surface); border-radius: var(--r-in); color: var(--texte); margin-left: 12px; }
  h2 { font-size: 15px; line-height: 20px; font-weight: 600; margin: 0 0 12px; }
  .bloc { background: var(--surface); border: 1px solid var(--trait); border-radius: var(--r); padding: 20px; }
  .grille { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 16px; }

  /* Moment : ce qui t'attend */
  .attend { border-color: var(--accent); }
  .attend ol { margin: 0; padding: 0; list-style: none; display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
  .attend li { padding: 12px; background: var(--accent-pale); border-radius: var(--r-in); }
  .attend .quoi { font-weight: 600; }
  .attend .pourquoi { color: var(--texte-2); font-size: 13px; margin-top: 4px; }
  .attend .quand { color: var(--accent); font-size: 12px; margin-top: 8px; }

  /* Projets */
  table { width: 100%; border-collapse: collapse; }
  th { text-align: left; font-weight: 500; color: var(--texte-3); font-size: 12px; padding: 0 12px 8px 0; border-bottom: 1px solid var(--trait); }
  td { padding: 12px 12px 12px 0; border-bottom: 1px solid var(--trait); vertical-align: top; }
  tr:last-child td { border-bottom: 0; }
  .nom { font-weight: 600; white-space: nowrap; }
  .sous { color: var(--texte-3); font-size: 12px; }
  .prochaine { color: var(--texte-2); max-width: 460px; }
  .non-renseignee { color: var(--texte-3); }
  .bloque { color: var(--alerte); font-size: 13px; white-space: nowrap; }
  .zero { color: var(--texte-3); font-size: 13px; }

  /* Signature : barre d'étapes segmentée */
  .etapes { display: flex; gap: 2px; width: 120px; margin-top: 4px; }
  .etapes i { flex: 1; height: 6px; border-radius: 1px; background: var(--trait); }
  .etapes i.faite { background: var(--accent); }
  .etapes-txt { font-size: 12px; color: var(--texte-2); margin-top: 4px; }

  /* Veille */
  .chiffres { display: flex; gap: 24px; margin-bottom: 16px; }
  .chiffre b { display: block; font-size: 20px; line-height: 28px; font-weight: 600; }
  .chiffre span { color: var(--texte-3); font-size: 12px; }
  .liste { margin: 0; padding: 0; list-style: none; }
  .liste li { padding: 8px 0; border-top: 1px solid var(--trait); }
  .liste li:first-child { border-top: 0; }
  .liste a { color: var(--texte); text-decoration: none; }
  .liste .src { color: var(--texte-3); font-size: 12px; }

  /* Délégations */
  .deleg { display: grid; grid-template-columns: 88px 1fr auto; gap: 4px 12px; align-items: baseline; padding: 8px 0; border-top: 1px solid var(--trait); }
  .deleg:first-of-type { border-top: 0; }
  .agent { font-size: 12px; color: var(--texte-2); }
  .titre { }
  .titre .sous { display: block; }
  .duree { color: var(--texte-3); font-size: 12px; text-align: right; }
  code { font-family: ui-monospace, "SFMono-Regular", Consolas, monospace; font-size: .92em;
         background: var(--accent-pale); border-radius: var(--r-in); padding: 1px 4px; }
  footer { margin-top: 24px; color: var(--texte-3); font-size: 12px; }
  footer a { color: var(--texte-3); }
  @page { margin: 16mm; }
  @media print {
    .bouton { display: none; }
    body { background: #fff; }
    .page { max-width: none; width: 100%; margin: 0; padding: 0; }
    .bloc, tbody tr, .deleg { break-inside: avoid; }
  }
""".strip("\n")


def _echapper(valeur: object) -> str:
    return html_lib.escape(str(valeur), quote=True)


def _rendre_texte(valeur: object) -> str:
    """Échappe un texte puis rend uniquement ses passages Markdown en code inline."""
    texte = str(valeur)
    morceaux = []
    position = 0
    for passage in _CODE_INLINE.finditer(texte):
        morceaux.append(html_lib.escape(texte[position:passage.start()], quote=True))
        morceaux.append(f"<code>{html_lib.escape(passage.group(1), quote=True)}</code>")
        position = passage.end()
    morceaux.append(html_lib.escape(texte[position:], quote=True))
    return "".join(morceaux)


def _tronquer_sur_un_mot(texte: str, limite: int = 160) -> str:
    if len(texte) <= limite:
        return texte
    debut = texte[: limite - 1].rstrip()
    if len(texte) > len(debut) and not texte[len(debut)].isspace():
        mot_coupe = re.search(r"\s+\S*$", debut)
        if mot_coupe is not None:
            debut = debut[:mot_coupe.start()].rstrip()
    return debut + "…"


def _nombre(valeur: int) -> str:
    return f"{valeur:,}".replace(",", " ")


def _lien_http(valeur: object) -> str | None:
    if not isinstance(valeur, str):
        return None
    try:
        analyse = urlsplit(valeur)
    except ValueError:
        return None
    return valeur if analyse.scheme in {"http", "https"} and bool(analyse.netloc) else None


def _rendre_attentes(attentes: list[dict]) -> str:
    items = []
    for attente in attentes:
        if not isinstance(attente, dict):
            continue
        items.append(
            "      <li><div class=\"quoi\">{}</div>\n"
            "          <div class=\"pourquoi\">{}</div>\n"
            "          <div class=\"quand\">{}</div></li>".format(
                _rendre_texte(attente.get("quoi", "")),
                _rendre_texte(attente.get("pourquoi", "")),
                _rendre_texte(attente.get("quand", "")),
            )
        )
    if not items:
        return ""
    return (
        "  <section class=\"bloc attend\">\n"
        "    <h2>Ce qui t'attend</h2>\n"
        "    <ol>\n" + "\n".join(items) + "\n    </ol>\n"
        "  </section>\n"
    )


def _rendre_projets(projets: list[dict]) -> str:
    lignes = []
    for projet in projets:
        if not isinstance(projet, dict):
            continue
        phase = projet.get("phase")
        sous = f'<div class="sous">{_rendre_texte(phase)}</div>' if phase else ""
        total = projet.get("etapes_total")
        faites = projet.get("etapes_faites")
        if isinstance(total, int) and total > 0 and isinstance(faites, int):
            segments = "".join(
                '<i class="faite"></i>' if index < faites else "<i></i>"
                for index in range(total)
            )
            avancement = (
                f'<div class="etapes">{segments}</div>'
                f'<div class="etapes-txt">{faites} sur {total}</div>'
            )
        else:
            avancement = f'<div class="etapes-txt">{_rendre_texte(projet.get("statut") or "Indisponible")}</div>'
        blocages = projet.get("blocages") if isinstance(projet.get("blocages"), int) else 0
        if blocages:
            libelle = "1 actif" if blocages == 1 else f"{blocages} actifs"
            blocage = f'<span class="bloque">{libelle}</span>'
        else:
            blocage = '<span class="zero">Aucun</span>'
        prochaine = projet.get("prochaine_etape")
        if isinstance(prochaine, str) and prochaine.strip():
            prochaine_courte = _tronquer_sur_un_mot(prochaine)
            attribut_title = (
                f' title="{_echapper(prochaine)}"' if prochaine_courte != prochaine else ""
            )
            classe_prochaine = "prochaine"
            prochaine_html = _rendre_texte(prochaine_courte)
        else:
            attribut_title = ""
            classe_prochaine = "prochaine non-renseignee"
            prochaine_html = "Non renseignée"
        lignes.append(
            "        <tr><td><div class=\"nom\">{}</div>{}</td>\n"
            "            <td>{}</td>\n"
            "            <td class=\"{}\"{}>{}</td>\n"
            "            <td>{}</td></tr>".format(
                _rendre_texte(projet.get("nom", "")),
                sous,
                avancement,
                classe_prochaine,
                attribut_title,
                prochaine_html,
                blocage,
            )
        )
    if not lignes:
        return ""
    return (
        "  <section class=\"bloc\" style=\"margin-top:16px\">\n"
        "    <h2>Projets</h2>\n"
        "    <table>\n"
        "      <thead><tr><th>Projet</th><th>Avancement</th><th>Prochaine étape</th><th>Blocages</th></tr></thead>\n"
        "      <tbody>\n" + "\n".join(lignes) + "\n      </tbody>\n"
        "    </table>\n"
        "  </section>\n"
    )


def _rendre_veille(veille: dict | None) -> str:
    if not isinstance(veille, dict):
        return ""
    chiffres = []
    ok, total = veille.get("sources_ok"), veille.get("sources_total")
    if isinstance(ok, int) and isinstance(total, int):
        chiffres.append(f'<div class="chiffre"><b>{ok} / {total}</b><span>sources OK</span></div>')
    if isinstance(veille.get("articles"), int):
        chiffres.append(
            f'<div class="chiffre"><b>{_nombre(veille["articles"])}</b><span>articles en base</span></div>'
        )
    if isinstance(veille.get("nouveautes"), int):
        chiffres.append(
            f'<div class="chiffre"><b>{_nombre(veille["nouveautes"])}</b><span>nouveautés</span></div>'
        )
    bloc_chiffres = f'      <div class="chiffres">{"".join(chiffres)}</div>\n' if chiffres else ""
    lignes = []
    trouvailles = veille.get("trouvailles")
    if isinstance(trouvailles, list):
        for trouvaille in trouvailles:
            if not isinstance(trouvaille, dict):
                continue
            titre = _rendre_texte(_titre_veille(
                trouvaille.get("titre", "Sans titre"), trouvaille.get("source_id")
            ))
            lien = _lien_http(trouvaille.get("lien"))
            titre_html = f'<a href="{_echapper(lien)}">{titre}</a>' if lien else f"<span>{titre}</span>"
            lignes.append(
                "        <li>{}\n"
                "            <div class=\"src\">{} · {}</div></li>".format(
                    titre_html,
                    _rendre_texte(trouvaille.get("source", "Source inconnue")),
                    _rendre_texte(trouvaille.get("date", "")),
                )
            )
    bloc_liste = "      <ul class=\"liste\">\n" + "\n".join(lignes) + "\n      </ul>\n" if lignes else ""
    return (
        "    <section class=\"bloc\">\n"
        f"      <h2>Dernière veille — {_echapper(veille.get('date_longue', 'Indisponible'))}</h2>\n"
        + bloc_chiffres + bloc_liste +
        "    </section>\n"
    )


def _rendre_delegations(delegations: list[dict]) -> str:
    lignes = []
    for delegation in delegations:
        if not isinstance(delegation, dict):
            continue
        duree = delegation.get("duree_minutes")
        duree_texte = f"{duree} min" if isinstance(duree, int) else "Indisponible"
        chantier = delegation.get("chantier")
        titre = _rendre_texte(delegation.get("titre", ""))
        if chantier:
            titre = f"{_rendre_texte(chantier)} · {titre}"
        lignes.append(
            "      <div class=\"deleg\"><span class=\"agent\">{}</span>"
            "<span class=\"titre\">{}<span class=\"sous\">{} · {}</span></span>"
            "<span class=\"duree\">{}</span></div>".format(
                _rendre_texte(delegation.get("agent", "")),
                titre,
                _rendre_texte(delegation.get("mode", "")),
                _rendre_texte(delegation.get("resultat", "")),
                _echapper(duree_texte),
            )
        )
    if not lignes:
        return ""
    return (
        "    <section class=\"bloc\">\n"
        "      <h2>Délégations récentes</h2>\n"
        + "\n".join(lignes) + "\n"
        "    </section>\n"
    )


def rendre_html(donnees: dict) -> str:
    """Produit le document HTML complet, sans ressource externe."""
    attentes = donnees.get("attentes") if isinstance(donnees.get("attentes"), list) else []
    projets = donnees.get("projets") if isinstance(donnees.get("projets"), list) else []
    delegations = donnees.get("delegations") if isinstance(donnees.get("delegations"), list) else []
    veille_html = _rendre_veille(donnees.get("veille"))
    delegations_html = _rendre_delegations(delegations)
    grille = ""
    if veille_html or delegations_html:
        grille = "  <div class=\"grille\">\n" + veille_html + delegations_html + "  </div>\n"
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"fr\">\n"
        "<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<title>Tableau de bord — Labo IA</title>\n"
        "<style>\n" + _CSS + "\n</style>\n"
        "</head>\n"
        "<body>\n\n"
        "<div class=\"page\">\n"
        "  <header>\n"
        "    <h1>Labo IA</h1>\n"
        f"    <div><span class=\"meta\">Mis à jour le {_echapper(donnees.get('mis_a_jour', 'Indisponible'))}</span>"
        '<a class="bouton" style="text-decoration:none" href="/tableau.pdf">Exporter en PDF</a></div>\n'
        "  </header>\n\n"
        + _rendre_attentes(attentes) + "\n"
        + _rendre_projets(projets) + "\n"
        + grille + "\n"
        '  <footer>Principes de design : <a href="https://github.com/heydamir/unslop">unslop</a> par Damir Sokolovsky (@heydamir), CC BY 4.0.</footer>\n'
        "</div>\n"
        "</body>\n"
        "</html>\n"
    )


def exporter_pdf(html: str, sortie: Path, chrome: Path | None = None) -> Path:
    """Écrit un HTML temporaire et demande à Chrome de l'imprimer en PDF."""
    executable = Path(chrome) if chrome is not None else CHROME_DEFAUT
    if not executable.is_file():
        raise ErreurHub(f"Chrome est introuvable : {executable}")
    destination = Path(sortie)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ErreurHub(f"Impossible de préparer le dossier du PDF : {exc}") from exc
    with tempfile.TemporaryDirectory(prefix="hub-mcp-tableau-") as dossier:
        fichier = Path(dossier) / "tableau.html"
        try:
            fichier.write_text(html, encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ErreurHub(f"Impossible d'écrire le HTML temporaire : {exc}") from exc
        commande = [
            str(executable),
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--print-to-pdf={destination}",
            str(fichier),
        ]
        try:
            resultat = subprocess.run(commande, capture_output=True, text=True, check=False)
        except OSError as exc:
            raise ErreurHub(f"Impossible de lancer Chrome : {exc}") from exc
        if resultat.returncode != 0:
            detail = (resultat.stderr or resultat.stdout or "erreur inconnue").strip()
            raise ErreurHub(f"Chrome n'a pas pu exporter le PDF : {detail}")
    if not destination.is_file():
        raise ErreurHub("Chrome n'a pas produit le fichier PDF attendu.")
    return destination


def main(argv: list[str] | None = None) -> int:
    analyseur = argparse.ArgumentParser(description="Génère le tableau de bord HTML/PDF du labo.")
    analyseur.add_argument("--html", type=Path, help="chemin du document HTML à écrire")
    analyseur.add_argument("--pdf", type=Path, help="chemin du document PDF à écrire")
    args = analyseur.parse_args(argv)
    try:
        document = rendre_html(donnees_tableau(charger_config()))
        if args.html is not None:
            args.html.parent.mkdir(parents=True, exist_ok=True)
            args.html.write_text(document, encoding="utf-8")
        if args.pdf is not None:
            exporter_pdf(document, args.pdf)
        if args.html is None and args.pdf is None:
            print(document, end="")
        return 0
    except (ErreurHub, OSError, UnicodeError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
