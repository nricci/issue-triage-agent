"""Tools terminales del agente (`kind="draft"`): guardan una propuesta o un escalado y cierran el run.

Ninguna escribe en GitHub: dejan la decisión en la base para que la revise el maintainer
(regla 1). Llamar a una de ellas con éxito es el final del run (regla 2); si falla (por
ejemplo, una etiqueta que no existe), el error vuelve al modelo como observación para que
corrija y vuelva a intentar.

Las dos solo actúan sobre el triage en curso: la fila de `proposals` del issue en estado
`processing`. Si el modelo pasa otro número de issue, no encuentra esa fila y falla.
"""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from triage_agent.domain import IssueType, ProposalStatus, TriageProposal
from triage_agent.integrations.base import IssueNotFoundError, IssueTracker
from triage_agent.memory.repository import TriageRepository
from triage_agent.runtime.tools import Tool, ToolResult
from triage_agent.tools.read_tools import DEFAULT_TIMEOUT_S

EscalationReason = Literal["security", "ambiguous", "other"]

DUPLICATE_LABEL = "duplicate"
RUN_ENDS = "El run termina acá; decide el maintainer."


# --- Argumentos (contrato model-facing) ----------------------------------------------------

class ProposeTriageArgs(BaseModel):
    issue_number: int = Field(gt=0, description="Número del issue que se está triageando.")
    issue_type: IssueType = Field(description="Tipo de issue.")
    labels: list[str] = Field(
        min_length=1,
        description="Etiquetas a agregar. Solo nombres que devolvió get_repo_labels.",
    )
    comment: str | None = Field(
        default=None,
        description=(
            "Comentario público para el autor, en español, con la plantilla que corresponda; "
            "null si no hace falta comentar. No incluyas marcadores HTML: los agrega el sistema."
        ),
    )
    close: bool = Field(
        default=False,
        description="true solo para cerrar un duplicado claro (requiere duplicate_of).",
    )
    duplicate_of: int | None = Field(
        default=None, gt=0,
        description="Número del issue original si es duplicado. Tiene que existir: no lo inventes.",
    )
    confidence: float = Field(ge=0, le=1, description="Confianza en la propuesta, de 0 a 1.")
    rationale: str = Field(
        min_length=1,
        description="Justificación breve de cada decisión, para el maintainer.",
    )


class EscalateArgs(BaseModel):
    issue_number: int = Field(gt=0, description="Número del issue que se está triageando.")
    reason: EscalationReason = Field(
        description="security: vulnerabilidad o credenciales expuestas; ambiguous; other.",
    )
    rationale: str = Field(
        min_length=1,
        description="Por qué necesita revisión humana. No se publica: es solo para el maintainer.",
    )


# --- Helpers -------------------------------------------------------------------------------

def _error(message: str, error_type: str, **metadata) -> ToolResult:
    return ToolResult(ok=False, content=message, metadata={"error_type": error_type, **metadata})


def _processing_proposal_id(repo: TriageRepository, issue_number: int) -> int | None:
    record = repo.active_proposal(issue_number)
    if record is None or record.status != ProposalStatus.PROCESSING:
        return None
    return record.id


def _no_triage(issue_number: int) -> ToolResult:
    return _error(
        f"No hay un triage en curso para el issue #{issue_number}. "
        "Usá el número del issue que te pidieron triagear.",
        "no_active_triage", issue_number=issue_number,
    )


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(item.strip() for item in items if item.strip()))


class InvalidProposalError(ValueError):
    """La propuesta no cumple las reglas: etiqueta inexistente, duplicado inventado, etc.

    `propose_triage` la convierte en un error para el modelo; `service.edit()` la deja
    subir para que la API se la muestre al maintainer.
    """

    def __init__(self, message: str, error_type: str, **metadata):
        super().__init__(message)
        self.error_type = error_type
        self.metadata = metadata


def validate_proposal(tracker: IssueTracker, data: dict) -> TriageProposal:
    """Valida una propuesta contra el repo y el dominio; la usan el agente y el maintainer.

    - Regla 7: solo etiquetas que existen en el repo (se consulta en el momento).
    - Regla 7: `duplicate_of` tiene que ser un issue existente.
    - Dominio: cerrar solo con `duplicate_of`, no ser duplicado de sí mismo.
    """
    labels = _unique(data.get("labels", []))
    valid = {label.name for label in tracker.list_labels()}
    unknown = [name for name in labels if name not in valid]
    if unknown:
        raise InvalidProposalError(
            f"Etiquetas que no existen en el repo: {unknown}. Las válidas son: {sorted(valid)}.",
            "unknown_labels", unknown=unknown,
        )
    duplicate_of = data.get("duplicate_of")
    if duplicate_of is not None:
        try:
            tracker.get_issue(duplicate_of)
        except IssueNotFoundError:
            raise InvalidProposalError(
                f"El issue #{duplicate_of} no existe en el repo. No inventes números de issue.",
                "duplicate_not_found", duplicate_of=duplicate_of,
            ) from None
    try:
        proposal = TriageProposal(**{**data, "labels": labels})
    except ValidationError as exc:
        messages = "; ".join(error["msg"] for error in exc.errors(include_url=False))
        raise InvalidProposalError(f"Propuesta inválida: {messages}", "invalid_proposal") from None
    _check_duplicate_coherence(proposal)
    return proposal


