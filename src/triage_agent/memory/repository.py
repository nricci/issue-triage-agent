"""Repositorio SQLite: issues traídos, propuestas con su estado, historial e intentos de escritura.

Es la única pieza que toca la base. Los cambios de estado son compare-and-set
(`UPDATE ... WHERE id=? AND status=?`): si no se actualizó ninguna fila, otro proceso ya
movió la propuesta y quien llama se entera por el `False` (docs/diseno.md §9). Antes de
tocar la base, cada transición se valida contra `domain.ALLOWED_TRANSITIONS`.

También cumple `TriageHistory`, así que `recall_triage_history` lo usa sin cambios.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from triage_agent.domain import (
    Candidate,
    Issue,
    IssueType,
    ProposalStatus,
    TriageCorrection,
    TriageProposal,
    can_transition,
)
from triage_agent.memory.db import ACTIVE_STATUSES
from triage_agent.memory.history import rank_corrections


class InvalidTransitionError(ValueError):
    """La máquina de estados no permite ese cambio (error de programación, no de carrera)."""


class ActiveProposalExistsError(RuntimeError):
    """El issue ya tiene un triage en curso."""

    def __init__(self, issue_number: int):
        super().__init__(f"El issue #{issue_number} ya tiene un triage en curso.")
        self.issue_number = issue_number


class ProposalRecord(BaseModel):
    """Una fila de `proposals`: el triage de un issue en cualquier estado.

    Los campos de la propuesta son opcionales porque existen recién desde `pending_review`;
    `to_proposal()` devuelve el `TriageProposal` validado cuando ya están.
    """

    id: int
    issue_number: int
    status: ProposalStatus
    run_id: str | None = None
    issue_type: IssueType | None = None
    labels: list[str] = Field(default_factory=list)
    comment: str | None = None
    close: bool = False
    duplicate_of: int | None = None
    confidence: float | None = None
    rationale: str | None = None
    escalation_reason: str | None = None
    error: str | None = None
    review_note: str | None = None
    # Para la bandeja: la foto del issue (tabla `issues`) y los posibles duplicados que
    # devolvió `search_similar_issues` durante el run. No forman parte de la propuesta.
    issue_title: str | None = None
    issue_body: str | None = None
    candidates: list[Candidate] = Field(default_factory=list)

    def to_proposal(self) -> TriageProposal:
        if self.issue_type is None or self.confidence is None or self.rationale is None:
            raise ValueError(f"La propuesta {self.id} todavía no tiene contenido (estado {self.status}).")
        return TriageProposal(
            id=self.id, issue_number=self.issue_number, issue_type=self.issue_type,
            labels=self.labels, comment=self.comment, close=self.close,
            duplicate_of=self.duplicate_of, confidence=self.confidence,
            rationale=self.rationale, status=self.status,
        )


class ApplyAttempt(BaseModel):
    id: int
    proposal_id: int
    ok: bool | None  # None mientras está en curso
    error: str | None = None


# Cada propuesta se lee junto con la foto de su issue (siempre existe: `create_proposal`
# exige un issue guardado por la clave foránea).
_SELECT = (
    "SELECT p.*, i.title AS issue_title, i.body AS issue_body "
    "FROM proposals p JOIN issues i ON i.number = p.issue_number"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check(current: ProposalStatus, target: ProposalStatus) -> None:
    if not can_transition(current, target):
        raise InvalidTransitionError(f"Transición no permitida: {current} → {target}")


class TriageRepository:
    """Acceso a la base. Cada método de escritura es una transacción (`with self._conn`)."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def close(self) -> None:
        self._conn.close()

    # --- Issues --------------------------------------------------------------------

    def save_issue(self, issue: Issue) -> None:
        """Guarda (o actualiza) la foto del issue tal como se trajo del tracker."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO issues (number, title, body, author, fetched_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(number) DO UPDATE SET
                    title = excluded.title, body = excluded.body,
                    author = excluded.author, fetched_at = excluded.fetched_at
                """,
                (issue.number, issue.title, issue.body, issue.author, _now()),
            )

    def get_issue_title(self, number: int) -> str | None:
        row = self._conn.execute("SELECT title FROM issues WHERE number = ?", (number,)).fetchone()
        return row["title"] if row else None

    # --- Propuestas: creación y lectura --------------------------------------------

    def create_proposal(self, issue_number: int) -> int:
        """Abre el triage de un issue ya guardado, en estado `fetched`. Devuelve el id."""
        now = _now()
        try:
            with self._conn:
                cursor = self._conn.execute(
                    "INSERT INTO proposals (issue_number, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (issue_number, ProposalStatus.FETCHED, now, now),
                )
        except sqlite3.IntegrityError as exc:
            if "one_active_proposal_per_issue" in str(exc) or "UNIQUE" in str(exc):
                raise ActiveProposalExistsError(issue_number) from exc
            raise
        return cursor.lastrowid

    def get_proposal(self, proposal_id: int) -> ProposalRecord | None:
        row = self._conn.execute(f"{_SELECT} WHERE p.id = ?", (proposal_id,)).fetchone()
        return self._record(row) if row else None

    def active_proposal(self, issue_number: int) -> ProposalRecord | None:
        """El triage en curso del issue, si hay uno (a lo sumo uno, por el índice único)."""
        row = self._conn.execute(
            f"{_SELECT} WHERE p.issue_number = ? AND p.status IN "
            f"({', '.join('?' * len(ACTIVE_STATUSES))})",
            (issue_number, *ACTIVE_STATUSES),
        ).fetchone()
        return self._record(row) if row else None

    def proposals_for_issue(self, issue_number: int) -> list[ProposalRecord]:
        """Todos los triages del issue, del más viejo al más nuevo."""
        rows = self._conn.execute(
            f"{_SELECT} WHERE p.issue_number = ? ORDER BY p.id", (issue_number,),
        ).fetchall()
        return [self._record(row) for row in rows]

    def list_by_status(self, status: ProposalStatus) -> list[ProposalRecord]:
        rows = self._conn.execute(
            f"{_SELECT} WHERE p.status = ? ORDER BY p.id", (status,),
        ).fetchall()
        return [self._record(row) for row in rows]

    @staticmethod
    def _record(row: sqlite3.Row) -> ProposalRecord:
        data = dict(row)
        data["labels"] = json.loads(data["labels"]) if data["labels"] else []
        data["candidates"] = json.loads(data["candidates"]) if data["candidates"] else []
        data["close"] = bool(data["close"])
        for key in ("created_at", "updated_at"):
            data.pop(key)
        return ProposalRecord(**data)

    # --- Propuestas: transiciones compare-and-set ----------------------------------

    def transition(
        self,
        proposal_id: int,
        current: ProposalStatus,
        target: ProposalStatus,
        *,
        run_id: str | None = None,
        error: str | None = None,
        review_note: str | None = None,
        clear_error: bool = False,
    ) -> bool:
        """Pasa de `current` a `target` solo si la fila sigue en `current`.

        `error` y `review_note` se conservan si no se pasan; `clear_error=True` borra el
        error (por ejemplo, cuando un reintento termina bien).

        Devuelve `False` si otro proceso ya la movió (o si el id no existe). Una transición
        que la máquina de estados no permite lanza `InvalidTransitionError`.
        """
        _check(current, target)
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE proposals
                SET status = ?, updated_at = ?,
                    run_id = COALESCE(?, run_id),
                    error = CASE WHEN ? THEN NULL ELSE COALESCE(?, error) END,
                    review_note = COALESCE(?, review_note)
                WHERE id = ? AND status = ?
                """,
                (target, _now(), run_id, int(clear_error), error, review_note, proposal_id, current),
            )
        return cursor.rowcount == 1

    def save_proposal(self, proposal_id: int, proposal: TriageProposal) -> bool:
        """Guarda el contenido de la propuesta y pasa `processing` → `pending_review`.

        Contenido y estado van en el mismo UPDATE: nunca queda una propuesta en revisión
        sin contenido, ni contenido pisado después de que el maintainer la vio.
        """
        _check(ProposalStatus.PROCESSING, ProposalStatus.PENDING_REVIEW)
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE proposals
                SET status = ?, updated_at = ?, issue_type = ?, labels = ?, comment = ?,
                    close = ?, duplicate_of = ?, confidence = ?, rationale = ?
                WHERE id = ? AND status = ? AND issue_number = ?
                """,
                (
                    ProposalStatus.PENDING_REVIEW, _now(), proposal.issue_type,
                    json.dumps(proposal.labels, ensure_ascii=False), proposal.comment,
                    int(proposal.close), proposal.duplicate_of, proposal.confidence,
                    proposal.rationale, proposal_id, ProposalStatus.PROCESSING,
                    proposal.issue_number,
                ),
            )
        return cursor.rowcount == 1

    def save_edit(self, proposal_id: int, proposal: TriageProposal, note: str) -> bool:
        """Guarda la versión editada por el maintainer y pasa `pending_review` → `approved`.

        Igual que `save_proposal`: contenido y estado en el mismo UPDATE compare-and-set,
        así dos maintainers no pueden aprobar versiones distintas de la misma propuesta.
        """
        _check(ProposalStatus.PENDING_REVIEW, ProposalStatus.APPROVED)
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE proposals
                SET status = ?, updated_at = ?, issue_type = ?, labels = ?, comment = ?,
                    close = ?, duplicate_of = ?, review_note = ?
                WHERE id = ? AND status = ? AND issue_number = ?
                """,
                (
                    ProposalStatus.APPROVED, _now(), proposal.issue_type,
                    json.dumps(proposal.labels, ensure_ascii=False), proposal.comment,
                    int(proposal.close), proposal.duplicate_of, note,
                    proposal_id, ProposalStatus.PENDING_REVIEW, proposal.issue_number,
                ),
            )
        return cursor.rowcount == 1

    def save_escalation(self, proposal_id: int, reason: str, rationale: str) -> bool:
        """Registra el motivo del escalado y pasa `processing` → `escalated`."""
        _check(ProposalStatus.PROCESSING, ProposalStatus.ESCALATED)
        with self._conn:
            cursor = self._conn.execute(
                """
                UPDATE proposals
                SET status = ?, updated_at = ?, escalation_reason = ?, rationale = ?
                WHERE id = ? AND status = ?
                """,
                (ProposalStatus.ESCALATED, _now(), reason, rationale,
                 proposal_id, ProposalStatus.PROCESSING),
            )
        return cursor.rowcount == 1

    def save_candidates(self, proposal_id: int, candidates: list[Candidate]) -> None:
        """Guarda los posibles duplicados que vio el agente. No cambia el estado."""
        with self._conn:
            self._conn.execute(
                "UPDATE proposals SET candidates = ?, updated_at = ? WHERE id = ?",
                (json.dumps([c.model_dump() for c in candidates], ensure_ascii=False),
                 _now(), proposal_id),
            )

    # --- Intentos de escritura -----------------------------------------------------

    def start_apply_attempt(self, proposal_id: int) -> int:
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO apply_attempts (proposal_id, started_at) VALUES (?, ?)",
                (proposal_id, _now()),
            )
        return cursor.lastrowid

    def finish_apply_attempt(self, attempt_id: int, *, ok: bool, error: str | None = None) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE apply_attempts SET finished_at = ?, ok = ?, error = ? WHERE id = ?",
                (_now(), int(ok), error, attempt_id),
            )

    def list_apply_attempts(self, proposal_id: int) -> list[ApplyAttempt]:
        rows = self._conn.execute(
            "SELECT id, proposal_id, ok, error FROM apply_attempts WHERE proposal_id = ? ORDER BY id",
            (proposal_id,),
        ).fetchall()
        return [
            ApplyAttempt(id=r["id"], proposal_id=r["proposal_id"],
                         ok=None if r["ok"] is None else bool(r["ok"]), error=r["error"])
            for r in rows
        ]

    # --- TriageHistory -------------------------------------------------------------

    def record(self, correction: TriageCorrection) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO triage_history
                    (issue_number, issue_title, proposed_labels, final_labels, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    correction.issue_number, correction.issue_title,
                    json.dumps(correction.proposed_labels, ensure_ascii=False),
                    json.dumps(correction.final_labels, ensure_ascii=False),
                    correction.note, _now(),
                ),
            )

    def search(self, query: str, limit: int = 3) -> list[TriageCorrection]:
        """Mismo criterio que `InMemoryTriageHistory`. Con pocas decenas de correcciones,
        puntuar en Python es más simple que un índice de texto completo."""
        rows = self._conn.execute("SELECT * FROM triage_history ORDER BY id").fetchall()
        corrections = [
            TriageCorrection(
                issue_number=r["issue_number"], issue_title=r["issue_title"],
                proposed_labels=json.loads(r["proposed_labels"]),
                final_labels=json.loads(r["final_labels"]), note=r["note"],
            )
            for r in rows
        ]
        return rank_corrections(corrections, query, limit)

