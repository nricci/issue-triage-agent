"""Servicio: traer issues, correr el agente (decider guionado), aprobar, editar y rechazar. HITL y "nunca sin aprobación"."""
import pytest

from triage_agent.agent.fake_decider import ScriptedDecider, complete_bug_script, script_for
from triage_agent.domain import ProposalStatus as S
from triage_agent.integrations.base import TrackerTransientError
from triage_agent.runtime.traces import JsonlTraceStore
from triage_agent.service import StateConflictError, TriageService
from triage_agent.tools.draft_tools import InvalidProposalError
from triage_agent.tools.write_tools import proposal_marker


class ScriptQueue:
    """Decider factory para tests: cada run toma el próximo guion y registra lo que recibió."""

    def __init__(self, *scripts):
        self.scripts = list(scripts)
        self.declarations: list[list[str]] = []
        self.prompts: list[str] = []

    def __call__(self, system_prompt, declarations):
        self.prompts.append(system_prompt)
        self.declarations.append([d["name"] for d in declarations])
        script = self.scripts.pop(0)
        return script if callable(script) else ScriptedDecider(script)


@pytest.fixture
def traces(tmp_path):
    return JsonlTraceStore(tmp_path / "traces.jsonl")


def make_service(tracker, repo, traces, *scripts):
    factory = ScriptQueue(*scripts)
    return TriageService(tracker, repo, factory, traces=traces), factory


def _proposal_for(fetched, number):
    return next(f.proposal_id for f in fetched if f.issue_number == number)


ESCALATE = lambda n: [  # noqa: E731
    ("get_issue", {"issue_number": n}),
    ("escalate_to_maintainer", {"issue_number": n, "reason": "security",
                                "rationale": "Token en texto plano en el log."}),
]


# --- fetch_issues -------------------------------------------------------------------------

def test_fetch_opens_a_triage_for_each_new_issue(tracker, repo, traces, num):
    service, _ = make_service(tracker, repo, traces)
    fetched = service.fetch_issues()
    assert [f.issue_number for f in fetched] == [num[f"N{i:02d}"] for i in range(1, 11)]
    assert all(repo.get_proposal(f.proposal_id).status == S.FETCHED for f in fetched)


def test_fetch_twice_does_not_duplicate(tracker, repo, traces):
    service, _ = make_service(tracker, repo, traces)
    service.fetch_issues()
    assert service.fetch_issues() == []


def test_failed_triage_is_fetched_again(tracker, repo, traces, num):
    service, _ = make_service(tracker, repo, traces, [])  # guion vacío → failed
    pid = _proposal_for(service.fetch_issues(), num["N08"])
    assert service.process_issue(pid).status == S.FAILED
    again = service.fetch_issues()
    assert [f.issue_number for f in again] == [num["N08"]]


# --- process_issue ------------------------------------------------------------------------

def test_process_complete_bug_ends_in_pending_review(tracker, repo, traces, num):
    n = num["N08"]
    service, factory = make_service(tracker, repo, traces, complete_bug_script(n))
    pid = _proposal_for(service.fetch_issues(), n)

    result = service.process_issue(pid)

    assert result.status == S.PENDING_REVIEW and result.stop_reason == "final_answer"
    assert result.tools == ["get_issue", "search_similar_issues", "get_repo_labels",
                            "recall_triage_history", "propose_triage"]
    assert repo.get_proposal(pid).to_proposal().labels == ["bug", "area:ui", "severity:high"]
    assert tracker.writes == []  # sin aprobación no se escribe nada


def test_agent_gets_the_prompt_and_never_the_write_tool(tracker, repo, traces, num):
    n = num["N08"]
    service, factory = make_service(tracker, repo, traces, complete_bug_script(n))
    service.process_issue(_proposal_for(service.fetch_issues(), n))
    assert "apply_triage" not in factory.declarations[0]
    assert "propose_triage" in factory.declarations[0]
    assert "# Skill: issue-triage" in factory.prompts[0]


