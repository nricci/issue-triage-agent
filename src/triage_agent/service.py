"""Servicio de triage: la única puerta a los estados de una propuesta y a las escrituras.

La UI y la API (etapa 5) llaman a estos métodos; nunca a tools ni al `IssueTracker`.

- `fetch_issues`: trae los issues nuevos y abre un triage `fetched` por cada uno.
- `process_issue`: corre el agente (`fetched` → `processing` → `pending_review` /
  `escalated` / `failed`). El agente corre con `agent_context()`: no ve `apply_triage`.
- `approve`: el clic del maintainer. Pasa a `approved` y aplica con `_apply`, el único
  lugar que crea un `ExecutionContext` con `allow_external_writes=True` (regla 1) y corre
  `apply_triage` (`approved` → `applying` → `applied` / `apply_failed`).
- `edit`: aprobar con cambios. Valida igual que `propose_triage`, guarda la versión
  editada, deja la corrección en `triage_history` y aplica como `approve`.
- `reject`: `pending_review` → `rejected`, sin escribir en el tracker; la nota del
  maintainer también va a `triage_history`.
- `retry_apply`: reintento manual desde `apply_failed` (`apply_failed` → `applying`).
  Vuelve a correr `apply_triage` entero: etiquetas y cierre son idempotentes y el
  comentario se saltea si su marcador ya está en el issue.

Cada cambio de estado es compare-and-set: si otro proceso ya movió la propuesta, el
servicio lanza `StateConflictError` en vez de seguir.

"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from triage_agent.agent.prompt import SystemPrompt, build_system_prompt, build_user_message
from triage_agent.domain import Candidate, Label, TriageCorrection
from triage_agent.domain import ProposalStatus as S
from triage_agent.integrations.base import IssueTracker
from triage_agent.memory.repository import ProposalRecord, TriageRepository
from triage_agent.runtime.agent_loop import AgentDecision, run_basic_agent, sanitize_for_trace
from triage_agent.runtime.tools import ExecutionContext, ToolCall, ToolResult
from triage_agent.runtime.traces import JsonlTraceStore
from triage_agent.settings import Settings
from triage_agent.tools.draft_tools import validate_proposal
from triage_agent.tools.registry import agent_context, build_policy, build_registry

DecideNext = Callable[[str, list[ToolResult]], AgentDecision]
# Recibe el texto del prompt de sistema y las declaraciones visibles para el agente, y
# devuelve un decider nuevo para un run (GeminiDecider o ScriptedDecider).
DeciderFactory = Callable[[str, list[dict]], DecideNext]


class StateConflictError(RuntimeError):
    """La propuesta no estaba en el estado esperado (otro proceso la movió, o no existe)."""


# Campos de la propuesta que el maintainer puede cambiar al editar. La confianza y la
# justificación son del agente: quedan como estaban, para comparar después.
EDITABLE_FIELDS = frozenset({"issue_type", "labels", "comment", "close", "duplicate_of"})


@dataclass
class FetchedIssue:
    issue_number: int
    proposal_id: int
    title: str


@dataclass
class ProcessResult:
    proposal_id: int
    issue_number: int
    run_id: str
    status: S
    stop_reason: str
    tools: list[str] = field(default_factory=list)
    error: str | None = None
    stats: dict[str, Any] | None = None


@dataclass
class ApplyResult:
    proposal_id: int
    status: S
    done: list[str] = field(default_factory=list)
    error: str | None = None
    skipped: list[str] = field(default_factory=list)  # p. ej. el comentario ya estaba


class TriageService:
    def __init__(
        self,
        tracker: IssueTracker,
        repo: TriageRepository,
        decider_factory: DeciderFactory,
        *,
        settings: Settings | None = None,
        traces: JsonlTraceStore | None = None,
        system_prompt: SystemPrompt | None = None,
    ):
        self._tracker = tracker
        self._repo = repo
        self._decider_factory = decider_factory
        self._settings = settings or Settings()
        self._traces = traces
        self._prompt = system_prompt or build_system_prompt()
        self._registry = build_registry(tracker, repo)
        self._policy = build_policy()

    # --- Lectura para la bandeja -------------------------------------------------------

    def get_proposal(self, proposal_id: int) -> ProposalRecord | None:
        return self._repo.get_proposal(proposal_id)

    def list_proposals(self, status: S) -> list[ProposalRecord]:
        return self._repo.list_by_status(status)

    def repo_labels(self) -> list[Label]:
        """Etiquetas del repo, para que el maintainer edite eligiendo solo las que existen (regla 7)."""
        return self._tracker.list_labels()

    # --- Traer issues ------------------------------------------------------------------

    def fetch_issues(self) -> list[FetchedIssue]:
        """Abre un triage por cada issue nuevo: abierto, sin etiquetas y sin triage previo.

        Un triage previo que terminó en `failed` no cuenta: el issue se vuelve a traer.
        Los que el maintainer ya decidió (aplicados, rechazados, escalados) no.
        """
        fetched = []
        for issue in self._tracker.list_open_issues():
            if issue.labels:
                continue
            previous = self._repo.proposals_for_issue(issue.number)
            if any(p.status != S.FAILED for p in previous):
                continue
            self._repo.save_issue(issue)
            proposal_id = self._repo.create_proposal(issue.number)
            fetched.append(FetchedIssue(issue.number, proposal_id, issue.title))
        return fetched

    # --- Correr el agente --------------------------------------------------------------

    def process_issue(self, proposal_id: int) -> ProcessResult:
        record = self._require(proposal_id)
        run_id = f"triage-{record.issue_number}-{uuid.uuid4().hex[:8]}"
        if not self._repo.transition(proposal_id, S.FETCHED, S.PROCESSING, run_id=run_id):
            raise StateConflictError(f"La propuesta {proposal_id} no está en fetched.")

        context = agent_context(run_id)
        declarations = self._registry.function_declarations(context=context, policy=self._policy)
        decide = self._decider_factory(self._prompt.text, declarations)
        self._trace(run_id, record.issue_number, "run_start", {
            "proposal_id": proposal_id,
            "skill": f"{self._prompt.skill_name}@{self._prompt.skill_version}",
            "tools": [d["name"] for d in declarations],
        })

        try:
            result = run_basic_agent(
                build_user_message(record.issue_number),
                self._registry,
                decide,
                max_steps=self._settings.agent_max_steps,
                max_seconds=self._settings.agent_max_seconds,
                context=context,
                policy=self._policy,
                max_tool_calls=self._settings.agent_max_tool_calls,
            )
        except Exception as exc:  # noqa: BLE001 - p. ej. un error de la API de Gemini
            error = f"{type(exc).__name__}: {exc}"
            self._repo.transition(proposal_id, S.PROCESSING, S.FAILED, error=error)
            self._trace(run_id, record.issue_number, "run_error", {"error": error})
            return ProcessResult(proposal_id, record.issue_number, run_id, S.FAILED,
                                 "exception", error=error, stats=_stats(decide))

        for event in result["trace"]:
            self._trace(run_id, record.issue_number, event["event"], event)
        self._repo.save_candidates(proposal_id, _seen_candidates(result["trace"]))

        # Si el agente no terminó en una tool draft, el triage sigue en processing.
        status = self._repo.get_proposal(proposal_id).status
        error = None
        if status == S.PROCESSING:
            error = f"El agente terminó sin proponer ni escalar ({result['stop_reason']}): {result['answer']}"
            self._repo.transition(proposal_id, S.PROCESSING, S.FAILED, error=error)
            status = S.FAILED

        tools = [e["tool"] for e in result["trace"] if e["event"] == "observation"]
        self._trace(run_id, record.issue_number, "run_end", {
            "status": status, "stop_reason": result["stop_reason"], "tools": tools,
            "stats": _stats(decide),
        })
        return ProcessResult(proposal_id, record.issue_number, run_id, status,
                             result["stop_reason"], tools, error, _stats(decide))

    # --- Revisión del maintainer -----------------------------------------------------

    def approve(self, proposal_id: int, *, maintainer: str = "maintainer") -> ApplyResult:
        """Aprueba la propuesta tal como está y la aplica en el tracker."""
        record = self._require(proposal_id)
        if not self._repo.transition(proposal_id, S.PENDING_REVIEW, S.APPROVED):
            raise StateConflictError(
                f"La propuesta {proposal_id} está en {record.status}, no en pending_review.")
        return self._apply(proposal_id, record.issue_number, maintainer)

    def edit(
        self, proposal_id: int, changes: dict[str, Any], note: str, *,
        maintainer: str = "maintainer",
    ) -> ApplyResult:
        """Aprueba con cambios: valida, guarda la corrección en el historial y aplica.

        `changes` tiene solo los campos que cambian (de `EDITABLE_FIELDS`). La nota es
        obligatoria: es el porqué de la corrección que después ve el agente (regla 6).
        Lanza `ValueError` si los cambios no son válidos (`InvalidProposalError` si fallan
        las reglas del repo) y `StateConflictError` si la propuesta ya no está en revisión.
        """
        note = _required_note(note)
        unknown = set(changes) - EDITABLE_FIELDS
        if unknown:
            raise ValueError(f"Campos no editables: {sorted(unknown)}. "
                             f"Se puede cambiar: {sorted(EDITABLE_FIELDS)}.")
        changes = dict(changes)
        if "comment" in changes and not (changes["comment"] or "").strip():
            changes["comment"] = None  # borrar el comentario = no comentar
        record = self._require(proposal_id)
        if record.status != S.PENDING_REVIEW:
            raise StateConflictError(
                f"La propuesta {proposal_id} está en {record.status}, no en pending_review.")
        original = record.to_proposal()
        if all(getattr(original, key) == value for key, value in changes.items()):
            raise ValueError("No hay cambios respecto de la propuesta: usá approve.")

        edited = validate_proposal(self._tracker, {**original.model_dump(), **changes})
        if not self._repo.save_edit(proposal_id, edited, note):
            raise StateConflictError(f"Otro proceso ya revisó la propuesta {proposal_id}.")
        self._record_correction(record, edited.labels, note)
        self._trace(f"review-{proposal_id}", record.issue_number, "edit", {
            "proposal_id": proposal_id, "maintainer": maintainer, "changes": changes, "note": note,
        })
        return self._apply(proposal_id, record.issue_number, maintainer)

    def reject(self, proposal_id: int, note: str, *, maintainer: str = "maintainer") -> ProposalRecord:
        """Rechaza la propuesta: no se escribe nada en el tracker.

        La nota va a `triage_history` con etiquetas finales vacías: el agente ve que el
        maintainer descartó esa propuesta y por qué. El issue no se vuelve a traer.
        """
        note = _required_note(note)
        record = self._require(proposal_id)
        if not self._repo.transition(proposal_id, S.PENDING_REVIEW, S.REJECTED, review_note=note):
            raise StateConflictError(
                f"La propuesta {proposal_id} está en {record.status}, no en pending_review.")
        self._record_correction(record, [], note)
        self._trace(f"review-{proposal_id}", record.issue_number, "reject", {
            "proposal_id": proposal_id, "maintainer": maintainer, "note": note,
        })
        return self._repo.get_proposal(proposal_id)

    # --- Aplicar -----------------------------------------------------------------------

    def retry_apply(self, proposal_id: int, *, maintainer: str = "maintainer") -> ApplyResult:
        """Reintenta una aplicación que falló. Sin reintentos automáticos: lo pide el maintainer.

        El compare-and-set `apply_failed` → `applying` garantiza que dos clics en
        "reintentar" no escriban dos veces: el segundo recibe `StateConflictError`.
        """
        record = self._require(proposal_id)
        if record.status != S.APPLY_FAILED:
            raise StateConflictError(
                f"La propuesta {proposal_id} está en {record.status}, no en apply_failed.")
        return self._apply(proposal_id, record.issue_number, maintainer, from_status=S.APPLY_FAILED)

    def _apply(
        self, proposal_id: int, issue_number: int, maintainer: str, *,
        from_status: S = S.APPROVED,
    ) -> ApplyResult:
        """`approved`/`apply_failed` → `applying` → `applied`/`apply_failed`, con un intento registrado."""
        if not self._repo.transition(proposal_id, from_status, S.APPLYING):
            raise StateConflictError(f"Otro proceso ya está aplicando la propuesta {proposal_id}.")

        attempt_id = self._repo.start_apply_attempt(proposal_id)
        # Único lugar del sistema con escrituras externas habilitadas (regla 1).
        context = ExecutionContext(
            user_id=maintainer,
            role="admin",
            allow_external_writes=True,
            run_id=f"apply-{proposal_id}-{attempt_id}",
        )
        result = self._registry.run(
            ToolCall(tool_name="apply_triage", arguments={"proposal_id": proposal_id}),
            context=context,
            policy=self._policy,
        )
        done = list(result.metadata.get("done", []))
        skipped = list(result.metadata.get("skipped", []))
        error = None if result.ok else result.content
        self._repo.finish_apply_attempt(attempt_id, ok=result.ok, error=error)
        target = S.APPLIED if result.ok else S.APPLY_FAILED
        self._repo.transition(proposal_id, S.APPLYING, target, error=error, clear_error=result.ok)
        self._trace(context.run_id, issue_number, "apply", {
            "proposal_id": proposal_id, "maintainer": maintainer,
            "result": sanitize_for_trace(result.model_dump()),
        })
        return ApplyResult(proposal_id, target, done, error, skipped)

    def _record_correction(self, record: ProposalRecord, final_labels: list[str], note: str) -> None:
        title = self._repo.get_issue_title(record.issue_number) or f"Issue #{record.issue_number}"
        self._repo.record(TriageCorrection(
            issue_number=record.issue_number, issue_title=title,
            proposed_labels=record.labels, final_labels=final_labels, note=note,
        ))

    # --- Helpers -----------------------------------------------------------------------

    def _require(self, proposal_id: int) -> ProposalRecord:
        record = self._repo.get_proposal(proposal_id)
        if record is None:
            raise StateConflictError(f"La propuesta {proposal_id} no existe.")
        return record

    def _trace(self, run_id: str, issue_number: int, event: str, payload: dict) -> None:
        if self._traces is not None:
            self._traces.append(run_id=run_id, session_id=f"issue-{issue_number}",
                                event=event, payload=payload)


def _seen_candidates(trace: list[dict]) -> list[Candidate]:
    """Los posibles duplicados que devolvió `search_similar_issues` en el run, sin repetir.

    Salen de las observaciones del propio run (no de releer el tracker): la bandeja muestra
    exactamente lo que el agente tuvo a la vista al decidir.
    """
    seen: dict[int, Candidate] = {}
    for event in trace:
        if event["event"] != "observation" or event["tool"] != "search_similar_issues":
            continue
        observation = event["observation"]
        if not observation["ok"]:
            continue
        for item in json.loads(observation["content"]).get("candidates", []):
            candidate = Candidate.model_validate(item)
            seen.setdefault(candidate.number, candidate)
    return list(seen.values())


def _required_note(note: str) -> str:
    note = (note or "").strip()
    if not note:
        raise ValueError("La nota del maintainer es obligatoria: explica la corrección.")
    return note


def _stats(decide: DecideNext) -> dict[str, Any] | None:
    stats = getattr(decide, "stats", None)
    return vars(stats) if stats is not None else None
