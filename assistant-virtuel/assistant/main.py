"""Point d'entrée : serveur HTTP (messages WhatsApp entrants) + surveillance de Gmail.

Toutes les tâches passent par une seule file de travail, traitée dans l'ordre :
pas de risque que deux actions modifient le même brouillon en même temps.
"""

from __future__ import annotations

import hmac
import logging
import queue
import threading
import time
from contextlib import asynccontextmanager
from typing import Callable

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .agent import Assistant
from .config import Config
from .db import Database
from .digest import Schedule
from .gmail_client import GmailClient
from .llm import Brain
from .whatsapp import WhatsAppBridge

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("assistant")

cfg = Config.from_env()
jobs: "queue.Queue[Callable[[], None]]" = queue.Queue()
state: dict = {}


def worker() -> None:
    while True:
        job = jobs.get()
        try:
            job()
        except Exception:
            log.exception("Tâche en échec")
        finally:
            jobs.task_done()


def poller(assistant: Assistant) -> None:
    while True:
        jobs.put(assistant.poll_once)          # d'abord les derniers emails…
        jobs.put(assistant.maybe_send_digest)  # …puis le résumé du matin si c'est l'heure
        time.sleep(cfg.poll_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not cfg.bridge_token or cfg.bridge_token == "change-moi":
        raise RuntimeError("Définis BRIDGE_TOKEN dans .env (longue chaîne aléatoire).")
    db = Database(cfg.db_path)
    assistant = Assistant(
        db=db,
        gmail=GmailClient(cfg.gmail_token_file),
        brain=Brain(model_draft=cfg.model_draft, model_triage=cfg.model_triage,
                    profile=cfg.load_profile(), fallbacks=cfg.llm_fallbacks),
        channel=WhatsAppBridge(cfg.bridge_url, cfg.bridge_token),
        gmail_query=cfg.gmail_query,
        max_per_cycle=cfg.max_emails_per_cycle,
        timezone=cfg.timezone,
        schedule=Schedule.parse(cfg.digest_time, cfg.digest_days),
    )
    state["assistant"] = assistant
    threading.Thread(target=worker, daemon=True, name="worker").start()
    threading.Thread(target=poller, args=(assistant,), daemon=True, name="poller").start()
    log.info("Assistante démarrée (modèle : %s)", cfg.model_draft)
    yield


app = FastAPI(title="Assistante virtuelle", lifespan=lifespan)


class Incoming(BaseModel):
    text: str


@app.post("/whatsapp/incoming")
def incoming(msg: Incoming, x_bridge_token: str = Header(default="")) -> dict:
    if not hmac.compare_digest(x_bridge_token, cfg.bridge_token):
        raise HTTPException(status_code=401, detail="jeton invalide")
    assistant: Assistant = state["assistant"]
    jobs.put(lambda: assistant.handle_message(msg.text))
    return {"ok": True}


@app.get("/health")
def health() -> dict:
    return {"ok": True, "file_attente": jobs.qsize()}
