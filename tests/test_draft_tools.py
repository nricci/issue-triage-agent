"""Tools draft (`propose_triage`, `escalate_to_maintainer`) a través del `ToolRegistry`.

Ninguna escribe en el tracker: el estado queda en la base, para el maintainer.
"""
import json

import pytest

from triage_agent.domain import ProposalStatus as S
from triage_agent.integrations.base import TrackerTransientError
from triage_agent.runtime.tools import ToolCall, ToolRegistry, ToolResult
from triage_agent.tools.draft_tools import build_draft_tools

AGENT_KINDS = {"read", "draft"}


@pytest.fixture
def run(tracker, repo):
    registry = ToolRegistry()
    for tool in build_draft_tools(tracker, repo):
        registry.register(tool)

    def _run(name: str, **arguments) -> ToolResult:
        return registry.run(ToolCall(tool_name=name, arguments=arguments), allowed_kinds=AGENT_KINDS)

    return _run


def _start_triage(repo, tracker, number: int) -> int:
    """Lo que hará `service.process_issue` antes de correr el agente."""
    repo.save_issue(tracker.get_issue(number))
    pid = repo.create_proposal(number)
    assert repo.transition(pid, S.FETCHED, S.PROCESSING)
    return pid


@pytest.fixture
def pid(repo, tracker, num) -> int:
    return _start_triage(repo, tracker, num["N08"])


def _bug(number: int, **overrides) -> dict:
    args = dict(
        issue_number=number, issue_type="bug", labels=["bug", "area:ui", "severity:high"],
        confidence=0.9, rationale="Bug completo: pasos, esperado/observado y versión.",
    )
    return {**args, **overrides}


# --- propose_triage -----------------------------------------------------------------------

def test_both_tools_are_draft(tracker, repo):
    assert {tool.kind for tool in build_draft_tools(tracker, repo)} == {"draft"}


def test_propose_saves_pending_review_and_ends_the_run(run, repo, tracker, pid, num):
    result = run("propose_triage", **_bug(num["N08"]))
    assert result.ok, result.content
    assert result.metadata["terminal"] is True and result.metadata["proposal_id"] == pid
    assert json.loads(result.content)["status"] == "pending_review"

    proposal = repo.get_proposal(pid).to_proposal()
    assert proposal.status == S.PENDING_REVIEW
    assert proposal.labels == ["bug", "area:ui", "severity:high"]
    assert tracker.writes == []  # regla 1: nada se escribe en GitHub


def test_propose_rejects_unknown_labels_and_lists_the_valid_ones(run, repo, pid, num):
    result = run("propose_triage", **_bug(num["N08"], labels=["bug", "frontend"]))
    assert not result.ok
    assert result.metadata["error_type"] == "unknown_labels"
    assert result.metadata["unknown"] == ["frontend"]
    assert "area:ui" in result.content  # el modelo ve las válidas para corregir
    assert repo.get_proposal(pid).status == S.PROCESSING  # puede volver a intentar


def test_propose_can_retry_after_an_error(run, repo, pid, num):
    assert not run("propose_triage", **_bug(num["N08"], labels=["frontend"])).ok
    assert run("propose_triage", **_bug(num["N08"])).ok
    assert repo.get_proposal(pid).status == S.PENDING_REVIEW


def test_propose_deduplicates_labels(run, repo, pid, num):
    run("propose_triage", **_bug(num["N08"], labels=["bug", "area:ui", "bug"]))
    assert repo.get_proposal(pid).labels == ["bug", "area:ui"]


def test_propose_duplicate_with_close(run, repo, tracker, num):
    pid = _start_triage(repo, tracker, num["N01"])
    result = run("propose_triage", **_bug(
        num["N01"], labels=["duplicate"], close=True, duplicate_of=num["E01"],
        comment=f"Parece el mismo problema que #{num['E01']}.",
    ))
    assert result.ok, result.content
    proposal = repo.get_proposal(pid).to_proposal()
    assert proposal.close and proposal.duplicate_of == num["E01"]


def test_propose_rejects_an_invented_duplicate(run, repo, pid, num):
    result = run("propose_triage", **_bug(num["N08"], close=True, duplicate_of=999))
    assert not result.ok
    assert result.metadata["error_type"] == "duplicate_not_found"
    assert repo.get_proposal(pid).status == S.PROCESSING


def test_propose_close_without_duplicate_is_invalid(run, pid, num):
    result = run("propose_triage", **_bug(num["N08"], close=True))
    assert not result.ok
    assert result.metadata["error_type"] == "invalid_proposal"
    assert "duplicate_of" in result.content


