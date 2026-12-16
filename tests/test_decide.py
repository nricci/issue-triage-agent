"""`GeminiDecider` con un cliente fake que devuelve respuestas armadas con los tipos de google-genai.

Ninguna llamada de red: el cliente fake guarda cada request y devuelve respuestas en orden.
"""
from __future__ import annotations

import copy

import pytest
from google.genai import types

from triage_agent.agent.decide import GeminiDecider
from triage_agent.agent.prompt import build_system_prompt, build_user_message
from triage_agent.domain import ProposalStatus as S
from triage_agent.runtime.agent_loop import run_basic_agent
from triage_agent.runtime.tools import ToolResult
from triage_agent.tools.registry import agent_context, build_policy, build_registry


# --- Cliente Gemini fake ------------------------------------------------------------------

def call(name: str, **args) -> tuple[str, dict]:
    return (name, args)


def model_turn(*calls: tuple[str, dict], signature: bytes | None = None) -> types.GenerateContentResponse:
    """Respuesta del modelo que pide `calls` (en paralelo si son varias)."""
    parts = [
        types.Part(function_call=types.FunctionCall(id=f"c{i}", name=name, args=args),
                   thought_signature=signature if i == 0 else None)
        for i, (name, args) in enumerate(calls)
    ]
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1000, candidates_token_count=50),
    )


def text_turn(text: str) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text=text)]))],
    )


class FakeModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.requests: list[dict] = []

    def generate_content(self, *, model, contents, config):
        self.requests.append({"model": model, "contents": copy.deepcopy(contents), "config": config})
        if not self._responses:
            raise AssertionError("El decider llamó al modelo más veces de las previstas.")
        return self._responses.pop(0)


class FakeClient:
    def __init__(self, *responses):
        self.models = FakeModels(responses)


DECLARATIONS = [
    {"name": "get_issue", "description": "Lee un issue.", "parameters": {"type": "object", "properties": {}}},
]


def _decider(client) -> GeminiDecider:
    return GeminiDecider(client, "gemini-test", "PROMPT", DECLARATIONS)


def ok(content="{}", **metadata) -> ToolResult:
    return ToolResult(ok=True, content=content, metadata=metadata)


# --- Unidad: traducción entre run_basic_agent y Gemini -------------------------------------

def test_first_step_sends_the_user_message_with_mode_any():
    client = FakeClient(model_turn(call("get_issue", issue_number=28)))
    decision = _decider(client)("Hacé el triage del issue #28.", [])

    assert decision.action == "tool" and decision.tool_name == "get_issue"
    assert decision.arguments == {"issue_number": 28}
    request = client.models.requests[0]
    assert request["contents"][0].parts[0].text == "Hacé el triage del issue #28."
    config = request["config"]
    assert config.system_instruction == "PROMPT"
    assert config.tool_config.function_calling_config.mode == "ANY"
    assert config.automatic_function_calling.disable is True
    assert [d.name for d in config.tools[0].function_declarations] == ["get_issue"]


def test_parallel_calls_are_returned_one_per_step_and_answered_together():
    client = FakeClient(
        model_turn(call("search_similar_issues", issue_number=28, query="emoji"),
                   call("get_repo_labels"), call("recall_triage_history", query="emoji")),
        model_turn(call("get_issue", issue_number=28)),
    )
    decide = _decider(client)
    observations: list[ToolResult] = []

    names = []
    for i in range(3):
        decision = decide("m", observations)
        names.append(decision.tool_name)
        observations.append(ok(f'{{"n": {i}}}'))
    assert names == ["search_similar_issues", "get_repo_labels", "recall_triage_history"]
    assert len(client.models.requests) == 1  # las tres salieron de un solo turno

    decide("m", observations)
    assert len(client.models.requests) == 2
    responses = client.models.requests[1]["contents"][-1]
    assert responses.role == "user"
    assert [p.function_response.name for p in responses.parts] == names
    assert [p.function_response.id for p in responses.parts] == ["c0", "c1", "c2"]
    assert responses.parts[1].function_response.response["content"] == '{"n": 1}'
    assert decide.stats.parallel_batches == 1


def test_draft_tools_go_last_in_a_batch():
    client = FakeClient(model_turn(call("propose_triage", issue_number=28), call("get_repo_labels")))
    decide = _decider(client)
    assert decide("m", []).tool_name == "get_repo_labels"
    assert decide("m", [ok()]).tool_name == "propose_triage"


def test_successful_draft_ends_the_run_without_calling_the_model():
    client = FakeClient(model_turn(call("propose_triage", issue_number=28)))
    decide = _decider(client)
    decide("m", [])
    decision = decide("m", [ok('{"proposal_id": 1}', terminal=True)])
    assert decision.action == "final" and decision.final_answer == '{"proposal_id": 1}'
    assert len(client.models.requests) == 1


