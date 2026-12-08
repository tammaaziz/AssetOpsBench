"""Client du pont WhatsApp (service Node.js qui pilote ton compte WhatsApp)."""

from __future__ import annotations

import logging
from typing import Protocol

import httpx

log = logging.getLogger(__name__)

# WhatsApp accepte de longs messages, mais on découpe pour rester lisible.
CHUNK = 3500


class Channel(Protocol):
    """Interface d'un canal de discussion. Permet d'ajouter Telegram, SMS, etc."""

    def send(self, text: str) -> None: ...


def split_message(text: str, size: int = CHUNK) -> list[str]:
    if len(text) <= size:
        return [text]
    parts: list[str] = []
    current = ""
    for para in text.split("\n"):
        while len(para) > size:
            if current:
                parts.append(current)
                current = ""
            parts.append(para[:size])
            para = para[size:]
        candidate = f"{current}\n{para}" if current else para
        if len(candidate) > size:
            parts.append(current)
            current = para
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


class WhatsAppBridge:
    def __init__(self, base_url: str, token: str):
        self._url = f"{base_url}/send"
        self._headers = {"X-Bridge-Token": token}

    def send(self, text: str) -> None:
        for part in split_message(text):
            resp = httpx.post(self._url, json={"text": part}, headers=self._headers, timeout=30)
            if resp.status_code != 200:
                log.error("Envoi WhatsApp échoué (%s) : %s", resp.status_code, resp.text)
                resp.raise_for_status()