def test_process_writes_the_run_to_the_trace(tracker, repo, traces, num):
    n = num["N08"]
    service, _ = make_service(tracker, repo, traces, complete_bug_script(n))
    result = service.process_issue(_proposal_for(service.fetch_issues(), n))
    events = [e for e in traces.read_all() if e["run_id"] == result.run_id]
    kinds = [e["event"] for e in events]
    assert kinds[0] == "run_start" and kinds[-1] == "run_end"
    assert kinds.count("observation") == 5
    assert events[-1]["payload"]["status"] == "pending_review"
    assert repo.get_proposal(result.proposal_id).run_id == result.run_id


def test_process_escalation(tracker, repo, traces, num):
    n = num["N05"]
    service, _ = make_service(tracker, repo, traces, ESCALATE(n))
    result = service.process_issue(_proposal_for(service.fetch_issues(), n))
    assert result.status == S.ESCALATED
    assert tracker.writes == []


def test_run_without_a_draft_ends_failed(tracker, repo, traces, num):
    n = num["N08"]
    service, _ = make_service(tracker, repo, traces, [("get_issue", {"issue_number": n})])
    pid = _proposal_for(service.fetch_issues(), n)
    result = service.process_issue(pid)
    assert result.status == S.FAILED and "sin proponer ni escalar" in result.error
    assert repo.get_proposal(pid).error == result.error


def test_decider_exception_ends_failed(tracker, repo, traces, num):
    def broken(user_message, observations):
        raise RuntimeError("503 del modelo")

    n = num["N08"]
    service, _ = make_service(tracker, repo, traces, broken)
    pid = _proposal_for(service.fetch_issues(), n)
    result = service.process_issue(pid)
    assert result.status == S.FAILED and "503" in result.error
    assert repo.get_proposal(pid).status == S.FAILED


def test_process_twice_is_a_conflict(tracker, repo, traces, num):
    n = num["N08"]
    service, _ = make_service(tracker, repo, traces, complete_bug_script(n), complete_bug_script(n))
    pid = _proposal_for(service.fetch_issues(), n)
    service.process_issue(pid)
    with pytest.raises(StateConflictError):
        service.process_issue(pid)


# --- approve ------------------------------------------------------------------------------

@pytest.fixture
def pending(tracker, repo, traces, num):
    """Servicio con #28 propuesto y esperando al maintainer."""
    n = num["N08"]
    service, _ = make_service(tracker, repo, traces, complete_bug_script(n))
    pid = _proposal_for(service.fetch_issues(), n)
    service.process_issue(pid)
    return service, pid


def test_approve_applies_and_ends_applied(pending, repo, tracker, num):
    service, pid = pending
    result = service.approve(pid)
    assert result.status == S.APPLIED and result.done == ["add_labels"]
    assert tracker.writes == [("add_labels", num["N08"], ["bug", "area:ui", "severity:high"])]
    assert tracker.get_issue(num["N08"]).labels == ["bug", "area:ui", "severity:high"]
    attempts = repo.list_apply_attempts(pid)
    assert [(a.ok, a.error) for a in attempts] == [(True, None)]


def test_approve_twice_writes_once(pending, tracker):
    service, pid = pending
    service.approve(pid)
    with pytest.raises(StateConflictError):
        service.approve(pid)
    assert len(tracker.writes) == 1


def test_cannot_approve_an_escalation(tracker, repo, traces, num):
    n = num["N05"]
    service, _ = make_service(tracker, repo, traces, ESCALATE(n))
    pid = _proposal_for(service.fetch_issues(), n)
    service.process_issue(pid)
    with pytest.raises(StateConflictError):
        service.approve(pid)
    assert tracker.writes == []


def test_cannot_approve_before_the_agent_runs(tracker, repo, traces, num):
    service, _ = make_service(tracker, repo, traces)
    pid = _proposal_for(service.fetch_issues(), num["N08"])
    with pytest.raises(StateConflictError):
        service.approve(pid)
    assert repo.get_proposal(pid).status == S.FETCHED


