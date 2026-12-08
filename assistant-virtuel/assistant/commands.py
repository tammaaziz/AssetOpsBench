"""Commandes WhatsApp reconnues sans passer par l'IA (validation, modification…).

L'envoi d'un email passe UNIQUEMENT par ces commandes : jamais par une décision de l'IA.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass
class Command:
    action: str            # send | edit | replace | ignore | show | pending | help | digest
    email_id: int | None = None
    text: str = ""


def _normalize(word: str) -> str:
    word = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in word if not unicodedata.combining(c))


ACTIONS = {
    "send": {"ok", "oui", "envoie", "envoyer", "valide", "go"},
    "edit": {"modif", "modifie", "modifier", "change"},
    "replace": {"texte", "remplace"},
    "ignore": {"non", "ignore", "ignorer", "annule"},
    "show": {"voir", "montre", "lire"},
}
SIMPLE = {
    "pending": {"liste", "attente", "en attente", "brouillons"},
    "help": {"aide", "help", "?", "menu"},
    "digest": {"resume", "bilan", "point", "brief", "point du matin"},
}

_PATTERN = re.compile(r"^\s*(\S+)\s*#?(\d+)?\s*[:\-]?\s*(.*)$", re.DOTALL)


def parse(message: str) -> Command | None:
    """Renvoie la commande reconnue, ou None si c'est une demande libre pour l'IA."""
    stripped = message.strip()
    norm = _normalize(stripped).rstrip(" !.")
    for action, words in SIMPLE.items():
        if norm in words:
            return Command(action)

    match = _PATTERN.match(stripped)
    if not match:
        return None
    word, number, rest = match.groups()
    word = _normalize(word).rstrip(" !.:")
    email_id = int(number) if number else None
    rest = rest.strip()
    for action, words in ACTIONS.items():
        if word not in words:
            continue
        if action in {"send", "ignore", "show"}:
            # « ok 12 » ou « ok » seul ; « ok merci pour… » reste une phrase libre.
            if rest and _normalize(rest).rstrip(" !.") not in {"", "merci"}:
                return None
            return Command(action, email_id)
        if action in {"edit", "replace"}:
            if not rest and email_id is None:
                return None
            return Command(action, email_id, rest)
    return None


HELP = """🤖 *Ce que je comprends :*
• *ok 12* : envoyer la réponse à l'email #12 (*ok* seul s'il n'y en a qu'une en attente)
• *modif 12 plus formel, propose jeudi* : réécrire le brouillon
• *texte 12 <ta réponse>* : remplacer le brouillon par ton texte exact
• *non 12* : ignorer l'email
• *voir 12* : afficher l'email complet
• *liste* : brouillons en attente
• *résumé* : le point (brouillons à valider, emails importants, à retenir)
Tu peux aussi me parler normalement, par ex. « qu'est-ce que Karim m'a envoyé cette semaine ? »"""
