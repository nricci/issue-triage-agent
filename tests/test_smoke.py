"""Test de humo de la etapa 1: el entorno arranca y el runtime copiado del curso funciona.

No hace llamadas de red.
"""
from pathlib import Path

import pytest
from pydantic import BaseModel

from triage_agent.runtime.agent_loop import AgentDecision, run_basic_agent
from triage_agent.runtime.providers import FakeProvider, build_provider
from triage_agent.runtime.skills import SkillLoader
from triage_agent.runtime.tools import Tool, ToolCall, ToolRegistry, ToolResult
from triage_agent.runtime.traces import JsonlTraceStore
from triage_agent.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def clean_env(monkeypatch):
    """Evita que variables del entorno de la máquina cambien los defaults."""
    for name in ("USE_REAL_GEMINI", "GEMINI_API_KEY", "USE_REAL_GITHUB", "GITHUB_TOKEN", "GITHUB_REPO"):
        monkeypatch.delenv(name, raising=False)


def test_settings_default_to_fake_mode(clean_env):
    settings = Settings()
    assert settings.use_real_gemini is False
    assert settings.use_real_github is False
    assert isinstance(build_provider(settings), FakeProvider)


def test_settings_require_credentials_in_real_mode(clean_env):
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        Settings(use_real_gemini=True)
    with pytest.raises(ValueError, match="GITHUB_TOKEN"):
        Settings(use_real_github=True)
    with pytest.raises(ValueError, match="owner/repo"):
        Settings(github_repo="sin-barra")


def test_empty_env_values_count_as_missing(clean_env, monkeypatch):
    """Como en docker-compose (`GEMINI_API_KEY: ${GEMINI_API_KEY:-}`): vacía = sin key."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GITHUB_REPO", "")
    assert Settings().gemini_api_key is None
    assert Settings().github_repo == "owner/triage-sandbox"
    monkeypatch.setenv("USE_REAL_GEMINI", "1")
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        Settings()


def test_safe_dict_hides_secrets(clean_env):
    settings = Settings(gemini_api_key="clave-secreta", github_token="token-secreto")
    dumped = str(settings.safe_dict())
    assert "clave-secreta" not in dumped
    assert "token-secreto" not in dumped


class EchoArgs(BaseModel):
    text: str


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(Tool(
        name="echo",
        description="Devuelve el texto recibido.",
        kind="read",
        fn=lambda args: ToolResult(ok=True, content=args["text"]),
        args_model=EchoArgs,
    ))
    registry.register(Tool(
        name="fake_write",
        description="Simula una escritura externa.",
        kind="write",
        fn=lambda args: ToolResult(ok=True, content="escrito"),
        idempotent=False,
    ))
    return registry


def test_registry_blocks_write_for_agent_kinds():
    """Regla 1 del diseño: con allowed_kinds={read, draft} una tool write no corre."""
    result = _registry().run(ToolCall(tool_name="fake_write"), allowed_kinds={"read", "draft"})
    assert result.ok is False
    assert result.metadata["error_type"] == "forbidden_tool"


def test_agent_loop_runs_tool_then_finishes():
    decisions = iter([
        AgentDecision(action="tool", tool_name="echo", arguments={"text": "hola"}),
        AgentDecision(action="final", final_answer="listo"),
    ])
    output = run_basic_agent(
        "mensaje",
        _registry(),
        lambda message, observations: next(decisions),
        allowed_kinds={"read", "draft"},
    )
    assert output["stop_reason"] == "final_answer"
    assert output["observations"][0].content == "hola"


def test_trace_store_appends_jsonl(tmp_path):
    store = JsonlTraceStore(tmp_path / "traces.jsonl")
    store.append(run_id="r1", session_id="s1", event="decision", payload={"x": 1})
    assert store.read_all()[0]["run_id"] == "r1"


def test_issue_triage_skill_has_valid_frontmatter():
    summaries = SkillLoader(REPO_ROOT / "skills").list_summaries()
    assert [item["name"] for item in summaries] == ["issue-triage"]
    assert "propose_triage" in summaries[0]["tool_hints"]
