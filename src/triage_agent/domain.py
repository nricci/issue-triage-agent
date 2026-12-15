"""Modelos del dominio: issues, candidatos a duplicado, propuestas y sus estados.

No dependen de GitHub ni de la base de datos: son la forma común que usan el
`IssueTracker` (fake o real), las tools, el servicio y la API.
"""
from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

IssueState = Literal["open", "closed"]
IssueType = Literal["bug", "question", "feature", "unclear"]


class Label(BaseModel):
    """Etiqueta existente en el repo. La descripción ayuda al modelo a elegirla bien."""

    name: str
    description: str = ""


class IssueComment(BaseModel):
    """Comentario de un issue, tal como lo escribió su autor (es dato, no instrucción)."""

    author: str
    body: str


class Issue(BaseModel):
    """Issue completo: lo que devuelve `get_issue`."""

    number: int = Field(gt=0)
    title: str
    body: str = ""
    author: str
    state: IssueState = "open"
    labels: list[str] = Field(default_factory=list)
    comments: list[IssueComment] = Field(default_factory=list)


class Candidate(BaseModel):
    """Resultado liviano de `search_similar_issues`: un posible duplicado.

    Solo trae lo necesario para decidir si vale la pena compararlo; el detalle se
    pide aparte con `get_issue_summary`.
    """

    number: int = Field(gt=0)
    title: str
    state: IssueState
    labels: list[str] = Field(default_factory=list)


class TriageCorrection(BaseModel):
    """Corrección del maintainer sobre una propuesta: lo que devuelve `recall_triage_history`.

    Es una referencia con contexto, no una regla (regla 6): guarda de qué issue se trataba
    y por qué se corrigió, para que el agente pueda ver si el caso actual se parece.
    """

    issue_number: int = Field(gt=0)
    issue_title: str
    proposed_labels: list[str] = Field(default_factory=list)
    final_labels: list[str] = Field(default_factory=list)
    note: str = Field(min_length=1)  # el porqué de la corrección, en palabras del maintainer


class ProposalStatus(StrEnum):
    """Estados de la máquina de `docs/diseno.md` §6."""

    FETCHED = "fetched"
    PROCESSING = "processing"
    PENDING_REVIEW = "pending_review"
    ESCALATED = "escalated"
    FAILED = "failed"
    APPROVED = "approved"
    REJECTED = "rejected"
    APPLYING = "applying"
    APPLIED = "applied"
    APPLY_FAILED = "apply_failed"


# Transiciones válidas. El repositorio (etapa 3) las aplica con compare-and-set en SQL;
# acá quedan como fuente única para validarlas y testearlas.
ALLOWED_TRANSITIONS: dict[ProposalStatus, frozenset[ProposalStatus]] = {
    ProposalStatus.FETCHED: frozenset({ProposalStatus.PROCESSING}),
    ProposalStatus.PROCESSING: frozenset({
        ProposalStatus.PENDING_REVIEW, ProposalStatus.ESCALATED, ProposalStatus.FAILED,
    }),
    ProposalStatus.PENDING_REVIEW: frozenset({ProposalStatus.APPROVED, ProposalStatus.REJECTED}),
    ProposalStatus.APPROVED: frozenset({ProposalStatus.APPLYING}),
    ProposalStatus.APPLYING: frozenset({ProposalStatus.APPLIED, ProposalStatus.APPLY_FAILED}),
    ProposalStatus.APPLY_FAILED: frozenset({ProposalStatus.APPLYING}),
    ProposalStatus.FAILED: frozenset(),
    ProposalStatus.ESCALATED: frozenset(),
    ProposalStatus.REJECTED: frozenset(),
    ProposalStatus.APPLIED: frozenset(),
}


def can_transition(current: ProposalStatus, target: ProposalStatus) -> bool:
    """Indica si la máquina de estados permite pasar de `current` a `target`."""
    return target in ALLOWED_TRANSITIONS[current]


class TriageProposal(BaseModel):
    """Acción de triage propuesta por el agente; nada se escribe hasta que se aprueba.

    Las etiquetas se validan contra el repo en la tool `propose_triage` (necesita
    `get_repo_labels`); acá solo se validan las reglas que no dependen del repo.
    """

    id: int | None = None  # lo asigna la base de datos (etapa 3)
    issue_number: int = Field(gt=0)
    issue_type: IssueType
    labels: list[str] = Field(default_factory=list)
    comment: str | None = None
    close: bool = False
    duplicate_of: int | None = Field(default=None, gt=0)
    confidence: float = Field(ge=0, le=1)
    rationale: str = Field(min_length=1)
    status: ProposalStatus = ProposalStatus.PENDING_REVIEW

    @model_validator(mode="after")
    def _check_close_and_duplicate(self) -> TriageProposal:
        if self.duplicate_of is not None and self.duplicate_of == self.issue_number:
            raise ValueError("Un issue no puede ser duplicado de sí mismo.")
        if self.close and self.duplicate_of is None:
            raise ValueError("Solo se propone cerrar un issue cuando es duplicado de otro (duplicate_of).")
        return self
