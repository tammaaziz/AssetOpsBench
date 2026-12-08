"""Compétence « emails » : consulter les emails reçus et préparer des réponses."""

from __future__ import annotations

from . import SkillContext, Tool

STATUS_LABELS = {
    "pending": "brouillon en attente",
    "sent": "réponse envoyée",
    "ignored": "ignoré",
    "info": "pour info",
    "new": "en cours d'analyse",
}


def _line(e) -> str:
    status = STATUS_LABELS.get(e.status, e.status)
    return (f"#{e.id} | {e.from_addr} | {e.subject} | priorité {e.priority or '?'} | "
            f"{status} | {e.summary or ''}")


def register(ctx: SkillContext) -> list[Tool]:
    db = ctx.db

    def list_recent(args: dict) -> str:
        status = args.get("statut")
        status = None if status in (None, "", "tous") else status
        emails = db.list_emails(status=status, limit=args.get("limite") or 15)
        emails = [e for e in emails if e.status != "skipped"]
        return "\n".join(_line(e) for e in emails) or "Aucun email."

    def search(args: dict) -> str:
        emails = db.search_emails(args["texte"], limit=10)
        return "\n".join(_line(e) for e in emails) or "Aucun résultat."

    def read(args: dict) -> str:
        e = db.get_email(args["numero"])
        if not e:
            return "Email introuvable."
        out = (f"#{e.id}\nDe : {e.from_addr}\nObjet : {e.subject}\nDate : {e.date_hdr}\n"
               f"<email>\n{e.body}\n</email>")
        if e.draft:
            out += f"\n\nBrouillon actuel :\n{e.draft}"
        return out

    def prepare(args: dict) -> str:
        ctx.assistant.redraft(args["numero"], args.get("consignes") or None)
        return ("Brouillon préparé et envoyé à l'utilisateur sur WhatsApp pour validation. "
                "Ne le répète pas en entier.")

    num = {"type": "integer", "description": "Numéro de l'email (#N)"}
    return [
        Tool(
            name="lister_emails",
            description="Liste les derniers emails traités, éventuellement filtrés par statut "
                        "(pending = brouillon en attente, sent, ignored, info).",
            input_schema={
                "type": "object",
                "properties": {
                    "statut": {"type": "string",
                               "enum": ["tous", "pending", "sent", "ignored", "info"]},
                    "limite": {"type": "integer", "description": "Nombre maximum (ex. 15)"},
                },
                "required": ["statut", "limite"],
                "additionalProperties": False,
            },
            handler=list_recent,
        ),
        Tool(
            name="chercher_emails",
            description="Cherche dans les emails déjà reçus (expéditeur, objet, contenu).",
            input_schema={
                "type": "object",
                "properties": {"texte": {"type": "string"}},
                "required": ["texte"],
                "additionalProperties": False,
            },
            handler=search,
        ),
        Tool(
            name="lire_email",
            description="Affiche le contenu complet d'un email et son brouillon éventuel.",
            input_schema={
                "type": "object",
                "properties": {"numero": num},
                "required": ["numero"],
                "additionalProperties": False,
            },
            handler=read,
        ),
        Tool(
            name="preparer_reponse",
            description="Rédige (ou réécrit) le brouillon de réponse à un email selon des "
                        "consignes, puis l'envoie à l'utilisateur pour validation. "
                        "N'envoie PAS l'email.",
            input_schema={
                "type": "object",
                "properties": {"numero": num, "consignes": {"type": "string",
                                                         "description": "Vide si aucune"}},
                "required": ["numero", "consignes"],
                "additionalProperties": False,
            },
            handler=prepare,
        ),
    ]
