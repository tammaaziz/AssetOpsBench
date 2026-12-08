from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest

from assistant import commands, db as dbm
from assistant.agent import Assistant
from assistant.gmail_client import IncomingEmail, build_reply, parse_message
from assistant.llm import FALLBACK_BETA, Brain, Triage
from assistant.whatsapp import split_message


# --- doublures --------------------------------------------------------------
class FakeGmail:
    def __init__(self):
        self.inbox: dict[str, IncomingEmail] = {}
        self.sent: list[dict] = []

    def add(self, gid, sender="Karim <karim@client.ma>", subject="Devis", body="Bonjour, un devis ?"):
        self.inbox[gid] = IncomingEmail(
            gmail_id=gid, thread_id=f"t{gid}", from_addr=sender, reply_to=sender,
            to_addr="moi@gmail.com", subject=subject, message_id=f"<{gid}@mail>",
            references_hdr=None, date_hdr="lun. 7 déc. 2026", body=body,
        )

    def list_ids(self, query, max_results=50):
        return list(reversed(self.inbox))  # Gmail renvoie le plus récent d'abord

    def get(self, gid):
        return self.inbox[gid]

    def send_reply(self, **kwargs):
        self.sent.append(kwargs)
        return "sent-id"


class FakeBrain:
    def __init__(self, triage=None):
        self.next_triage = triage or Triage("client", "haute", True, "Demande de devis.")
        self.drafts = 0
        self.chats: list = []

    def triage(self, text):
        assert "<email>" in text
        return self.next_triage

    def draft_reply(self, text, previous_draft=None, instructions=None):
        self.drafts += 1
        return f"Brouillon {self.drafts}" + (f" ({instructions})" if instructions else "")

    def digest_points(self, overview):
        self.overviews = getattr(self, "overviews", []) + [overview]
        return "• Valider le devis de Karim"

    def chat(self, messages, tools, handlers):
        self.chats.append(messages)
        return "Réponse libre"


class FakeChannel:
    def __init__(self):
        self.messages: list[str] = []

    def send(self, text):
        self.messages.append(text)


def make(triage=None, schedule=None, tz="UTC"):
    gmail, brain, channel = FakeGmail(), FakeBrain(triage), FakeChannel()
    a = Assistant(db=dbm.Database(":memory:"), gmail=gmail, brain=brain, channel=channel,
                  gmail_query="q", timezone=tz, schedule=schedule)
    return a, gmail, brain, channel


# --- commandes --------------------------------------------------------------
@pytest.mark.parametrize("text,action,num,rest", [
    ("ok 12", "send", 12, ""),
    ("OK", "send", None, ""),
    ("Envoie #3", "send", 3, ""),
    ("modif 12 plus formel", "edit", 12, "plus formel"),
    ("Modifie 4: propose jeudi", "edit", 4, "propose jeudi"),
    ("texte 5 Bonjour Karim", "replace", 5, "Bonjour Karim"),
    ("non 7", "ignore", 7, ""),
    ("voir 2", "show", 2, ""),
    ("liste", "pending", None, ""),
    ("Résumé", "digest", None, ""),
    ("aide", "help", None, ""),
])
def test_parse_commands(text, action, num, rest):
    cmd = commands.parse(text)
    assert cmd is not None
    assert (cmd.action, cmd.email_id, cmd.text) == (action, num, rest)


@pytest.mark.parametrize("text", [
    "ok mais rappelle-moi demain",
    "qu'est-ce que Karim m'a envoyé ?",
    "non je pense pas que ce soit utile",
    "modif",
])
def test_free_text_is_not_a_command(text):
    assert commands.parse(text) is None


# --- parcours complet -------------------------------------------------------
def test_first_poll_skips_history_then_processes_new_email():
    a, gmail, brain, channel = make()
    gmail.add("old")
    assert a.poll_once() == 0
    assert brain.drafts == 0 and "connectée" in channel.messages[-1]

    gmail.add("new")
    assert a.poll_once() == 1
    assert brain.drafts == 1
    msg = channel.messages[-1]
    assert msg.startswith("🤖") and "#2" in msg and "Brouillon 1" in msg and "ok 2" in msg
    assert a.poll_once() == 0  # pas de doublon


