"""Configuration lue depuis les variables d'environnement (fichier .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: str = ".env") -> None:
    """Charge un fichier .env simple (CLE=valeur) sans dépendance externe."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "oui", "on"}


@dataclass(frozen=True)
class Config:
    model_draft: str
    model_triage: str
    llm_fallbacks: bool
    gmail_token_file: str
    gmail_query: str
    poll_seconds: int
    max_emails_per_cycle: int
    bridge_url: str
    bridge_token: str
    db_path: str
    profile_file: str
    timezone: str
    digest_time: str
    digest_days: str

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv()
        env = os.environ.get
        return cls(
            model_draft=env("MODEL_DRAFT", "claude-opus-5-5"),
            model_triage=env("MODEL_TRIAGE", "claude-opus-5-5"),
            llm_fallbacks=_bool(env("LLM_FALLBACKS", "true")),
            gmail_token_file=env("GMAIL_TOKEN_FILE", "data/token.json"),
            gmail_query=env(
                "GMAIL_QUERY",
                "in:inbox is:unread newer_than:2d -category:promotions -category:social",
            ),
            poll_seconds=int(env("POLL_SECONDS", "60")),
            max_emails_per_cycle=int(env("MAX_EMAILS_PER_CYCLE", "10")),
            bridge_url=env("BRIDGE_URL", "http://localhost:3001").rstrip("/"),
            bridge_token=env("BRIDGE_TOKEN", ""),
            db_path=env("DB_PATH", "data/assistant.db"),
            profile_file=env("PROFILE_FILE", "data/profil.md"),
            timezone=env("TIMEZONE", "Africa/Casablanca"),
            digest_time=env("DIGEST_TIME", "08:00"),
            digest_days=env("DIGEST_DAYS", "lun-ven"),
        )

    def load_profile(self) -> str:
        p = Path(self.profile_file)
        if p.exists():
            return p.read_text(encoding="utf-8")
        example = Path("data/profil.example.md")
        return example.read_text(encoding="utf-8") if example.exists() else ""
