"""`apply_triage` a través del `ToolRegistry`, con `ToolPolicy` y `ExecutionContext` del curso."""
import pytest

from triage_agent.domain import ProposalStatus as S
from triage_agent.domain import TriageProposal
from triage_agent.integrations.base import TrackerError, TrackerTransientError
from triage_agent.runtime.tools import ExecutionContext, ToolCall, ToolPolicy, ToolRegistry, ToolResult
from triage_agent.tools.write_tools import build_write_tools, comment_with_marker, proposal_marker

MAINTAINER = ExecutionContext(user_id="maintainer", role="admin", allow_external_writes=True)
AGENT = ExecutionContext(user_id="triage-agent", role="support_agent", allow_drafts=True)


@pytest.fixture
def registry(tracker, repo) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in build_write_tools(tracker, repo):
        registry.register(tool)
    return registry


@pytest.fixture
def apply(registry):
    def _apply(proposal_id: int, context: ExecutionContext = MAINTAINER) -> ToolResult:
        return registry.run(
            ToolCall(tool_name="apply_triage", arguments={"proposal_id": proposal_id}),
            context=context, policy=ToolPolicy(),
        )
    return _apply


def _approved(repo, tracker, number: int, *, applying: bool = True, **fields) -> int:
    """Propuesta aprobada (y tomada por el servicio, si `applying`), lista para aplicar."""
    repo.save_issue(tracker.get_issue(number))
    pid = repo.create_proposal(number)
    repo.transition(pid, S.FETCHED, S.PROCESSING)
    data = dict(issue_number=number, issue_type="bug", labels=["bug", "area:ui"],
                confidence=0.9, rationale="Bug completo.")
    assert repo.save_proposal(pid, TriageProposal(**{**data, **fields}))
    repo.transition(pid, S.PENDING_REVIEW, S.APPROVED)
    if applying:
        repo.transition(pid, S.APPROVED, S.APPLYING)
    return pid


def test_apply_triage_is_a_non_idempotent_write_without_retries(tracker, repo):
    (tool,) = build_write_tools(tracker, repo)
    assert tool.kind == "write" and tool.idempotent is False and tool.retries == 0


def test_marker_format():
    assert proposal_marker(7) == "<!-- triage-agent:proposal=7 -->"
    assert comment_with_marker("Hola.\n", 7) == "Hola.\n\n<!-- triage-agent:proposal=7 -->"


# --- Quién puede ver y ejecutar la tool (regla 1) ----------------------------------------

def test_agent_context_does_not_see_apply_triage(registry):
    visible = {d["name"] for d in registry.function_declarations(context=AGENT, policy=ToolPolicy())}
    assert "apply_triage" not in visible