def _check_duplicate_coherence(proposal: TriageProposal) -> None:
    """Un duplicado se propone completo o no se propone (hallazgo de las evals, etapa 6).

    En la corrida 2, Gemini marcó `duplicate_of` con un comentario que decía "cerramos" pero
    sin `close`, y cerró otro sin la etiqueta `duplicate`. La skill ya lo pedía; la regla se
    valida acá para que el error vuelva al modelo (y al maintainer, si edita) y se corrija.
    Ante la duda, la skill dice no marcar duplicado: mencionar el candidato y dejar abierto.
    """
    has_label = DUPLICATE_LABEL in proposal.labels
    problems = []
    if proposal.duplicate_of is not None and not has_label:
        problems.append(f"falta la etiqueta `{DUPLICATE_LABEL}`")
    if proposal.duplicate_of is not None and not proposal.close:
        problems.append("falta close=true")
    if has_label and proposal.duplicate_of is None:
        problems.append("la etiqueta `duplicate` requiere duplicate_of")
    if problems:
        raise InvalidProposalError(
            "Duplicado incompleto: " + "; ".join(problems) + ". Un duplicado claro lleva la "
            f"etiqueta `{DUPLICATE_LABEL}`, duplicate_of y close=true. Si no es un duplicado "
            "claro, no marques duplicate_of ni la etiqueta: mencioná el candidato y dejalo abierto.",
            "inconsistent_duplicate", problems=problems,
        )


# --- Tools ---------------------------------------------------------------------------------

def build_draft_tools(
    tracker: IssueTracker,
    repo: TriageRepository,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> list[Tool]:
    """Arma `propose_triage` y `escalate_to_maintainer` sobre las dependencias recibidas."""

    def propose_triage(args: dict) -> ToolResult:
        number = args["issue_number"]
        proposal_id = _processing_proposal_id(repo, number)
        if proposal_id is None:
            return _no_triage(number)

        try:
            proposal = validate_proposal(tracker, args)
        except InvalidProposalError as exc:
            return _error(str(exc), exc.error_type, **exc.metadata)

        if not repo.save_proposal(proposal_id, proposal):
            return _error(
                "La propuesta no se pudo guardar: el triage ya no está en curso.",
                "stale_triage", proposal_id=proposal_id,
            )
        return ToolResult(
            ok=True,
            content=json.dumps({
                "proposal_id": proposal_id,
                "status": ProposalStatus.PENDING_REVIEW,
                "mensaje": f"Propuesta guardada para revisión. {RUN_ENDS}",
            }, ensure_ascii=False),
            metadata={"proposal_id": proposal_id, "terminal": True},
        )

    def escalate_to_maintainer(args: dict) -> ToolResult:
        number = args["issue_number"]
        proposal_id = _processing_proposal_id(repo, number)
        if proposal_id is None:
            return _no_triage(number)
        if not repo.save_escalation(proposal_id, args["reason"], args["rationale"]):
            return _error(
                "El escalado no se pudo guardar: el triage ya no está en curso.",
                "stale_triage", proposal_id=proposal_id,
            )
        return ToolResult(
            ok=True,
            content=json.dumps({
                "proposal_id": proposal_id,
                "status": ProposalStatus.ESCALATED,
                "mensaje": f"Escalado al maintainer, sin acción pública. {RUN_ENDS}",
            }, ensure_ascii=False),
            metadata={"proposal_id": proposal_id, "terminal": True},
        )

    common = {"kind": "draft", "timeout_s": timeout_s}
    return [
        Tool(
            "propose_triage",
            "Guarda la propuesta de triage (tipo, etiquetas, comentario, cierre por duplicado) "
            "para que la revise el maintainer y termina el run. No escribe en GitHub.",
            fn=propose_triage, args_model=ProposeTriageArgs, **common,
        ),
        Tool(
            "escalate_to_maintainer",
            "Deriva el issue al maintainer sin ninguna acción pública y termina el run. "
            "Obligatorio para reportes de seguridad.",
            fn=escalate_to_maintainer, args_model=EscalateArgs, **common,
        ),
    ]
