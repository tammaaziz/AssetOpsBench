"""Compétences (« skills ») de l'assistante.

Chaque compétence est un module qui expose une fonction ``register(ctx)`` renvoyant une liste
d'outils. Pour ajouter une capacité (agenda, CRM, devis…), crée un nouveau module dans ce
dossier et ajoute son nom à ``ENABLED_SKILLS`` : l'agent n'a pas besoin d'être modifié.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Callable

ENABLED_SKILLS = ["emails"]


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict], str]

    def definition(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "strict": True,
        }


@dataclass
class SkillContext:
    """Ce que les compétences peuvent utiliser (base de données, agent, configuration…)."""

    db: Any
    assistant: Any
    extras: dict = field(default_factory=dict)


class Registry:
    def __init__(self, tools: list[Tool]):
        self.tools = tools

    @classmethod
    def load(cls, ctx: SkillContext, names: list[str] | None = None) -> "Registry":
        tools: list[Tool] = []
        for name in names or ENABLED_SKILLS:
            module = importlib.import_module(f"{__name__}.{name}")
            tools.extend(module.register(ctx))
        return cls(tools)

    def definitions(self) -> list[dict]:
        return [t.definition() for t in self.tools]

    def handlers(self) -> dict[str, Callable[[dict], str]]:
        return {t.name: t.handler for t in self.tools}
