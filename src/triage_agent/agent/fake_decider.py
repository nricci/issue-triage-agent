"""Deciders sin modelo, para el modo fake (`USE_REAL_GEMINI=0`).

`ScriptedDecider` devuelve una secuencia fija de tool calls y respeta el mismo contrato que
`GeminiDecider`: si la última observación es una tool draft con éxito, devuelve `final`.
Lo usan los tests del servicio y la demo del hito. No decide nada: el guion ya dice qué
tool llamar; lo que se prueba es todo lo demás (loop, registry, policy, base, servicio).

El decider heurístico para docker sin key de Gemini queda para la etapa 5.
"""
from __future__ import annotations

import json

from triage_agent.runtime.agent_loop import AgentDecision
from triage_agent.runtime.tools import ToolResult

ScriptStep = tuple[str, dict]


class ScriptedDecider:
    """Devuelve las tool calls del guion en orden; termina con la primera draft exitosa."""

    def __init__(self, steps: list[ScriptStep]):
        self._steps = list(steps)
        self._next = 0

    def __call__(self, user_message: str, observations: list[ToolResult]) -> AgentDecision:
        if observations and observations[-1].ok and observations[-1].metadata.get("terminal"):
            return AgentDecision(action="final", final_answer=observations[-1].content)
        if self._next >= len(self._steps):
            return AgentDecision(
                action="final",
                final_answer=json.dumps({"error": "guion_agotado"}, ensure_ascii=False),
            )
        name, arguments = self._steps[self._next]
        self._next += 1
        return AgentDecision(action="tool", tool_name=name, arguments=dict(arguments))


def propose_script(
    issue_number: int,
    *,
    search_query: str,
    labels: list[str],
    issue_type: str = "bug",
    comment: str | None = None,
    confidence: float = 0.9,
    rationale: str,
) -> list[ScriptStep]:
    """Guion del recorrido principal: leer, buscar duplicados, etiquetas, historial, proponer."""
    return [
        ("get_issue", {"issue_number": issue_number}),
        ("search_similar_issues", {"issue_number": issue_number, "query": search_query}),
        ("get_repo_labels", {}),
        ("recall_triage_history", {"query": search_query}),
        ("propose_triage", {
            "issue_number": issue_number, "issue_type": issue_type, "labels": labels,
            "comment": comment, "confidence": confidence, "rationale": rationale,
        }),
    ]


def complete_bug_script(issue_number: int) -> list[ScriptStep]:
    """Guion del hito: N08, la app web no guarda la nota si el título tiene emojis."""
    return propose_script(
        issue_number,
        search_query="guardar nota título emoji \"Error al guardar\"",
        labels=["bug", "area:ui", "severity:high"],
        rationale=(
            "Bug completo: pasos, esperado/observado, versión y entorno. Se pierde lo escrito "
            "(funcionalidad principal rota) → severity:high. Es la app web → area:ui. La "
            "ninguno de los candidatos de la búsqueda tiene el mismo síntoma."
        ),
    )
