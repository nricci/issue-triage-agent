"""Tests del contrato `IssueTracker`, de sus errores y de `FakeIssueTracker`.

Las fixtures `tracker` y `num` vienen de `conftest.py`.
"""
import pytest

from triage_agent.domain import Candidate, Issue, Label
from triage_agent.integrations.base import (
    IssueNotFoundError,
    IssueTracker,
    TrackerError,
    TrackerTransientError,
)
from triage_agent.integrations.seed_data import validate_data
from triage_agent.runtime.tools import Tool, ToolCall, ToolRegistry, ToolResult


class _CompleteTracker:
    """Cumple el contrato sin heredar de nada: un Protocol es tipado estructural."""

    def get_issue(self, number: int) -> Issue: ...
    def search_issues(self, query: str, limit: int = 10) -> list[Candidate]: ...
    def list_labels(self) -> list[Label]: ...
    def list_open_issues(self) -> list[Issue]: ...
    def add_labels(self, number: int, labels: list[str]) -> None: ...
    def add_comment(self, number: int, body: str) -> None: ...
    def close_issue(self, number: int, reason: str) -> None: ...


class _ReadOnlyTracker:
    def get_issue(self, number: int) -> Issue: ...


def test_structural_typing_checks_the_methods():
    assert isinstance(_CompleteTracker(), IssueTracker)
    assert not isinstance(_ReadOnlyTracker(), IssueTracker)


def _registry_with(fn, retries: int) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(Tool("lookup", "Prueba.", "read", fn, retries=retries, backoff_s=0))
    return registry


def test_transient_tracker_error_is_retried_by_the_registry():
    calls = []

    def flaky(args: dict) -> ToolResult:
        calls.append(1)
        if len(calls) == 1:
            raise TrackerTransientError("GitHub respondió 403: límite de búsquedas")
        return ToolResult(ok=True, content="ok")

    result = _registry_with(flaky, retries=1).run(ToolCall(tool_name="lookup"))
    assert result.ok is True
    assert result.metadata["attempt"] == 2


def test_not_found_is_not_retried():
    calls = []

    def missing(args: dict) -> ToolResult:
        calls.append(1)
        raise IssueNotFoundError(999)

    result = _registry_with(missing, retries=1).run(ToolCall(tool_name="lookup"))
    assert result.ok is False
    assert result.metadata["error_type"] == "IssueNotFoundError"
    assert "#999 no existe" in result.content
    assert len(calls) == 1


# --- FakeIssueTracker ---------------------------------------------------------------------

def _numbers(candidates: list[Candidate]) -> list[int]:
    return [c.number for c in candidates]


def test_seed_data_is_valid():
    validate_data()


def test_fake_satisfies_the_contract(tracker):
    assert isinstance(tracker, IssueTracker)


def test_fake_uses_the_same_numbers_as_the_sandbox(tracker, num):
    assert (num["E01"], num["E12"], num["N01"], num["N10"]) == (1, 12, 21, 30)
    assert tracker.get_issue(30).title.startswith("sync falla")
    assert len(tracker.list_labels()) == 14


def test_get_issue_keeps_the_seed_marker_and_has_no_expected_path(tracker):
    issue = tracker.get_issue(26)
    assert "<!-- seed:key=N06 -->" in issue.body
    assert "expected" not in issue.model_dump()  # el recorrido esperado nunca llega al agente


def test_get_issue_returns_a_copy(tracker):
    tracker.get_issue(21).labels.append("bug")
    assert tracker.get_issue(21).labels == []


def test_get_issue_not_found(tracker):
    with pytest.raises(IssueNotFoundError):
        tracker.get_issue(999)


def test_list_open_issues_skips_closed(tracker):
    numbers = [issue.number for issue in tracker.list_open_issues()]
    assert len(numbers) == 24  # 30 issues, 6 cerrados
    assert 5 not in numbers and numbers == sorted(numbers)


# Búsqueda: imita lo que se vio en el spike de GitHub.

def test_search_requires_all_words_like_github(tracker):
    """Hallazgo del spike: con AND, "sync importar notas" no encuentra #12 (otra redacción)."""
    results = _numbers(tracker.search_issues("sync importar notas"))
    assert 12 not in results
    assert results == [30]  # y devuelve al propio issue


def test_search_with_or_finds_the_differently_worded_duplicate(tracker):
    results = _numbers(tracker.search_issues('sync OR "Too Many Requests"'))
    assert {12, 30} <= set(results)


def test_search_quoted_phrase_needs_consecutive_words(tracker):
    assert set(_numbers(tracker.search_issues('"Too Many Requests"'))) == {12, 30}
    assert _numbers(tracker.search_issues('"Many Too Requests"')) == []


def test_search_ignores_qualifiers_and_includes_closed(tracker):
    assert _numbers(tracker.search_issues("repo:nricci/triage-sandbox is:issue modo oscuro")) == [5]


def test_search_ranks_by_terms_in_common(tracker):
    results = _numbers(tracker.search_issues("sync OR duplicadas OR conflicto"))
    assert results[0] == 1  # E01 tiene las tres palabras


def test_search_respects_limit_and_empty_query(tracker):
    assert len(tracker.search_issues("notas", limit=2)) == 2
    assert tracker.search_issues("is:issue") == []


# Escritura y simulación de fallos (para la etapa 3).

def test_add_labels_is_idempotent_and_recorded(tracker):
    tracker.add_labels(28, ["bug", "area:ui"])
    tracker.add_labels(28, ["bug"])
    assert tracker.get_issue(28).labels == ["bug", "area:ui"]
    assert [w[0] for w in tracker.writes] == ["add_labels", "add_labels"]


def test_add_labels_rejects_invented_labels(tracker):
    with pytest.raises(TrackerError, match="inexistentes"):
        tracker.add_labels(28, ["bug", "urgente"])
    assert tracker.get_issue(28).labels == []
    assert tracker.writes == []


def test_comment_and_close(tracker):
    tracker.add_comment(30, "Duplicado de #12.\n<!-- triage-agent:proposal=1 -->")
    tracker.close_issue(30, "duplicate")
    issue = tracker.get_issue(30)
    assert issue.state == "closed" and tracker.close_reasons[30] == "duplicate"
    assert "triage-agent:proposal=1" in issue.comments[-1].body


def test_fail_next_raises_once(tracker):
    tracker.fail_next("search_issues", TrackerTransientError("límite de búsquedas"))
    with pytest.raises(TrackerTransientError):
        tracker.search_issues("sync")
    assert tracker.search_issues("sync")
    assert tracker.calls["search_issues"] == 2
