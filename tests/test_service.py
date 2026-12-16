"""Servicio: traer issues, correr el agente (decider guionado) y aprobar. HITL y "nunca sin aprobación"."""
import pytest

from triage_agent.agent.fake_decider import ScriptedDecider, complete_bug_script
from triage_agent.domain import ProposalStatus as S
from triage_agent.integrations.base import TrackerTransientError
from triage_agent.runtime.traces import JsonlTraceStore
from triage_agent.service import StateConflictError, TriageService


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