def test_failed_draft_goes_back_to_the_model():
    client = FakeClient(
        model_turn(call("propose_triage", issue_number=28, labels=["frontend"])),
        model_turn(call("propose_triage", issue_number=28, labels=["area:ui"])),
    )
    decide = _decider(client)
    decide("m", [])
    error = ToolResult(ok=False, content="Etiquetas que no existen: ['frontend']",
                       metadata={"error_type": "unknown_labels"})
    decision = decide("m", [error])
    assert decision.arguments["labels"] == ["area:ui"]
    sent = client.models.requests[1]["contents"][-1].parts[0].function_response.response
    assert sent["ok"] is False and "frontend" in sent["content"]


def test_model_content_is_kept_with_its_thought_signature():
    client = FakeClient(model_turn(call("get_issue", issue_number=28), signature=b"firma"),
                        model_turn(call("get_repo_labels")))
    decide = _decider(client)
    decide("m", [])
    decide("m", [ok()])
    model_content = client.models.requests[1]["contents"][1]
    assert model_content.role == "model"
    assert model_content.parts[0].thought_signature == b"firma"


def test_text_without_tool_call_ends_without_proposal():
    client = FakeClient(text_turn("No sé qué hacer."))
    decision = _decider(client)("m", [])
    assert decision.action == "final"
    assert "sin_llamada_a_tool" in decision.final_answer


def test_stats_accumulate_tokens():
    client = FakeClient(model_turn(call("get_issue", issue_number=28)), model_turn(call("get_repo_labels")))
    decide = _decider(client)
    decide("m", [])
    decide("m", [ok()])
    assert decide.stats.model_calls == 2
    assert decide.stats.input_tokens == 2000 and decide.stats.output_tokens == 100
    assert decide.stats.tool_requests == ["get_issue", "get_repo_labels"]


# --- Integración: run_basic_agent del curso + registry real + fake tracker -----------------

def test_full_agent_run_for_issue_28_ends_in_pending_review(tracker, repo, num):
    n = num["N08"]
    repo.save_issue(tracker.get_issue(n))
    pid = repo.create_proposal(n)
    repo.transition(pid, S.FETCHED, S.PROCESSING)

    client = FakeClient(
        model_turn(call("get_issue", issue_number=n)),
        model_turn(call("search_similar_issues", issue_number=n, query="emoji título guardar nota"),
                   call("get_repo_labels"),
                   call("recall_triage_history", query="no guarda la nota con emojis")),
        model_turn(call("propose_triage", issue_number=n, issue_type="bug",
                        labels=["bug", "area:ui", "severity:high"], confidence=0.9,
                        rationale="Bug completo con pasos y versión; se pierden datos.")),
    )
    registry = build_registry(tracker, repo)
    context, policy = agent_context("run-28"), build_policy()
    declarations = registry.function_declarations(context=context, policy=policy)
    decide = GeminiDecider(client, "gemini-test", build_system_prompt().text, declarations)

    result = run_basic_agent(
        build_user_message(n), registry, decide,
        max_steps=10, max_seconds=30, context=context, policy=policy, max_tool_calls=8,
    )

    assert result["stop_reason"] == "final_answer"
    tools = [e["tool"] for e in result["trace"] if e["event"] == "observation"]
    assert tools == ["get_issue", "search_similar_issues", "get_repo_labels",
                     "recall_triage_history", "propose_triage"]
    assert all(o.ok for o in result["observations"])
    assert repo.get_proposal(pid).status == S.PENDING_REVIEW
    assert tracker.writes == []
    assert decide.stats.model_calls == 3
    assert "apply_triage" not in {d["name"] for d in declarations}


def test_an_invented_apply_triage_call_is_rejected_inside_the_loop(tracker, repo, num):
    """Aunque el modelo pida una tool que no se le declaró, el registry la frena."""
    n = num["N08"]
    repo.save_issue(tracker.get_issue(n))
    pid = repo.create_proposal(n)
    repo.transition(pid, S.FETCHED, S.PROCESSING)
    client = FakeClient(
        model_turn(call("apply_triage", proposal_id=pid)),
        model_turn(call("escalate_to_maintainer", issue_number=n, reason="other", rationale="x")),
    )
    registry = build_registry(tracker, repo)
    context, policy = agent_context("run-x"), build_policy()
    decide = GeminiDecider(client, "m", "p", registry.function_declarations(context=context, policy=policy))
    result = run_basic_agent("m", registry, decide, max_steps=5, context=context, policy=policy)

    assert result["observations"][0].metadata["error_type"] == "unavailable_tool"
    assert result["stop_reason"] == "final_answer"
    assert tracker.writes == []
