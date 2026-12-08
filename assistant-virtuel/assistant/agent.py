"""L'assistante : relie Gmail, Claude et WhatsApp."""

from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from . import commands, db as dbm, digest
from .gmail_client import sender_email
from .llm import Brain, LLMRefusal, format_email
from .skills import Registry, SkillContext

log = logging.getLogger(__name__)

NO_REPLY_CATEGORIES = {"spam", "newsletter", "notification", "suspect"}
PREFIX = "🤖 "


class Assistant:
    def __init__(self, *, db: dbm.Database, gmail, brain: Brain, channel,
                 gmail_query: str, max_per_cycle: int = 10, timezone: str = "UTC",
                 skills: list[str] | None = None,
                 schedule: digest.Schedule | None = None):
        self.db = db
        self.gmail = gmail
        self.brain = brain
        self.channel = channel
        self.gmail_query = gmail_query
        self.max_per_cycle = max_per_cycle
        self.tz = ZoneInfo(timezone)
        self.schedule = schedule or digest.Schedule(None, frozenset())
        self.registry = Registry.load(SkillContext(db=db, assistant=self), skills)

    # --- utilitaires ------------------------------------------------------
    def say(self, text: str) -> None:
        self.channel.send(PREFIX + text)

    @staticmethod
    def _email_text(e: dbm.Email) -> str:
        return format_email(from_addr=e.from_addr, to_addr=e.to_addr, subject=e.subject,
                            date=e.date_hdr, body=e.body)

    def _draft_message(self, e: dbm.Email, title: str = "📩 Nouvel email") -> str:
        return (
            f"{title} *#{e.id}*\n"
            f"*De :* {e.from_addr}\n*Objet :* {e.subject}\n"
            f"*Priorité :* {e.priority or '?'}\n*Résumé :* {e.summary or '-'}\n\n"
            f"✍️ *Brouillon proposé :*\n────────\n{e.draft}\n────────\n"
            f"👉 *ok {e.id}* pour envoyer · *modif {e.id} <consigne>* · *non {e.id}*"
        )

    # --- emails entrants --------------------------------------------------
    def poll_once(self) -> int:
        """Récupère les nouveaux emails ; renvoie le nombre traité."""
        ids = self.gmail.list_ids(self.gmail_query)
        if self.db.get_kv("bootstrapped") is None:
            # Premier démarrage : on ne traite pas tout l'historique, seulement la suite.
            for gid in ids:
                if not self.db.has_email(gid):
                    self.db.add_email(status=dbm.SKIPPED, gmail_id=gid)
            self.db.set_kv("bootstrapped", datetime.now(self.tz).isoformat())
            self.say("Je suis connectée à ta boîte mail. Je te préviendrai des nouveaux "
                     "emails. Écris *aide* pour voir ce que je sais faire.")
            return 0
        new_ids = [gid for gid in reversed(ids) if not self.db.has_email(gid)]
        for gid in new_ids[: self.max_per_cycle]:
            self.process_email(gid)
        return min(len(new_ids), self.max_per_cycle)

    def process_email(self, gmail_id: str) -> None:
        msg = self.gmail.get(gmail_id)
        email_id = self.db.add_email(
            status=dbm.NEW, gmail_id=msg.gmail_id, thread_id=msg.thread_id,
            from_addr=msg.from_addr, to_addr=msg.reply_to, subject=msg.subject,
            message_id=msg.message_id, references_hdr=msg.references_hdr,
            date_hdr=msg.date_hdr, body=msg.body,
        )
        e = self.db.get_email(email_id)
        text = self._email_text(e)
        try:
            tri = self.brain.triage(text)
        except Exception as exc:
            log.exception("Tri impossible pour %s", gmail_id)
            self.db.update_email(email_id, status=dbm.INFO, summary=f"analyse impossible : {exc}")
            self.say(f"⚠️ Email *#{email_id}* de {msg.from_addr} (« {msg.subject} ») : "
                     f"je n'ai pas pu l'analyser. Écris *voir {email_id}* pour le lire.")
            return
        self.db.update_email(email_id, category=tri.categorie, priority=tri.priorite,
                             summary=tri.resume)

        if tri.reponse_necessaire and tri.categorie not in NO_REPLY_CATEGORIES:
            try:
                draft = self.brain.draft_reply(text)
            except LLMRefusal as exc:
                self.db.update_email(email_id, status=dbm.INFO)
                self.say(f"📩 *#{email_id}* de {msg.from_addr} : {tri.resume}\n"
                         f"Je n'ai pas pu rédiger de réponse ({exc}).")
                return
            self.db.update_email(email_id, draft=draft, status=dbm.PENDING)
            self.say(self._draft_message(self.db.get_email(email_id)))
            return

        self.db.update_email(email_id, status=dbm.INFO)
        if tri.categorie == "suspect":
            self.say(f"🚩 Email suspect *#{email_id}* de {msg.from_addr} (« {msg.subject} ») : "
                     f"{tri.resume}")
        elif tri.priorite == "haute":
            self.say(f"ℹ️ *#{email_id}* (important, sans réponse nécessaire) de "
                     f"{msg.from_addr} : {tri.resume}")

    # --- actions sur un brouillon -----------------------------------------
    def _resolve(self, email_id: int | None) -> dbm.Email | None:
        if email_id is not None:
            e = self.db.get_email(email_id)
            if not e or e.status == dbm.SKIPPED:
                self.say(f"Je ne trouve pas l'email #{email_id}.")
                return None
            return e
        pending = self.db.list_emails(status=dbm.PENDING, limit=5)
        if len(pending) == 1:
            return pending[0]
        if not pending:
            self.say("Aucun brouillon en attente.")
        else:
            nums = ", ".join(f"#{p.id}" for p in pending)
            self.say(f"Plusieurs brouillons en attente ({nums}) : précise le numéro, ex. *ok {pending[0].id}*.")
        return None

    def send(self, email_id: int | None) -> None:
        e = self._resolve(email_id)
        if not e:
            return
        if e.status == dbm.SENT:
            self.say(f"La réponse à #{e.id} a déjà été envoyée.")
            return
        if not e.draft:
            self.say(f"Pas de brouillon pour #{e.id}. Écris *modif {e.id} <consigne>* pour en créer un.")
            return
        self.gmail.send_reply(
            reply_to=e.to_addr or e.from_addr, subject=e.subject, body=e.draft,
            thread_id=e.thread_id, message_id=e.message_id, references=e.references_hdr,
        )
        self.db.update_email(e.id, status=dbm.SENT)
        self.say(f"✅ Réponse envoyée à {sender_email(e.to_addr or e.from_addr)} (#{e.id}).")

    def redraft(self, email_id: int | None, instructions: str | None) -> None:
        e = self._resolve(email_id)
        if not e:
            return
        draft = self.brain.draft_reply(self._email_text(e), previous_draft=e.draft,
                                       instructions=instructions)
        self.db.update_email(e.id, draft=draft, status=dbm.PENDING)
        self.say(self._draft_message(self.db.get_email(e.id), title="✏️ Nouveau brouillon"))

    def replace(self, email_id: int | None, text: str) -> None:
        e = self._resolve(email_id)
        if not e:
            return
        if not text:
            self.say(f"Écris le texte après le numéro, ex. *texte {e.id} Bonjour, …*")
            return
        self.db.update_email(e.id, draft=text, status=dbm.PENDING)
        self.say(f"Brouillon #{e.id} remplacé par ton texte. *ok {e.id}* pour l'envoyer.")

    def ignore(self, email_id: int | None) -> None:
        e = self._resolve(email_id)
        if e:
            self.db.update_email(e.id, status=dbm.IGNORED)
            self.say(f"👍 Email #{e.id} ignoré.")

    def show(self, email_id: int | None) -> None:
        e = self._resolve(email_id)
        if e:
            self.say(f"📧 *#{e.id}* — {e.from_addr}\n*Objet :* {e.subject}\n*Date :* {e.date_hdr}"
                     f"\n\n{e.body}")

    def list_pending(self) -> None:
        pending = self.db.list_emails(status=dbm.PENDING, limit=20)
        if not pending:
            self.say("Aucun brouillon en attente. 👌")
            return
        lines = [f"• *#{p.id}* {p.from_addr} — {p.subject}" for p in pending]
        self.say("📝 *Brouillons en attente :*\n" + "\n".join(lines))

    # --- résumé du matin ---------------------------------------------------
    def digest(self, now_utc: datetime | None = None, *, automatic: bool = False) -> None:
        now_utc = now_utc or digest.utc_now()
        since = digest.window_start(self.db.get_kv("last_digest_at"), now_utc)
        title = ("☀️ *Bonjour ! Ton point du matin*" if automatic
                 else "📋 *Le point depuis le dernier résumé*")
        self.say(digest.build(self.db, self.brain, since=since, now_utc=now_utc, title=title))
        if automatic:
            self.db.set_kv("last_digest_at", now_utc.isoformat(timespec="seconds"))
            self.db.set_kv("last_digest_date", now_utc.astimezone(self.tz).date().isoformat())

    def maybe_send_digest(self, now_utc: datetime | None = None) -> bool:
        """Envoie le résumé du matin s'il est l'heure et qu'il n'a pas encore été envoyé."""
        now_utc = now_utc or digest.utc_now()
        if not self.schedule.is_due(now_utc.astimezone(self.tz), self.db.get_kv("last_digest_date")):
            return False
        self.digest(now_utc, automatic=True)
        return True

    # --- messages de l'utilisateur ----------------------------------------
    def handle_message(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        cmd = commands.parse(text)
        try:
            if cmd is None:
                self.chat(text)
            elif cmd.action == "send":
                self.send(cmd.email_id)
            elif cmd.action == "edit":
                self.redraft(cmd.email_id, cmd.text or None)
            elif cmd.action == "replace":
                self.replace(cmd.email_id, cmd.text)
            elif cmd.action == "ignore":
                self.ignore(cmd.email_id)
            elif cmd.action == "show":
                self.show(cmd.email_id)
            elif cmd.action == "pending":
                self.list_pending()
            elif cmd.action == "digest":
                self.digest()
            else:
                self.say(commands.HELP)
        except LLMRefusal as exc:
            self.say(f"Je ne peux pas traiter cette demande ({exc}).")
        except Exception as exc:
            log.exception("Erreur en traitant : %s", text)
            self.say(f"⚠️ Une erreur est survenue : {exc}")

    def chat(self, text: str) -> None:
        history = self.db.recent_chat(limit=20)
        while history and history[0][0] != "user":
            history.pop(0)
        now = datetime.now(self.tz).strftime("%A %d/%m/%Y %H:%M")
        n_pending = len(self.db.list_emails(status=dbm.PENDING, limit=50))
        messages = [{"role": r, "content": c} for r, c in history]
        messages.append({
            "role": "user",
            "content": f"[Contexte : {now}, {n_pending} brouillon(s) en attente]\n{text}",
        })
        reply = self.brain.chat(messages, self.registry.definitions(), self.registry.handlers())
        self.db.add_chat("user", text)
        self.db.add_chat("assistant", reply or "…")
        if reply:
            self.say(reply)
