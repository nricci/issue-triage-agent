"""Registry completo + Policy: con el contexto del agente, apply_triage no existe (regla 1)."""
import pytest

from triage_agent.domain import ProposalStatus as S
from triage_agent.runtime.tools import ExecutionContext, ToolCall
from triage_agent.tools.registry import (
    AGENT_KINDS,
    agent_context,
    build_policy,
    build_registry,
)

READ = {"get_issue", "search_similar_issues", "get_issue_summary", "get_repo_labels",
        "recall_triage_history"}
DRAFT = {"propose_triage", "escalate_to_maintainer"}


@pytest.fixture
def registry(tracker, repo):
    return build_registry(tracker, repo)


@pytest.fixture
def ctx():
    return agent_context("run-test")


def _run(registry, context, name, **arguments):
    return registry.run(ToolCall(tool_name=name, arguments=arguments),
                        context=context, policy=build_policy())


def test_registry_has_all_eight_tools(registry):
    assert set(registry.tools) == READ | DRAFT | {"apply_triage"}


def test_agent_context_has_no_write_permissions(ctx):
    assert ctx.allow_external_writes is False and ctx.allow_drafts is True
    assert ctx.role != "admin" and ctx.run_id == "run-test"


def test_agent_sees_exactly_read_and_draft_tools(registry, ctx):
    visible = registry.available_tools(context=ctx, policy=build_policy())
    assert {tool.name for tool in visible} == READ | DRAFT
    assert {tool.kind for tool in visible} == AGENT_KINDS


def test_apply_triage_is_not_declared_to_the_model(registry, ctx):
    declarations = registry.function_declarations(context=ctx, policy=build_policy())
    names = {d["name"] for d in declarations}
    assert "apply_triage" not in names
    assert names == READ | DRAFT
    for declaration in declarations:  # schemas que Gemini acepta (probado en el spike)
        assert declaration["parameters"]["type"] == "object"


def test_agent_cannot_execute_apply_triage_even_if_it_asks(registry, ctx, repo, tracker, num):
    """Aunque el modelo invente la llamada, el registry la rechaza y no hay escrituras."""
    repo.save_issue(tracker.get_issue(num["N08"]))
    pid = repo.create_proposal(num["N08"])
    result = _run(registry, ctx, "apply_triage", proposal_id=pid)
    assert not result.ok and result.metadata["error_type"] == "unavailable_tool"
    assert tracker.writes == []


def test_agent_can_read_and_propose(registry, ctx, repo, tracker, num):
    repo.save_issue(tracker.get_issue(num["N08"]))
    pid = repo.create_proposal(num["N08"])
    repo.transition(pid, S.FETCHED, S.PROCESSING)

    assert _run(registry, ctx, "get_issue", issue_number=num["N08"]).ok
    assert _run(registry, ctx, "get_repo_labels").ok
    result = _run(registry, ctx, "propose_triage", issue_number=num["N08"], issue_type="bug",
                  labels=["bug", "area:ui"], confidence=0.9, rationale="Bug completo.")
    assert result.ok, result.content
    assert repo.get_proposal(pid).status == S.PENDING_REVIEW
    assert tracker.writes == []


def test_history_defaults_to_the_repository(registry, ctx, repo, history):
    for correction in history._corrections:
        repo.record(correction)
    result = _run(registry, ctx, "recall_triage_history", query="search tilde CLI")
    assert result.ok and result.metadata["count"] >= 1


def test_maintainer_context_sees_apply_triage(registry):
    """Lo que armará service.approve(): solo ahí aparece la tool write."""
    maintainer = ExecutionContext(user_id="maintainer", role="admin", allow_external_writes=True)
    visible = {t.name for t in registry.available_tools(context=maintainer, policy=build_policy())}
    assert "apply_triage" in visible
