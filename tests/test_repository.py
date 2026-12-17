"""Repositorio SQLite: esquema, transiciones compare-and-set, intentos e historial."""
import sqlite3

import pytest

from triage_agent.domain import ProposalStatus as S
from triage_agent.domain import Candidate, TriageCorrection, TriageProposal
from triage_agent.memory.db import connect
from triage_agent.memory.history import TriageHistory
from triage_agent.memory.repository import (
    ActiveProposalExistsError,
    InvalidTransitionError,
    TriageRepository,
)


@pytest.fixture
def proposal_id(repo, tracker, num) -> int:
    """Triage de N08 (#28) abierto y en `processing`, listo para recibir la propuesta."""
    repo.save_issue(tracker.get_issue(num["N08"]))
    pid = repo.create_proposal(num["N08"])
    assert repo.transition(pid, S.FETCHED, S.PROCESSING, run_id="run-test")
    return pid


def _proposal(issue_number: int, **overrides) -> TriageProposal:
    data = dict(
        issue_number=issue_number, issue_type="bug", labels=["bug", "area:ui"],
        comment=None, confidence=0.9, rationale="Bug completo con pasos y versión.",
    )
    return TriageProposal(**{**data, **overrides})


# --- Esquema ---------------------------------------------------------------------------

def test_connect_creates_the_four_tables(tmp_path):
    conn = connect(tmp_path / "sub" / "triage.sqlite")  # crea el directorio si falta
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"issues", "proposals", "triage_history", "apply_attempts"} <= tables


def test_connect_is_idempotent(tmp_path):
    path = tmp_path / "triage.sqlite"
    connect(path).close()
    connect(path).close()  # el esquema usa IF NOT EXISTS


def test_status_column_rejects_unknown_values(repo, tracker, num):
    repo.save_issue(tracker.get_issue(num["N08"]))
    pid = repo.create_proposal(num["N08"])
    with pytest.raises(sqlite3.IntegrityError):
        with repo._conn:
            repo._conn.execute("UPDATE proposals SET status = 'inventado' WHERE id = ?", (pid,))


def test_proposal_requires_a_saved_issue(repo):
    with pytest.raises(sqlite3.IntegrityError):  # foreign key a issues
        repo.create_proposal(999)


# --- Issues y creación de propuestas ----------------------------------------------------

def test_save_issue_is_an_upsert(repo, tracker, num):
    issue = tracker.get_issue(num["N08"])
    repo.save_issue(issue)
    repo.save_issue(issue.model_copy(update={"title": "Título editado"}))
    assert repo.get_issue_title(num["N08"]) == "Título editado"


def test_new_proposal_starts_fetched_and_empty(repo, tracker, num):
    repo.save_issue(tracker.get_issue(num["N08"]))
    pid = repo.create_proposal(num["N08"])
    record = repo.get_proposal(pid)
    assert record.status == S.FETCHED
    assert record.labels == [] and record.issue_type is None
    with pytest.raises(ValueError):
        record.to_proposal()  # todavía no hay contenido


def test_only_one_active_triage_per_issue(repo, proposal_id, num):
    with pytest.raises(ActiveProposalExistsError):
        repo.create_proposal(num["N08"])


def test_a_finished_triage_allows_a_new_one(repo, proposal_id, num):
    assert repo.transition(proposal_id, S.PROCESSING, S.FAILED, error="sin decisión")
    assert repo.create_proposal(num["N08"]) != proposal_id


def test_active_proposal(repo, proposal_id, num):
    assert repo.active_proposal(num["N08"]).id == proposal_id
    assert repo.active_proposal(num["N01"]) is None


# --- Transiciones compare-and-set -------------------------------------------------------

def test_transition_records_run_id_and_error(repo, proposal_id):
    assert repo.get_proposal(proposal_id).run_id == "run-test"
    assert repo.transition(proposal_id, S.PROCESSING, S.FAILED, error="timeout")
    record = repo.get_proposal(proposal_id)
    assert record.status == S.FAILED and record.error == "timeout"
    assert record.run_id == "run-test"  # COALESCE: no se pisa con NULL


def test_transition_not_allowed_by_the_state_machine_raises(repo, proposal_id):
    with pytest.raises(InvalidTransitionError):
        repo.transition(proposal_id, S.PROCESSING, S.APPLIED)


def test_transition_from_a_stale_status_returns_false(repo, proposal_id):
    # La fila está en processing: quien cree que está en fetched llegó tarde.
    assert repo.transition(proposal_id, S.FETCHED, S.PROCESSING) is False
    assert repo.get_proposal(proposal_id).status == S.PROCESSING


def test_two_approvals_only_one_wins(repo, proposal_id, num):
    """Doble clic en "aprobar": el segundo UPDATE no encuentra la fila en approved."""
    repo.save_proposal(proposal_id, _proposal(num["N08"]))
    assert repo.transition(proposal_id, S.PENDING_REVIEW, S.APPROVED)
    assert repo.transition(proposal_id, S.APPROVED, S.APPLYING) is True
    assert repo.transition(proposal_id, S.APPROVED, S.APPLYING) is False


