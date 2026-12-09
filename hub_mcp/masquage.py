"""Masquage des secrets avant toute écriture (journal, consignes, rapports)."""

from __future__ import annotations

import re

MASQUE = "‹masqué›"
MASQUE_ENV = "‹masqué : .env›"
LIMITE_DETAIL = 2000

# Chaque motif remplace le groupe « secret » (ou toute la correspondance s'il n'y en a pas).
_MOTIFS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+(?P<secret>[A-Za-z0-9._~+/=-]+)"),
    re.compile(
        r"(?i)\b(?:password|passwd|mot_de_passe|secret|token|api[_-]?key|access[_-]?key)"
        r"\s*[:=]\s*(?P<guillemet>[\"'`])(?P<secret>.*?)(?P=guillemet)"
    ),
    re.compile(
        r"(?i)\b(?:password|passwd|mot_de_passe|secret|token|api[_-]?key|access[_-]?key)"
        r"\s*[:=]\s*(?P<secret>[^\s'\"`]+)"
    ),
)

_ENV = re.compile(r"(^|[\s/'\"])\.env(\.[\w-]+)?\b")


def _remplacer(correspondance: re.Match[str]) -> str:
    if "secret" in correspondance.groupdict() and correspondance.group("secret") is not None:
        debut, fin = correspondance.span("secret")
        base = correspondance.start()
        texte = correspondance.group(0)
        return texte[: debut - base] + MASQUE + texte[fin - base :]
    return MASQUE


def masquer(texte: str) -> str:
    """Remplace les secrets reconnus par ‹masqué›."""
    for motif in _MOTIFS:
        texte = motif.sub(_remplacer, texte)
    return texte


def masquer_detail(detail: str | None) -> str | None:
    """Masque un détail d'événement : tout entier s'il touche un .env, puis tronqué à LIMITE_DETAIL."""
    if detail is None:
        return None
    if _ENV.search(detail):
        return MASQUE_ENV
    return masquer(detail)[:LIMITE_DETAIL]