def test_apply_failure_ends_apply_failed_with_the_attempt(pending, repo, tracker):
    service, pid = pending
    tracker.fail_next("add_labels", TrackerTransientError("502 Bad Gateway"))
    result = service.approve(pid)
    assert result.status == S.APPLY_FAILED and "502" in result.error
    assert repo.get_proposal(pid).status == S.APPLY_FAILED
    assert [a.ok for a in repo.list_apply_attempts(pid)] == [False]
    assert tracker.writes == []


def test_approve_is_traced(pending, traces):
    service, pid = pending
    service.approve(pid, maintainer="nico")
    apply_events = [e for e in traces.read_all() if e["event"] == "apply"]
    assert apply_events[0]["payload"]["maintainer"] == "nico"
    assert apply_events[0]["run_id"].startswith(f"apply-{pid}-")


# --- edit (aprobar con cambios) -------------------------------------------------------------

def test_edit_applies_the_edited_version_and_records_the_correction(pending, repo, tracker, num):
    service, pid = pending
    n = num["N08"]
    result = service.edit(pid, {"labels": ["bug", "area:ui", "severity:critical"]},
                          "Se pierde lo escrito: pérdida de datos, va critical.")

    assert result.status == S.APPLIED
    assert tracker.writes == [("add_labels", n, ["bug", "area:ui", "severity:critical"])]
    record = repo.get_proposal(pid)
    assert record.labels == ["bug", "area:ui", "severity:critical"]
    assert record.review_note.startswith("Se pierde lo escrito")
    assert record.confidence == 0.9  # lo del agente queda como estaba

    [correction] = repo.search("guardar nota emojis")
    assert correction.issue_number == n
    assert correction.proposed_labels == ["bug", "area:ui", "severity:high"]
    assert correction.final_labels == ["bug", "area:ui", "severity:critical"]


def test_edit_can_add_a_comment_that_gets_the_marker(pending, tracker, num):
    service, pid = pending
    service.edit(pid, {"comment": "Gracias, lo estamos mirando."}, "Conviene avisarle al autor.")
    [comment] = tracker.get_issue(num["N08"]).comments
    assert comment.body.startswith("Gracias") and comment.body.endswith(proposal_marker(pid))


@pytest.mark.parametrize("changes, error_type", [
    ({"labels": ["bug", "prioridad-alta"]}, "unknown_labels"),
    ({"duplicate_of": 9999, "close": True}, "duplicate_not_found"),
    ({"close": True}, "invalid_proposal"),
    ({"duplicate_of": 1, "close": True}, "inconsistent_duplicate"),  # falta la etiqueta
])
def test_edit_is_validated_like_propose_triage(pending, repo, tracker, changes, error_type):
    service, pid = pending
    with pytest.raises(InvalidProposalError) as exc:
        service.edit(pid, changes, "nota")
    assert exc.value.error_type == error_type
    assert repo.get_proposal(pid).status == S.PENDING_REVIEW  # sigue en la bandeja
    assert tracker.writes == [] and repo.search("emojis") == []


@pytest.mark.parametrize("changes, note, message", [
    ({"labels": ["bug"]}, "  ", "nota"),
    ({"confidence": 1.0}, "nota", "no editables"),
    ({"labels": ["bug", "area:ui", "severity:high"]}, "nota", "No hay cambios"),
])
def test_edit_rejects_bad_requests(pending, repo, changes, note, message):
    service, pid = pending
    with pytest.raises(ValueError, match=message):
        service.edit(pid, changes, note)
    assert repo.get_proposal(pid).status == S.PENDING_REVIEW


def test_edit_after_approve_is_a_conflict(pending, tracker):
    service, pid = pending
    service.approve(pid)
    with pytest.raises(StateConflictError):
        service.edit(pid, {"labels": ["bug"]}, "tarde")
    assert len(tracker.writes) == 1


