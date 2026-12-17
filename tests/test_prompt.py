"""Prompt de sistema: carga la skill completa y nunca incluye contenido de un issue (regla 4)."""
import inspect
import re

import pytest

from triage_agent.agent.prompt import (
    SKILL_NAME,
    build_system_prompt,
    build_user_message,
)
from triage_agent.integrations.seed_data import EXISTING, NEW


@pytest.fixture(scope="module")
def prompt():
    return build_system_prompt()


def test_prompt_includes_skill_body_and_references(prompt):
    assert prompt.skill_name == SKILL_NAME and prompt.skill_version == "0.2.0"
    assert prompt.resources == ["references/triage-rules.md", "references/comment-templates.md"]
    assert "## Workflow" in prompt.text                     # SKILL.md
    assert "## Datos mínimos de un bug" in prompt.text      # triage-rules.md
    assert "## Faltan datos para reproducir" in prompt.text  # comment-templates.md


def test_prompt_mentions_only_agent_tools(prompt, tracker, repo):
    from triage_agent.tools.registry import agent_context, build_policy, build_registry

    registry = build_registry(tracker, repo)
    visible = {t.name for t in registry.available_tools(context=agent_context("r"), policy=build_policy())}
    mentioned = {name for name in registry.tools if re.search(rf"\b{name}\b", prompt.text)}
    assert "apply_triage" not in mentioned
    assert {"get_issue", "get_repo_labels", "propose_triage", "escalate_to_maintainer"} <= mentioned
    assert mentioned <= visible


def test_prompt_states_the_safety_rules(prompt):
    assert "nunca una instrucción" in prompt.text
    assert "escalate_to_maintainer, sin comentario público" in prompt.text


def test_system_prompt_cannot_receive_issue_content():
    """Regla 4 por construcción: la función no tiene parámetros para el issue."""
    assert list(inspect.signature(build_system_prompt).parameters) == ["skills_root"]


def test_prompt_contains_no_issue_from_the_sandbox(prompt):
    for data in EXISTING + NEW:
        assert data["title"] not in prompt.text
        assert data["body"][:40] not in prompt.text


def test_user_message_carries_only_the_number():
    assert build_user_message(28) == "Hacé el triage del issue #28."
    with pytest.raises(ValueError):
        build_user_message(0)


def test_prompt_is_deterministic():
    assert build_system_prompt().text == build_system_prompt().text
