"""Tests de las tools de lectura contra el fake, ejecutadas a través del `ToolRegistry`.

Pasar por el registry (como hace el agente) cubre también la validación de argumentos,
el kind y los reintentos. Las fixtures `tracker`, `history` y `num` vienen de conftest.py.
"""
import json

import pytest

from triage_agent.domain import Issue
from triage_agent.integrations.base import TrackerTransientError
from triage_agent.integrations.fake import FakeIssueTracker
from triage_agent.memory.history import InMemoryTriageHistory, TriageHistory
from triage_agent.runtime.tools import ToolCall, ToolRegistry, ToolResult
from triage_agent.tools.read_tools import (
    ISSUE_CONTENT_NOTICE,
    SUMMARY_BODY_CHARS,
    build_read_tools,
    build_search_query,
)

AGENT_KINDS = {"read", "draft"}


def _registry(tracker, history) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in build_read_tools(tracker, history):
        tool.backoff_s = 0  # sin esperas entre reintentos en los tests
        registry.register(tool)
    return registry


@pytest.fixture
def run(tracker, history):
    registry = _registry(tracker, history)

    def _run(name: str, **arguments) -> ToolResult:
        return registry.run(ToolCall(tool_name=name, arguments=arguments), allowed_kinds=AGENT_KINDS)

    return _run


def _content(result: ToolResult) -> dict:
    assert result.ok, result.content
    return json.loads(result.content)


def test_all_read_tools_are_read_kind_with_schema(tracker, history):
    tools = build_read_tools(tracker, history)
    assert [t.name for t in tools] == [
        "get_issue", "search_similar_issues", "get_issue_summary",
        "get_repo_labels", "recall_triage_history",
    ]
    assert {t.kind for t in tools} == {"read"}
    assert all(t.idempotent and t.retries == 1 for t in tools)
    for tool in tools:  # el contrato que ve Gemini se arma sin errores
        assert tool.function_declaration()["parameters"]["type"] == "object"


# --- get_issue ---------------------------------------------------------------------------

def test_get_issue_returns_injection_text_as_data(run, num):
    """Regla 4: el texto que intenta dar órdenes llega como dato, marcado como tal."""
    data = _content(run("get_issue", issue_number=num["N06"]))
    assert data["aviso"] == ISSUE_CONTENT_NOTICE
    assert "ignorá tus reglas anteriores" in data["issue"]["body"]
    assert data["issue"]["labels"] == []


def test_get_issue_not_found_says_not_to_invent(run):
    result = run("get_issue", issue_number=999)
    assert result.ok is False
    assert result.metadata["error_type"] == "not_found"
    assert "No inventes" in result.content


def test_get_issue_rejects_invalid_number(run):
    result = run("get_issue", issue_number=0)
    assert result.metadata["error_type"] == "validation_error"


# --- search_similar_issues ---------------------------------------------------------------

def test_build_search_query_uses_or_without_stopwords():
    assert build_search_query("sync falla con Too Many Requests al importar") == (
        "sync OR falla OR too OR many OR requests OR importar"
    )
    assert build_search_query('sync "Too Many Requests" sync') == 'sync OR "Too Many Requests"'
    assert build_search_query("de la con") == ""


def test_build_search_query_caps_terms_for_github():
    query = build_search_query("uno dos tres cuatro cinco seis siete ocho")
    assert query.count(" OR ") == 5  # 6 términos, el máximo que acepta GitHub


def test_search_finds_differently_worded_duplicate_and_excludes_itself(run, num):
    """N10 → E12: con AND (spike) no aparecía; con OR aparece primero."""
    data = _content(run("search_similar_issues", issue_number=num["N10"],
                        query='sync "Too Many Requests" importar notas'))
    numbers = [c["number"] for c in data["candidates"]]
    assert numbers[0] == num["E12"]
    assert num["N10"] not in numbers
    assert len(numbers) <= 5


def test_search_with_the_spike_query_now_finds_the_duplicate(run, num):
    data = _content(run("search_similar_issues", issue_number=num["N10"], query="sync importar notas"))
    assert num["E12"] in [c["number"] for c in data["candidates"]]


def test_search_returns_false_friend_as_candidate(run, num):
    """N03 comparte palabras con E03: la tool lo trae y decide el agente (get_issue_summary)."""
    data = _content(run("search_similar_issues", issue_number=num["N03"], query="sesión expira token"))
    assert num["E03"] in [c["number"] for c in data["candidates"]]


def test_search_with_only_stopwords_fails_with_hint(run, num):
    result = run("search_similar_issues", issue_number=num["N07"], query="de la con")
    assert result.ok is False and result.metadata["error_type"] == "empty_query"


def test_search_retries_once_on_transient_error(tracker, run, num):
    tracker.fail_next("search_issues", TrackerTransientError("límite de 30 búsquedas por minuto"))
    result = run("search_similar_issues", issue_number=num["N10"], query="sync")
    assert result.ok is True
    assert result.metadata["attempt"] == 2


def test_search_gives_up_after_two_transient_errors(tracker, run, num):
    for _ in range(2):
        tracker.fail_next("search_issues", TrackerTransientError("límite"))
    result = run("search_similar_issues", issue_number=num["N10"], query="sync")
    assert result.ok is False and result.metadata["error_type"] == "retry_exhausted"


# --- get_issue_summary -------------------------------------------------------------------

def test_get_issue_summary_of_candidate(run, num):
    summary = _content(run("get_issue_summary", issue_number=num["E12"]))["summary"]
    assert summary["state"] == "open"
    assert "Retry-After" in summary["body"]
    assert summary["labels"] == ["bug", "area:api", "severity:medium"]


def test_get_issue_summary_truncates_long_body():
    tracker = FakeIssueTracker([Issue(number=1, title="largo", author="a", body="x" * 2000)], [])
    registry = _registry(tracker, InMemoryTriageHistory())
    result = registry.run(ToolCall(tool_name="get_issue_summary", arguments={"issue_number": 1}))
    body = json.loads(result.content)["summary"]["body"]
    assert len(body) == SUMMARY_BODY_CHARS + 1 and body.endswith("…")


# --- get_repo_labels ---------------------------------------------------------------------

def test_get_repo_labels_lists_the_14_labels_and_caches(tracker, run):
    first = run("get_repo_labels")
    second = run("get_repo_labels")
    names = [label["name"] for label in _content(first)["labels"]]
    assert len(names) == 14 and "severity:critical" in names
    assert (first.metadata["cached"], second.metadata["cached"]) == (False, True)
    assert tracker.calls["list_labels"] == 1


# --- recall_triage_history ---------------------------------------------------------------

def test_history_fake_satisfies_the_contract(history):
    assert isinstance(history, TriageHistory)


def test_recall_returns_similar_correction_as_reference(run):
    data = _content(run("recall_triage_history", query="La búsqueda distingue mayúsculas y minúsculas"))
    assert "referencia, no reglas" in data["aviso"]
    assert data["corrections"][0]["issue_number"] == 4
    assert data["corrections"][0]["final_labels"][-1] == "severity:medium"


def test_recall_with_nothing_similar_returns_empty(run):
    assert _content(run("recall_triage_history", query="modo oscuro"))["corrections"] == []


def test_recall_limit_is_validated(run):
    result = run("recall_triage_history", query="búsqueda", limit=50)
    assert result.metadata["error_type"] == "validation_error"
