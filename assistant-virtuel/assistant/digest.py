"""Résumé automatique du matin (digest)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from . import db as dbm
from .gmail_client import sender_email

log = logging.getLogger(__name__)

DAY_NAMES = {"lun": 1, "mar": 2, "mer": 3, "jeu": 4, "ven": 5, "sam": 6, "dim": 7}
# Au-delà de ce délai après l'heure prévue (serveur éteint…), on ne rattrape plus le résumé.
CATCH_UP = timedelta(hours=4)
# Fenêtre maximale couverte par un résumé (ex. lundi : depuis vendredi).
MAX_WINDOW = timedelta(days=4)
DEFAULT_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class Schedule:
    at: time | None          # None = résumé automatique désactivé
    days: frozenset[int]     # 1 = lundi … 7 = dimanche

    @classmethod
    def parse(cls, at: str, days: str) -> "Schedule":
        at = at.strip()
        when = None
        if at:
            hh, _, mm = at.partition(":")
            when = time(int(hh), int(mm or 0))
        return cls(when, frozenset(parse_days(days)))

    def is_due(self, now_local: datetime, last_sent_date: str | None) -> bool:
        if self.at is None or now_local.isoweekday() not in self.days:
            return False
        if last_sent_date == now_local.date().isoformat():
            return False
        scheduled = now_local.replace(hour=self.at.hour, minute=self.at.minute,
                                      second=0, microsecond=0)
        return scheduled <= now_local < scheduled + CATCH_UP


def parse_days(spec: str) -> set[int]:
    """« 1-5 », « lun-ven », « lun,mer,ven » ou « tous »."""
    spec = spec.strip().lower()
    if spec in {"", "tous", "all", "*"}:
        return set(range(1, 8))
    days: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        start, _, end = part.partition("-")
        a = _day(start)
        b = _day(end) if end else a
        days.update(range(a, b + 1) if a <= b else [*range(a, 8), *range(1, b + 1)])
    return days


def _day(token: str) -> int:
    token = token.strip()[:3]
    if token.isdigit():
        value = int(token)
    else:
        value = DAY_NAMES.get(token.replace("é", "e"), 0)
    if not 1 <= value <= 7:
        raise ValueError(f"jour invalide : {token!r}")
    return value


def window_start(last_digest_at: str | None, now_utc: datetime) -> datetime:
    if last_digest_at:
        since = datetime.fromisoformat(last_digest_at)
        return max(since, now_utc - MAX_WINDOW)
    return now_utc - DEFAULT_WINDOW


def _age(created_at: str, now_utc: datetime) -> str:
    delta = now_utc - datetime.fromisoformat(created_at)
    hours = int(delta.total_seconds() // 3600)
    if hours < 1:
        return "< 1 h"
    if hours < 48:
        return f"{hours} h"
    return f"{hours // 24} j"


def build(db: dbm.Database, brain, *, since: datetime, now_utc: datetime,
          title: str = "☀️ *Bonjour ! Ton point du matin*") -> str:
    received = db.emails_since(since.isoformat(timespec="seconds"))
    pending = list(reversed(db.list_emails(status=dbm.PENDING, limit=50)))  # plus anciens d'abord
    important = [e for e in received
                 if e.priority == "haute" and e.status not in (dbm.PENDING, dbm.SENT)]
    suspects = [e for e in received if e.category == "suspect"]
    sent = [e for e in received if e.status == dbm.SENT]
    others = [e for e in received if e not in important and e not in suspects
              and e.status not in (dbm.PENDING, dbm.SENT)]

    lines = [title, ""]
    lines.append(f"📬 {len(received)} email(s) reçu(s) depuis le dernier point · "
                 f"{len(sent)} réponse(s) envoyée(s) · {len(pending)} brouillon(s) en attente")

    if pending:
        lines += ["", "📝 *À valider :*"]
        lines += [f"• *#{e.id}* {sender_email(e.from_addr)} — {e.summary or e.subject} "
                  f"_(depuis {_age(e.created_at, now_utc)})_" for e in pending]
    if important:
        lines += ["", "❗ *Important :*"]
        lines += [f"• *#{e.id}* {sender_email(e.from_addr)} — {e.summary or e.subject}"
                  for e in important]
    if suspects:
        lines += ["", "🚩 *Suspects :*"]
        lines += [f"• *#{e.id}* {sender_email(e.from_addr)} — {e.subject}" for e in suspects]
    if others:
        lines += ["", f"ℹ️ *Pour info ({len(others)}) :*"]
        lines += [f"• {sender_email(e.from_addr)} — {e.summary or e.subject}" for e in others[:10]]
        if len(others) > 10:
            lines.append(f"… et {len(others) - 10} autre(s)")

    if received or pending:
        try:
            key_points = brain.digest_points("\n".join(lines[2:]))
        except Exception:
            log.exception("Points clés indisponibles")
            key_points = ""
        if key_points:
            lines += ["", "🎯 *À retenir :*", key_points]
    else:
        lines += ["", "Rien de nouveau, boîte mail calme. 😌"]

    if pending:
        lines += ["", "👉 *ok N* pour envoyer, *voir N* pour relire, *liste* pour les brouillons."]
    return "\n".join(lines)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