def test_validate_and_send():
    a, gmail, brain, channel = make()
    a.poll_once()
    gmail.add("m1")
    a.poll_once()
    a.handle_message("modif 1 plus court")
    assert "Brouillon 2 (plus court)" in channel.messages[-1]
    a.handle_message("ok")
    assert len(gmail.sent) == 1
    sent = gmail.sent[0]
    assert sent["body"] == "Brouillon 2 (plus court)"
    assert sent["thread_id"] == "tm1" and sent["message_id"] == "<m1@mail>"
    assert a.db.get_email(1).status == dbm.SENT
    a.handle_message("ok 1")
    assert len(gmail.sent) == 1 and "déjà été envoyée" in channel.messages[-1]


def test_ok_without_number_is_ambiguous_with_two_pending():
    a, gmail, _, channel = make()
    a.poll_once()
    gmail.add("a")
    gmail.add("b")
    a.poll_once()
    a.handle_message("ok")
    assert gmail.sent == [] and "Plusieurs brouillons" in channel.messages[-1]


def test_newsletter_is_silent_and_never_drafted():
    a, gmail, brain, channel = make(Triage("newsletter", "basse", True, "Promo"))
    a.poll_once()
    gmail.add("n")
    count = len(channel.messages)
    a.poll_once()
    assert brain.drafts == 0 and len(channel.messages) == count
    assert a.db.get_email(1).status == dbm.INFO


def test_replace_and_ignore():
    a, gmail, _, channel = make()
    a.poll_once()
    gmail.add("x")
    a.poll_once()
    a.handle_message("texte 1 Merci, je reviens vers vous.")
    assert a.db.get_email(1).draft == "Merci, je reviens vers vous."
    a.handle_message("non 1")
    assert a.db.get_email(1).status == dbm.IGNORED


def test_free_text_goes_to_chat_with_tools():
    a, _, brain, channel = make()
    a.handle_message("Quels mails importants aujourd'hui ?")
    assert channel.messages[-1] == "🤖 Réponse libre"
    assert brain.chats[0][-1]["content"].endswith("Quels mails importants aujourd'hui ?")
    names = {t["name"] for t in a.registry.definitions()}
    assert "preparer_reponse" in names
    assert not any("envoy" in n for n in names)  # aucun outil d'envoi pour l'IA


def test_prepare_tool_creates_draft_but_does_not_send():
    a, gmail, brain, channel = make()
    a.poll_once()
    gmail.add("y")
    a.poll_once()
    out = a.registry.handlers()["preparer_reponse"]({"numero": 1, "consignes": "accepter"})
    assert "validation" in out and gmail.sent == []
    assert "Brouillon 2 (accepter)" in channel.messages[-1]


# --- Claude (client simulé) -------------------------------------------------
class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def _resp(stop, *blocks):
    return SimpleNamespace(stop_reason=stop, content=list(blocks), stop_details=None)


def _text(t):
    return SimpleNamespace(type="text", text=t)


def test_brain_tool_loop_and_fallbacks():
    tool_use = SimpleNamespace(type="tool_use", id="tu1", name="lire_email", input={"numero": 1})
    fake = FakeMessages([_resp("tool_use", tool_use), _resp("end_turn", _text("C'est un devis."))])
    client = SimpleNamespace(beta=SimpleNamespace(messages=fake))
    brain = Brain(model_draft="claude-opus-5-5", model_triage="claude-opus-5-5",
                  profile="Profil", client=client)
    out = brain.chat([{"role": "user", "content": "lis le 1"}],
                     tools=[{"name": "lire_email"}], handlers={"lire_email": lambda a: "contenu"})
    assert out == "C'est un devis."
    first, second = fake.calls
    assert first["betas"] == [FALLBACK_BETA] and first["fallbacks"] == "default"
    assert "thinking" not in first
    result = second["messages"][-1]["content"][0]
    assert result["tool_use_id"] == "tu1" and result["content"] == "contenu"


def test_brain_triage_parses_json_and_no_fallback_for_other_models():
    fake = FakeMessages([_resp("end_turn", _text(
        '{"categorie":"client","priorite":"haute","reponse_necessaire":true,"resume":"ok"}'))])
    brain = Brain(model_draft="x", model_triage="claude-haiku-5-5", profile="",
                  client=SimpleNamespace(beta=SimpleNamespace(messages=fake)))
    tri = brain.triage("<email>…</email>")
    assert tri.reponse_necessaire and tri.priorite == "haute"
    call = fake.calls[0]
    assert "fallbacks" not in call
    assert call["output_config"]["format"]["type"] == "json_schema"