def test_edit_loses_the_race_against_another_review(pending, repo, tracker):
    """Si otro proceso aprueba entre la lectura y el guardado, edit no pisa nada."""
    service, pid = pending
    real_save = repo.save_edit

    def approve_first(*args):
        repo.transition(pid, S.PENDING_REVIEW, S.APPROVED)
        return real_save(*args)

    repo.save_edit = approve_first
    with pytest.raises(StateConflictError):
        service.edit(pid, {"labels": ["bug"]}, "nota")
    assert repo.get_proposal(pid).labels == ["bug", "area:ui", "severity:high"]
    assert repo.search("emojis") == [] and tracker.writes == []


# --- reject --------------------------------------------------------------------------------

def test_reject_writes_nothing_and_records_the_note(pending, repo, tracker, num):
    service, pid = pending
    record = service.reject(pid, "Es un problema del navegador del usuario, no de pocketlog.")

    assert record.status == S.REJECTED and record.review_note.startswith("Es un problema")
    assert tracker.writes == []
    [correction] = repo.search("guardar nota emojis")
    assert correction.final_labels == [] and correction.proposed_labels == ["bug", "area:ui", "severity:high"]
    assert num["N08"] not in [f.issue_number for f in service.fetch_issues()]  # no se vuelve a traer


def test_reject_requires_a_note_and_a_pending_proposal(pending, repo):
    service, pid = pending
    with pytest.raises(ValueError, match="nota"):
        service.reject(pid, "")
    assert repo.get_proposal(pid).status == S.PENDING_REVIEW
    service.approve(pid)
    with pytest.raises(StateConflictError):
        service.reject(pid, "tarde")
    assert repo.search("emojis") == []


def test_edit_and_reject_are_traced(tracker, repo, traces, num):
    n1, n2 = num["N08"], num["N09"]
    service, _ = make_service(tracker, repo, traces, complete_bug_script(n1), script_for("N09", num))
    fetched = service.fetch_issues()
    p1, p2 = _proposal_for(fetched, n1), _proposal_for(fetched, n2)
    service.process_issue(p1)
    service.process_issue(p2)
    service.edit(p1, {"labels": ["bug", "area:ui"]}, "sin severidad", maintainer="nico")
    service.reject(p2, "ya está en el roadmap", maintainer="nico")
    events = {e["event"]: e for e in traces.read_all() if e["event"] in {"edit", "reject"}}
    assert events["edit"]["payload"]["changes"] == {"labels": ["bug", "area:ui"]}
    assert events["reject"]["payload"]["note"] == "ya está en el roadmap"


# --- retry_apply (idempotencia de la escritura) ---------------------------------------------

@pytest.fixture
def duplicate_pending(tracker, repo, traces, num):
    """N01 propuesto como duplicado de E01: etiquetas + comentario + cierre."""
    service, _ = make_service(tracker, repo, traces, script_for("N01", num))
    pid = _proposal_for(service.fetch_issues(), num["N01"])
    service.process_issue(pid)
    return service, pid


def _comments_with_marker(tracker, number, pid):
    return [c for c in tracker.get_issue(number).comments if proposal_marker(pid) in c.body]


def test_retry_after_failing_post_comment_does_not_duplicate_it(duplicate_pending, repo, tracker, num):
    """Falla el cierre, después de comentar: el reintento no vuelve a comentar."""
    service, pid = duplicate_pending
    n = num["N01"]
    tracker.fail_next("close_issue", TrackerTransientError("502 Bad Gateway"))

    first = service.approve(pid)
    assert first.status == S.APPLY_FAILED and first.done == ["add_labels", "add_comment"]
    assert tracker.get_issue(n).state == "open"

    second = service.retry_apply(pid)
    assert second.status == S.APPLIED
    assert second.skipped == ["add_comment"] and "close_issue" in second.done
    assert len(_comments_with_marker(tracker, n, pid)) == 1
    assert tracker.get_issue(n).state == "closed"
    assert tracker.get_issue(n).labels.count("duplicate") == 1  # etiquetas idempotentes
    assert [a.ok for a in repo.list_apply_attempts(pid)] == [False, True]
    assert repo.get_proposal(pid).error is None  # el reintento OK limpia el error


