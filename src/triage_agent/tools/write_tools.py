"""Tool de escritura `apply_triage` (`kind="write"`): aplica en el tracker una propuesta aprobada.

Nunca es visible para el agente (regla 1): la Policy del curso solo muestra tools `write`
con `allow_external_writes=True`, y además esta tool exige rol `admin`. El único que arma
ese contexto es `service.approve()`, después del clic del maintainer.

Reparto de responsabilidades:
- `service.py` hace las transiciones (`approved` → `applying` → `applied`/`apply_failed`)
  y registra los intentos en `apply_attempts`.
- `apply_triage` solo escribe, y solo si la propuesta ya está en `applying` (es decir,
  si el servicio ganó el compare-and-set). El contenido sale de la base, no de los
  argumentos: el único argumento es el id de la propuesta.

Idempotencia (regla 3): `idempotent=False` y sin `retries` automáticos. Cada comentario
lleva el marcador oculto `<!-- triage-agent:proposal=<id> -->` y, antes de comentar, se
busca ese marcador en los comentarios del issue: si ya está (un intento anterior comentó
aunque después falló, o la respuesta se perdió por un timeout), no se comenta de nuevo.
Agregar etiquetas y cerrar son idempotentes en el tracker, así que un reintento
(`service.retry_apply`) vuelve a correr todo y solo el comentario necesita el chequeo.
"""
from __future__ import annotations

import json
from pydantic import BaseModel, Field

from triage_agent.domain import ProposalStatus
from triage_agent.integrations.base import IssueTracker
from triage_agent.memory.repository import TriageRepository
from triage_agent.runtime.tools import Tool, ToolResult

PROPOSAL_MARKER = "<!-- triage-agent:proposal={id} -->"

# Hasta tres requests (etiquetas, comentario, cierre) de 20 s cada una. Un timeout del
# runtime no detiene el thread, así que conviene que corte antes el cliente HTTP.
WRITE_TIMEOUT_S = 70.0


def proposal_marker(proposal_id: int) -> str:
    return PROPOSAL_MARKER.format(id=proposal_id)


def comment_with_marker(comment: str, proposal_id: int) -> str:
    """Comentario tal como se publica: el texto aprobado y el marcador oculto al final."""
    return f"{comment.rstrip()}\n\n{proposal_marker(proposal_id)}"


class ApplyTriageArgs(BaseModel):
    proposal_id: int = Field(gt=0, description="Id de la propuesta aprobada.")


def build_write_tools(
    tracker: IssueTracker,
    repo: TriageRepository,
    *,
    timeout_s: float = WRITE_TIMEOUT_S,
) -> list[Tool]:
    """Arma `apply_triage` sobre las dependencias recibidas."""

    def apply_triage(args: dict) -> ToolResult:
        proposal_id = args["proposal_id"]
        record = repo.get_proposal(proposal_id)
        if record is None:
            return ToolResult(
                ok=False, content=f"La propuesta {proposal_id} no existe.",
                metadata={"error_type": "not_found", "proposal_id": proposal_id},
            )
        if record.status != ProposalStatus.APPLYING:
            return ToolResult(
                ok=False,
                content=f"La propuesta {proposal_id} está en {record.status}, no en applying.",
                metadata={"error_type": "wrong_status", "status": record.status},
            )

        proposal = record.to_proposal()
        number = proposal.issue_number
        done: list[str] = []
        skipped: list[str] = []
        step = ""
        try:
            if proposal.labels:
                step = "add_labels"
                tracker.add_labels(number, proposal.labels)
                done.append(step)
            if proposal.comment:
                step = "check_marker"
                marker = proposal_marker(proposal_id)
                comments = tracker.get_issue(number).comments
                if any(marker in comment.body for comment in comments):
                    skipped.append("add_comment")  # ya comentado en un intento anterior
                else:
                    step = "add_comment"
                    tracker.add_comment(number, comment_with_marker(proposal.comment, proposal_id))
                    done.append(step)
            if proposal.close:
                step = "close_issue"
                tracker.close_issue(number, "duplicate")
                done.append(step)
        except Exception as exc:  # noqa: BLE001 - el servicio decide qué hacer con el fallo
            # Se captura acá (y no en el registry) para informar qué pasos sí se hicieron.
            # Es informativo: un timeout puede haber escrito igual, por eso el reintento
            # no confía en `done` y vuelve a verificar el marcador.
            return ToolResult(
                ok=False,
                content=f"Falló {step} en el issue #{number}: {exc}",
                metadata={
                    "error_type": type(exc).__name__, "failed_step": step,
                    "done": done, "skipped": skipped, "proposal_id": proposal_id,
                },
            )

        return ToolResult(
            ok=True,
            content=json.dumps(
                {"proposal_id": proposal_id, "issue_number": number, "done": done,
                 "skipped": skipped},
                ensure_ascii=False,
            ),
            metadata={"proposal_id": proposal_id, "done": done, "skipped": skipped},
        )

    return [
        Tool(
            "apply_triage",
            "Aplica en el tracker una propuesta aprobada por el maintainer: etiquetas, "
            "comentario con marcador oculto y cierre si es duplicado.",
            kind="write",
            fn=apply_triage,
            args_model=ApplyTriageArgs,
            timeout_s=timeout_s,
            retries=0,
            idempotent=False,
            visible_roles={"admin"},
        ),
    ]
