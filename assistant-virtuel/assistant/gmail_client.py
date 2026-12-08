"""Accès Gmail : lecture des nouveaux emails et envoi des réponses."""

from __future__ import annotations

import base64
import html
import re
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import parseaddr

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

MAX_BODY_CHARS = 30_000


@dataclass
class IncomingEmail:
    gmail_id: str
    thread_id: str
    from_addr: str
    reply_to: str
    to_addr: str
    subject: str
    message_id: str | None
    references_hdr: str | None
    date_hdr: str | None
    body: str


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", raw)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = html.unescape(raw)
    return re.sub(r"\n{3,}", "\n\n", raw).strip()


def extract_body(payload: dict) -> str:
    """Retourne le texte d'un message Gmail (text/plain de préférence, sinon HTML converti)."""
    plain: list[str] = []
    htmls: list[str] = []

    def walk(part: dict) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            htmls.append(_decode(data))
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    text = "\n".join(plain).strip() or html_to_text("\n".join(htmls))
    if len(text) > MAX_BODY_CHARS:
        text = text[:MAX_BODY_CHARS] + "\n[… email tronqué, trop long]"
    return text


def parse_message(msg: dict) -> IncomingEmail:
    headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
    from_addr = headers.get("from", "")
    return IncomingEmail(
        gmail_id=msg["id"],
        thread_id=msg.get("threadId", ""),
        from_addr=from_addr,
        reply_to=headers.get("reply-to", from_addr),
        to_addr=headers.get("to", ""),
        subject=headers.get("subject", "(sans objet)"),
        message_id=headers.get("message-id"),
        references_hdr=headers.get("references"),
        date_hdr=headers.get("date"),
        body=extract_body(msg["payload"]),
    )


def build_reply(
    *, to: str, subject: str, body: str, message_id: str | None, references: str | None
) -> EmailMessage:
    reply = EmailMessage()
    reply["To"] = to
    reply["Subject"] = subject if subject.lower().startswith(("re:", "re :")) else f"Re: {subject}"
    if message_id:
        reply["In-Reply-To"] = message_id
        reply["References"] = f"{references} {message_id}".strip() if references else message_id
    reply.set_content(body)
    return reply


class GmailClient:
    def __init__(self, token_file: str):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials.from_authorized_user_file(token_file, SCOPES)
        if not creds.valid and creds.refresh_token:
            creds.refresh(Request())
        self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)

    def list_ids(self, query: str, max_results: int = 50) -> list[str]:
        res = (
            self._service.users()
            .messages()
            .list(userId="me", q=query, maxResults=max_results)
            .execute()
        )
        return [m["id"] for m in res.get("messages", [])]

    def get(self, gmail_id: str) -> IncomingEmail:
        msg = (
            self._service.users()
            .messages()
            .get(userId="me", id=gmail_id, format="full")
            .execute()
        )
        return parse_message(msg)

    def send_reply(
        self,
        *,
        reply_to: str,
        subject: str,
        body: str,
        thread_id: str | None,
        message_id: str | None,
        references: str | None,
    ) -> str:
        mime = build_reply(
            to=reply_to, subject=subject, body=body, message_id=message_id, references=references
        )
        raw = base64.urlsafe_b64encode(mime.as_bytes()).decode()
        payload: dict = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id
        sent = self._service.users().messages().send(userId="me", body=payload).execute()
        return sent.get("id", "")


def sender_email(from_addr: str) -> str:
    return parseaddr(from_addr)[1] or from_addr
