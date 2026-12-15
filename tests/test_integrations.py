"""Tests del contrato `IssueTracker` y de sus errores (el fake se suma en el paso siguiente)."""
from triage_agent.domain import Candidate, Issue, Label
from triage_agent.integrations.base import (
    IssueNotFoundError,
    IssueTracker,
    TrackerTransientError,
)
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