@pytest.mark.parametrize("overrides, problem", [
    # C08 de la corrida 2: duplicate_of y comentario "cerramos", pero sin cerrar.
    ({"labels": ["bug", "duplicate"], "duplicate_of": "E01"}, "close=true"),
    # C09 de la corrida 2: cierra como duplicado sin la etiqueta.
    ({"labels": ["bug"], "duplicate_of": "E01", "close": True}, "etiqueta `duplicate`"),
    ({"labels": ["bug", "duplicate"]}, "requiere duplicate_of"),
])
def test_propose_rejects_an_incomplete_duplicate(run, repo, pid, num, overrides, problem):
    if "duplicate_of" in overrides:
        overrides = {**overrides, "duplicate_of": num[overrides["duplicate_of"]]}
    result = run("propose_triage", **_bug(num["N08"], **overrides))
    assert not result.ok
    assert result.metadata["error_type"] == "inconsistent_duplicate"
    assert problem in result.content
    assert repo.get_proposal(pid).status == S.PROCESSING  # el modelo puede corregir


def test_propose_incomplete_duplicate_then_corrected(run, repo, tracker, num):
    pid = _start_triage(repo, tracker, num["N01"])
    args = dict(labels=["bug", "duplicate"], duplicate_of=num["E01"], comment="Mismo problema.")
    assert not run("propose_triage", **_bug(num["N01"], **args)).ok
    assert run("propose_triage", **_bug(num["N01"], **args, close=True)).ok
    assert repo.get_proposal(pid).status == S.PENDING_REVIEW


def test_propose_duplicate_of_itself_is_invalid(run, pid, num):
    result = run("propose_triage", **_bug(num["N08"], duplicate_of=num["N08"]))
    assert not result.ok and result.metadata["error_type"] == "invalid_proposal"


def test_propose_for_an_issue_not_in_triage_fails(run, repo, pid, num):
    """El modelo no puede proponer sobre otro issue que el que se está procesando."""
    result = run("propose_triage", **_bug(num["N01"]))
    assert not result.ok and result.metadata["error_type"] == "no_active_triage"
    assert repo.get_proposal(pid).status == S.PROCESSING


def test_propose_twice_does_not_overwrite(run, repo, pid, num):
    assert run("propose_triage", **_bug(num["N08"])).ok
    second = run("propose_triage", **_bug(num["N08"], labels=["question"]))
    assert not second.ok  # ya no hay triage en processing
    assert repo.get_proposal(pid).labels == ["bug", "area:ui", "severity:high"]


def test_propose_requires_at_least_one_label(run, pid, num):
    result = run("propose_triage", **_bug(num["N08"], labels=[]))
    assert not result.ok and result.metadata["error_type"] == "validation_error"


def test_propose_reports_a_tracker_failure_without_saving(run, repo, tracker, pid, num):
    tracker.fail_next("list_labels", TrackerTransientError("502"))
    result = run("propose_triage", **_bug(num["N08"]))
    assert not result.ok  # sin retries: el error vuelve al modelo
    assert repo.get_proposal(pid).status == S.PROCESSING


# --- escalate_to_maintainer ---------------------------------------------------------------

def test_escalate_saves_escalated_without_public_action(run, repo, tracker, num):
    pid = _start_triage(repo, tracker, num["N05"])
    result = run("escalate_to_maintainer", issue_number=num["N05"], reason="security",
                 rationale="El token de acceso queda en texto plano en el log de debug.")
    assert result.ok, result.content
    assert result.metadata["terminal"] is True
    record = repo.get_proposal(pid)
    assert record.status == S.ESCALATED and record.escalation_reason == "security"
    assert record.comment is None and record.labels == []
    assert tracker.writes == []  # regla 5: ningún comentario público


def test_escalate_rejects_unknown_reason(run, pid, num):
    result = run("escalate_to_maintainer", issue_number=num["N08"], reason="urgente", rationale="x")
    assert not result.ok and result.metadata["error_type"] == "validation_error"


def test_escalate_for_an_issue_not_in_triage_fails(run, pid, num):
    result = run("escalate_to_maintainer", issue_number=num["N05"], reason="security", rationale="x")
    assert not result.ok and result.metadata["error_type"] == "no_active_triage"


def test_draft_tools_are_blocked_for_read_only_kinds(tracker, repo, pid, num):
    registry = ToolRegistry()
    for tool in build_draft_tools(tracker, repo):
        registry.register(tool)
    result = registry.run(ToolCall(tool_name="propose_triage", arguments=_bug(num["N08"])),
                          allowed_kinds={"read"})
    assert not result.ok and result.metadata["error_type"] == "forbidden_tool"