# --- utilitaires ------------------------------------------------------------
def test_parse_gmail_message_and_build_reply():
    b64 = lambda s: base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")
    msg = {
        "id": "g1", "threadId": "t1",
        "payload": {
            "headers": [
                {"name": "From", "value": "A <a@x.ma>"}, {"name": "Subject", "value": "Salut"},
                {"name": "Message-ID", "value": "<m@x>"}, {"name": "To", "value": "moi@g.com"},
            ],
            "mimeType": "multipart/alternative",
            "parts": [{"mimeType": "text/html", "body": {"data": b64("<p>Bonjour&nbsp;toi</p>")}}],
        },
    }
    e = parse_message(msg)
    assert e.body == "Bonjour\xa0toi" and e.reply_to == "A <a@x.ma>"
    reply = build_reply(to=e.reply_to, subject=e.subject, body="Merci", message_id=e.message_id,
                        references=None)
    assert reply["Subject"] == "Re: Salut" and reply["In-Reply-To"] == "<m@x>"


def test_split_message():
    text = "\n".join(["ligne " * 50] * 40)
    parts = split_message(text, size=1000)
    assert all(len(p) <= 1000 for p in parts)
    assert "".join(parts).replace("\n", "") == text.replace("\n", "")


# --- point du matin ---------------------------------------------------------
from datetime import datetime, timedelta, timezone as tzmod  # noqa: E402

from assistant import digest  # noqa: E402


def test_parse_days():
    assert digest.parse_days("lun-ven") == {1, 2, 3, 4, 5}
    assert digest.parse_days("tous") == set(range(1, 8))
    assert digest.parse_days("lun,mer,ven") == {1, 3, 5}
    assert digest.parse_days("dim-jeu") == {7, 1, 2, 3, 4}
    assert digest.parse_days("1-3") == {1, 2, 3}
    with pytest.raises(ValueError):
        digest.parse_days("xyz")


def test_schedule_is_due():
    sched = digest.Schedule.parse("08:00", "lun-ven")
    tz = tzmod(timedelta(hours=1))
    mon = lambda h, m=0: datetime(2026, 12, 7, h, m, tzinfo=tz)  # lundi
    assert not sched.is_due(mon(7, 59), None)
    assert sched.is_due(mon(8, 0), None)
    assert sched.is_due(mon(11, 30), None)          # rattrapage après redémarrage
    assert not sched.is_due(mon(12, 30), None)      # trop tard
    assert not sched.is_due(mon(9), "2026-12-07")   # déjà envoyé aujourd'hui
    assert not sched.is_due(datetime(2026, 12, 12, 9, tzinfo=tz), None)  # samedi
    assert not digest.Schedule.parse("", "tous").is_due(mon(9), None)    # désactivé


def test_morning_digest_sent_once_with_pending_and_key_points():
    a, gmail, brain, channel = make(schedule=digest.Schedule.parse("08:00", "lun-ven"))
    a.poll_once()
    gmail.add("d1", subject="Devis Wi-Fi")
    a.poll_once()
    a.db._conn.execute("UPDATE emails SET created_at = '2026-12-06T18:00:00+00:00' WHERE id = 1")
    now = datetime(2026, 12, 7, 8, 5, tzinfo=tzmod.utc)  # lundi 8 h 05
    assert a.maybe_send_digest(now - timedelta(minutes=10)) is False
    assert a.maybe_send_digest(now) is True
    msg = channel.messages[-1]
    assert "Ton point du matin" in msg and "À valider" in msg and "*#1*" in msg
    assert "Valider le devis de Karim" in msg and "1 email(s) reçu(s)" in msg
    assert a.maybe_send_digest(now + timedelta(minutes=1)) is False  # une seule fois


def test_digest_window_starts_at_previous_digest():
    a, gmail, _, channel = make(schedule=digest.Schedule.parse("08:00", "tous"))
    a.poll_once()
    gmail.add("e1")
    a.poll_once()
    a.handle_message("non 1")
    first = datetime.now(tzmod.utc)
    a.digest(first, automatic=True)
    a.handle_message("résumé")  # à la demande : rien de neuf depuis le point
    assert "0 email(s) reçu(s)" in channel.messages[-1]
    assert "Rien de nouveau" in channel.messages[-1]
    assert a.db.get_kv("last_digest_at") == first.isoformat(timespec="seconds")
