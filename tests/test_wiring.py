"""Armado según settings: modo fake por defecto, y cada modo real cambia una sola pieza."""
import pytest

from triage_agent.agent.decide import GeminiDecider
from triage_agent.agent.fake_decider import SeedScriptedDecider
from triage_agent.agent.prompt import build_user_message
from triage_agent.domain import ProposalStatus as S
from triage_agent.integrations.fake import FakeIssueTracker
from triage_agent.integrations.github import GitHubIssueTracker
from triage_agent.settings import Settings
from triage_agent.wiring import build_app, build_decider_factory, build_tracker, default_database_path


@pytest.fixture
def app(tmp_path):
    app = build_app(Settings(), database_path=tmp_path / "t.sqlite", traces_path=tmp_path / "t.jsonl")
    yield app
    app.close()


def test_default_settings_are_fully_fake():
    settings = Settings()
    assert isinstance(build_tracker(settings), FakeIssueTracker)
    assert isinstance(build_decider_factory(settings)("prompt", []), SeedScriptedDecider)


def test_real_github_only_changes_the_tracker():
    settings = Settings(use_real_github=True, github_token="tok", github_repo="nico/sandbox")
    tracker = build_tracker(settings)
    assert isinstance(tracker, GitHubIssueTracker) and tracker.repo == "nico/sandbox"
    tracker.close()
    assert isinstance(build_decider_factory(settings)("prompt", []), SeedScriptedDecider)


def test_real_gemini_only_changes_the_decider():
    """Se crea el decider (el cliente de google-genai no llama a la red al construirse)."""
    settings = Settings(use_real_gemini=True, gemini_api_key="key", gemini_model="m")
    decider = build_decider_factory(settings)("prompt", [{"name": "get_issue", "description": "x",
                                                         "parameters": {"type": "object"}}])
    assert isinstance(decider, GeminiDecider)
    assert isinstance(build_tracker(settings), FakeIssueTracker)


def test_app_runs_every_seed_path_in_fake_mode(app, num):
    """Con el armado por defecto, los 10 issues nuevos terminan donde dice su guion."""
    fetched = app.service.fetch_issues()
    assert len(fetched) == 10
    statuses = {f.issue_number: app.service.process_issue(f.proposal_id).status for f in fetched}
    assert statuses[num["N05"]] == S.ESCALATED
    assert all(s == S.PENDING_REVIEW for n, s in statuses.items() if n != num["N05"])
    assert app.tracker.writes == []


def test_fake_tracker_gets_an_in_memory_database():
    """El fake arranca del seed en cada proceso: la base no puede sobrevivirlo."""
    settings = Settings(database_path="data/x.sqlite")
    assert default_database_path(settings) == ":memory:"
    real = Settings(use_real_github=True, github_token="tok", database_path="data/x.sqlite")
    assert str(default_database_path(real)) == "data/x.sqlite"


def test_app_uses_the_given_paths(app, tmp_path):
    app.service.fetch_issues()
    assert (tmp_path / "t.sqlite").exists()
    assert "Agente: fake" in app.description and "GitHub: fake" in app.description


def test_seed_decider_without_script_ends_without_proposal(app):
    decision = SeedScriptedDecider()(build_user_message(5), [])
    assert decision.action == "final" and "sin_guion" in decision.final_answer