def test_transition_on_unknown_id_returns_false(repo):
    assert repo.transition(12345, S.FETCHED, S.PROCESSING) is False


# --- Contenido de la propuesta y escalado -----------------------------------------------

def test_save_proposal_stores_content_and_moves_to_pending_review(repo, proposal_id, num):
    proposal = _proposal(num["N08"], comment="¡Gracias!", labels=["bug", "area:ui", "severity:high"])
    assert repo.save_proposal(proposal_id, proposal)
    record = repo.get_proposal(proposal_id)
    assert record.status == S.PENDING_REVIEW
    restored = record.to_proposal()
    assert restored.labels == ["bug", "area:ui", "severity:high"]
    assert restored.comment == "¡Gracias!" and restored.close is False
    assert restored.id == proposal_id
    assert repo.list_by_status(S.PENDING_REVIEW)[0].id == proposal_id


def test_save_proposal_keeps_duplicate_and_close(repo, tracker, num):
    repo.save_issue(tracker.get_issue(num["N01"]))
    pid = repo.create_proposal(num["N01"])
    repo.transition(pid, S.FETCHED, S.PROCESSING)
    repo.save_proposal(pid, _proposal(num["N01"], close=True, duplicate_of=num["E01"]))
    restored = repo.get_proposal(pid).to_proposal()
    assert restored.close is True and restored.duplicate_of == num["E01"]


def test_save_proposal_only_once(repo, proposal_id, num):
    assert repo.save_proposal(proposal_id, _proposal(num["N08"]))
    # Ya está en pending_review: un segundo propose no pisa lo que ve el maintainer.
    assert repo.save_proposal(proposal_id, _proposal(num["N08"], labels=["question"])) is False
    assert repo.get_proposal(proposal_id).labels == ["bug", "area:ui"]


def test_save_proposal_for_another_issue_is_rejected(repo, proposal_id, num):
    assert repo.save_proposal(proposal_id, _proposal(num["N01"])) is False
    assert repo.get_proposal(proposal_id).status == S.PROCESSING


def test_save_escalation(repo, proposal_id):
    assert repo.save_escalation(proposal_id, "security", "Token expuesto en logs.")
    record = repo.get_proposal(proposal_id)
    assert record.status == S.ESCALATED
    assert record.escalation_reason == "security"
    assert record.comment is None  # nunca hay comentario público


# --- Intentos de escritura --------------------------------------------------------------

def test_apply_attempts(repo, proposal_id):
    first = repo.start_apply_attempt(proposal_id)
    assert repo.list_apply_attempts(proposal_id)[0].ok is None  # en curso
    repo.finish_apply_attempt(first, ok=False, error="502")
    second = repo.start_apply_attempt(proposal_id)
    repo.finish_apply_attempt(second, ok=True)
    attempts = repo.list_apply_attempts(proposal_id)
    assert [(a.ok, a.error) for a in attempts] == [(False, "502"), (True, None)]


# --- TriageHistory ----------------------------------------------------------------------

def test_repository_fulfils_triage_history(repo):
    assert isinstance(repo, TriageHistory)


def test_history_search_matches_in_memory_behaviour(repo, history):
    for correction in history._corrections:
        repo.record(correction)
    query = "La búsqueda de la CLI no encuentra palabras"
    assert repo.search(query) == history.search(query)
    assert repo.search(query)[0].issue_number == 4
    assert repo.search("zzz xyz") == []


def test_history_survives_reconnection(tmp_path):
    path = tmp_path / "triage.sqlite"
    first = TriageRepository(connect(path))
    first.record(TriageCorrection(
        issue_number=4, issue_title="search no encuentra tildes",
        proposed_labels=["bug"], final_labels=["bug", "severity:medium"], note="Va medium.",
    ))
    second = TriageRepository(connect(path))
    assert second.search("search tildes")[0].final_labels == ["bug", "severity:medium"]


def test_old_database_gets_the_new_columns(tmp_path):
    """Una base creada antes de la etapa 4 (sin `review_note` ni `candidates`) se migra al abrirla."""
    import sqlite3
    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE proposals (id INTEGER PRIMARY KEY, issue_number INTEGER, status TEXT)")
    old.commit()
    old.close()
    conn = connect(path)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(proposals)")}
    assert {"review_note", "candidates"} <= columns
    conn.close()


# --- Datos para la bandeja -------------------------------------------------------------

def test_proposal_comes_with_the_issue_snapshot(repo, proposal_id, tracker, num):
    record = repo.get_proposal(proposal_id)
    issue = tracker.get_issue(num["N08"])
    assert record.issue_title == issue.title and record.issue_body == issue.body
    assert repo.list_by_status(S.PROCESSING)[0].issue_title == issue.title
    assert record.candidates == []


def test_save_candidates_does_not_change_the_status(repo, proposal_id):
    candidates = [Candidate(number=12, title="Sync falla con 429", state="open", labels=["bug"])]
    repo.save_candidates(proposal_id, candidates)
    record = repo.get_proposal(proposal_id)
    assert record.candidates == candidates
    assert record.status == S.PROCESSING
