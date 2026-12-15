"""Arma el `ToolRegistry` completo, la `ToolPolicy` y el contexto de ejecución del agente.

El registry tiene las 8 tools (5 read, 2 draft, 1 write). Qué ve y qué puede ejecutar
cada quien lo decide la Policy del curso según el `ExecutionContext`:

- El agente corre con `agent_context()`: rol `support_agent`, drafts habilitados y sin
  escrituras externas → ve solo `read` y `draft` (regla 1).
- El contexto con `allow_external_writes=True` lo crea únicamente `service.approve()`,
  después del clic del maintainer. A propósito no hay una función para armarlo acá.
"""
from __future__ import annotations

from triage_agent.integrations.base import IssueTracker
from triage_agent.memory.history import TriageHistory
from triage_agent.memory.repository import TriageRepository
from triage_agent.runtime.tools import ExecutionContext, ToolPolicy, ToolRegistry
from triage_agent.tools.draft_tools import build_draft_tools
from triage_agent.tools.read_tools import build_read_tools
from triage_agent.tools.write_tools import build_write_tools

AGENT_USER_ID = "triage-agent"
# Kinds que el agente tiene que ver; un test verifica que la Policy dé exactamente esto.
AGENT_KINDS = frozenset({"read", "draft"})


def build_registry(
    tracker: IssueTracker,
    repo: TriageRepository,
    history: TriageHistory | None = None,
) -> ToolRegistry:
    """Registra todas las tools sobre las dependencias recibidas.

    `history` es, por defecto, el propio repositorio (cumple `TriageHistory`); los tests
    pueden pasar un `InMemoryTriageHistory`.
    """
    registry = ToolRegistry()
    tools = [
        *build_read_tools(tracker, history if history is not None else repo),
        *build_draft_tools(tracker, repo),
        *build_write_tools(tracker, repo),
    ]
    for tool in tools:
        registry.register(tool)
    return registry


def build_policy() -> ToolPolicy:
    """La Policy del curso, sin cambios: mínimo privilegio por rol y flags del contexto."""
    return ToolPolicy()


def agent_context(run_id: str) -> ExecutionContext:
    """Contexto del agente: puede leer y proponer, nunca escribir en el tracker."""
    return ExecutionContext(
        user_id=AGENT_USER_ID,
        role="support_agent",
        allow_drafts=True,
        allow_external_writes=False,
        run_id=run_id,
    )