def test_agent_context_cannot_run_apply_triage(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N08"])
    result = apply(pid, AGENT)
    assert not result.ok and result.metadata["error_type"] == "unavailable_tool"
    assert tracker.writes == []


def test_admin_without_write_flag_cannot_run_it(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N08"])
    result = apply(pid, ExecutionContext(user_id="maintainer", role="admin"))
    assert not result.ok and result.metadata["error_type"] == "unavailable_tool"
    assert tracker.writes == []


def test_non_admin_with_write_flag_cannot_run_it(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N08"])
    context = ExecutionContext(user_id="x", role="support_agent", allow_external_writes=True)
    result = apply(pid, context)
    assert not result.ok and result.metadata["error_type"] == "unavailable_tool"


def test_default_kinds_block_apply_triage(registry, repo, tracker, num):
    pid = _approved(repo, tracker, num["N08"])
    result = registry.run(ToolCall(tool_name="apply_triage", arguments={"proposal_id": pid}))
    assert not result.ok and result.metadata["error_type"] == "forbidden_tool"


# --- Escritura -----------------------------------------------------------------------------

def test_apply_labels_only(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N08"])
    result = apply(pid)
    assert result.ok, result.content
    assert result.metadata["done"] == ["add_labels"]
    assert tracker.writes == [("add_labels", num["N08"], ["bug", "area:ui"])]


def test_apply_comment_carries_the_marker(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N02"], labels=["bug", "needs-info"],
                    comment="¡Gracias! ¿Qué versión usás?")
    assert apply(pid).ok
    (_, number, body), = [w for w in tracker.writes if w[0] == "add_comment"]
    assert number == num["N02"]
    assert body.startswith("¡Gracias! ¿Qué versión usás?")
    assert body.endswith(proposal_marker(pid))


def test_apply_duplicate_closes_with_reason(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N01"], labels=["duplicate"], comment="Duplicado.",
                    close=True, duplicate_of=num["E01"])
    result = apply(pid)
    assert result.metadata["done"] == ["add_labels", "add_comment", "close_issue"]
    assert tracker.close_reasons[num["N01"]] == "duplicate"
    assert tracker.get_issue(num["N01"]).state == "closed"


def test_apply_does_not_change_the_status(apply, repo, tracker, num):
    """Las transiciones son del servicio: la tool solo escribe."""
    pid = _approved(repo, tracker, num["N08"])
    apply(pid)
    assert repo.get_proposal(pid).status == S.APPLYING


@pytest.mark.parametrize("status_fixture", ["pending_review", "approved"])
def test_apply_requires_applying_status(apply, repo, tracker, num, status_fixture):
    if status_fixture == "approved":
        pid = _approved(repo, tracker, num["N08"], applying=False)
    else:
        repo.save_issue(tracker.get_issue(num["N08"]))
        pid = repo.create_proposal(num["N08"])
        repo.transition(pid, S.FETCHED, S.PROCESSING)
        repo.save_proposal(pid, TriageProposal(issue_number=num["N08"], issue_type="bug",
                                               labels=["bug"], confidence=0.9, rationale="x"))
    result = apply(pid)
    assert not result.ok and result.metadata["error_type"] == "wrong_status"
    assert tracker.writes == []


def test_apply_unknown_proposal(apply):
    result = apply(999)
    assert not result.ok and result.metadata["error_type"] == "not_found"


# --- Fallos: sin reintento automático y con el detalle de lo que se hizo --------------------

def test_transient_failure_is_not_retried(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N02"], labels=["needs-info"], comment="Faltan datos.")
    tracker.fail_next("add_comment", TrackerTransientError("502 Bad Gateway"))
    result = apply(pid)
    assert not result.ok
    assert result.metadata["failed_step"] == "add_comment"
    assert result.metadata["done"] == ["add_labels"]
    assert tracker.calls["add_comment"] == 1  # un solo intento: no hay comentario doble


def test_permanent_failure_reports_the_step(apply, repo, tracker, num):
    pid = _approved(repo, tracker, num["N08"])
    tracker.fail_next("add_labels", TrackerError("403 Forbidden"))
    result = apply(pid)
    assert not result.ok
    assert result.metadata == {**result.metadata, "failed_step": "add_labels", "done": []}
    assert "403" in result.content
    assert tracker.writes == []


# --- Marcador: nunca dos comentarios para la misma propuesta ---------------------------------

def test_apply_skips_the_comment_if_its_marker_is_already_there(apply, repo, tracker, num):
    n = num["N02"]
    pid = _approved(repo, tracker, n, labels=["needs-info"], comment="Faltan datos.")
    tracker.add_comment(n, comment_with_marker("Faltan datos.", pid))  # intento anterior
    result = apply(pid)
    assert result.ok
    assert result.metadata["done"] == ["add_labels"]
    assert result.metadata["skipped"] == ["add_comment"]
    assert len(tracker.get_issue(n).comments) == 1


def test_marker_of_another_proposal_does_not_count(apply, repo, tracker, num):
    """El marcador es por propuesta: `proposal=1` no confunde a `proposal=12`."""
    n = num["N02"]
    pid = _approved(repo, tracker, n, labels=["needs-info"], comment="Faltan datos.")
    tracker.add_comment(n, comment_with_marker("Otro triage.", pid + 10))
    assert apply(pid).metadata["done"] == ["add_labels", "add_comment"]
    assert len(tracker.get_issue(n).comments) == 2


def test_marker_check_failure_does_not_comment(apply, repo, tracker, num):
    n = num["N02"]
    pid = _approved(repo, tracker, n, labels=["needs-info"], comment="Faltan datos.")
    tracker.fail_next("get_issue", TrackerTransientError("timeout"))
    result = apply(pid)
    assert not result.ok and result.metadata["failed_step"] == "check_marker"
    assert tracker.calls["add_comment"] == 0
