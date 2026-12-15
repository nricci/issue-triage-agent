"""Contrato con el gestor de issues: lo cumplen `FakeIssueTracker` y `GitHubIssueTracker`.

Las tools, el servicio y `apply_triage` dependen solo de este contrato, así que los tests
y las evals corren contra el fake sin red, y el modo real cambia una sola pieza.
"""
from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from triage_agent.domain import Candidate, Issue, Label
from triage_agent.runtime.tools import RetryableToolError

CloseReason = Literal["completed", "not_planned", "duplicate"]


class TrackerError(RuntimeError):
    """Error del gestor de issues que no conviene reintentar (permisos, datos inválidos)."""


class IssueNotFoundError(TrackerError):
    """El número de issue no existe en el repo."""

    def __init__(self, number: int):
        super().__init__(f"El issue #{number} no existe en el repo.")
        self.number = number


class TrackerTransientError(RetryableToolError):
    """Fallo transitorio (límite de uso, 5xx, timeout de red).

    Hereda de `RetryableToolError` para que el `ToolRegistry` del curso lo reintente en
    las tools que declaran `retries`. `apply_triage` no tiene retries: su reintento lo
    decide el maintainer y pasa por la verificación del marcador.
    """


@runtime_checkable
class IssueTracker(Protocol):
    """Operaciones mínimas sobre un repo de issues."""

    # --- Lectura (tools del agente y servicio) -------------------------------------

    def get_issue(self, number: int) -> Issue:
        """Issue completo con sus comentarios. Lanza `IssueNotFoundError` si no existe."""
        ...

    def search_issues(self, query: str, limit: int = 10) -> list[Candidate]:
        """Busca issues (abiertos y cerrados) con la sintaxis de la Search API de GitHub.

        Igual que GitHub: las palabras sueltas se combinan con AND, se acepta `OR` entre
        términos y los resultados pueden incluir al propio issue que se está triageando
        (filtrarlo es responsabilidad de quien llama).
        """
        ...

    def list_labels(self) -> list[Label]:
        """Etiquetas existentes en el repo."""
        ...

    def list_open_issues(self) -> list[Issue]:
        """Issues abiertos; el servicio elige cuáles son nuevos (sin triage)."""
        ...

    # --- Escritura (solo `apply_triage`, después de la aprobación) -----------------

    def add_labels(self, number: int, labels: list[str]) -> None:
        """Agrega etiquetas sin quitar las que ya tiene (idempotente)."""
        ...

    def add_comment(self, number: int, body: str) -> None:
        """Publica un comentario. NO es idempotente: verificar el marcador antes."""
        ...

    def close_issue(self, number: int, reason: CloseReason) -> None:
        """Cierra el issue con el motivo indicado (idempotente)."""
        ...