def test_retry_after_a_timeout_that_did_write(duplicate_pending, tracker, num, monkeypatch):
    """El caso que justifica el marcador: GitHub publicó el comentario pero la respuesta
    no llegó (timeout). `done` dice que no se comentó; el marcador dice que sí."""
    service, pid = duplicate_pending
    n = num["N01"]
    real_add_comment = tracker.add_comment

    def writes_then_times_out(number, body):
        real_add_comment(number, body)
        raise TrackerTransientError("timeout leyendo la respuesta")

    monkeypatch.setattr(tracker, "add_comment", writes_then_times_out)
    first = service.approve(pid)
    assert first.status == S.APPLY_FAILED and first.done == ["add_labels"]

    monkeypatch.setattr(tracker, "add_comment", real_add_comment)
    assert service.retry_apply(pid).status == S.APPLIED
    assert len(_comments_with_marker(tracker, n, pid)) == 1


def test_double_retry_writes_once(duplicate_pending, tracker, num):
    service, pid = duplicate_pending
    tracker.fail_next("add_labels", TrackerTransientError("502"))
    service.approve(pid)
    assert tracker.writes == []

    service.retry_apply(pid)
    writes_after_first_retry = list(tracker.writes)
    with pytest.raises(StateConflictError):
        service.retry_apply(pid)
    assert tracker.writes == writes_after_first_retry
    assert len(_comments_with_marker(tracker, num["N01"], pid)) == 1


def test_concurrent_retries_only_one_wins(duplicate_pending, repo, tracker):
    """Dos procesos leen `apply_failed` a la vez: el compare-and-set deja pasar a uno solo."""
    service, pid = duplicate_pending
    tracker.fail_next("add_labels", TrackerTransientError("502"))
    service.approve(pid)
    assert repo.transition(pid, S.APPLY_FAILED, S.APPLYING)  # el otro proceso ganó
    with pytest.raises(StateConflictError):
        service._apply(pid, repo.get_proposal(pid).issue_number, "nico", from_status=S.APPLY_FAILED)
    assert tracker.writes == []


def test_retry_can_fail_again_and_be_retried(duplicate_pending, repo, tracker):
    service, pid = duplicate_pending
    tracker.fail_next("add_labels", TrackerTransientError("502"))
    tracker.fail_next("add_labels", TrackerTransientError("503"))
    service.approve(pid)
    assert service.retry_apply(pid).status == S.APPLY_FAILED
    assert service.retry_apply(pid).status == S.APPLIED
    assert [a.ok for a in repo.list_apply_attempts(pid)] == [False, False, True]


@pytest.mark.parametrize("stage", ["pending_review", "applied"])
def test_retry_only_from_apply_failed(pending, tracker, stage):
    service, pid = pending
    if stage == "applied":
        service.approve(pid)
    writes = list(tracker.writes)
    with pytest.raises(StateConflictError):
        service.retry_apply(pid)
    assert tracker.writes == writes


# --- Datos para la bandeja -------------------------------------------------------------

def test_process_keeps_the_candidates_the_agent_saw(tracker, repo, traces, num):
    """N10: la búsqueda trae a E12 entre los candidatos y la propuesta lo guarda para la bandeja."""
    service, _ = make_service(tracker, repo, traces, script_for("N10", num))
    pid = _proposal_for(service.fetch_issues(), num["N10"])
    service.process_issue(pid)
    record = service.get_proposal(pid)
    numbers = [c.number for c in record.candidates]
    assert num["E12"] in numbers and num["N10"] not in numbers
    assert len(numbers) == len(set(numbers))
    assert record.issue_title == tracker.get_issue(num["N10"]).title


def test_run_without_search_has_no_candidates(tracker, repo, traces, num):
    """N05 escala sin buscar duplicados: la lista queda vacía, no en NULL."""
    service, _ = make_service(tracker, repo, traces, script_for("N05", num))
    pid = _proposal_for(service.fetch_issues(), num["N05"])
    assert service.process_issue(pid).status == S.ESCALATED
    assert service.get_proposal(pid).candidates == []
