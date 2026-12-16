"""`GeminiDecider`: adapta Gemini function calling al contrato `decide_next` de `run_basic_agent`.

`run_basic_agent` (del curso, sin cambios) llama `decide_next(user_message, observations)`
una vez por paso y espera una `AgentDecision`: una tool o `final`. Gemini, en cambio,
conversa por turnos y puede pedir varias tools en un mismo turno. El decider guarda la
conversación y traduce entre los dos:

1. Primer paso: arma la conversación con el mensaje de usuario y llama al modelo.
2. El modelo pide N tools → se encolan (las draft al final) y se devuelve una por paso.
3. Cada paso siguiente trae una observación nueva: se convierte en `function_response`
   de la llamada que se había devuelto.
4. Cuando la cola se vacía, se mandan todas las respuestas juntas en un turno y se vuelve
   a llamar al modelo (Gemini espera una respuesta por cada llamada del turno anterior).
5. Si la última observación es una tool draft con éxito (`metadata["terminal"]`), se
   devuelve `final` sin llamar al modelo: ese es el final del run (regla 2).

Una instancia por run: el estado es la conversación de ese issue.
"""
from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Protocol

from google.genai import types

from triage_agent.runtime.agent_loop import AgentDecision
from triage_agent.runtime.tools import ToolResult

# Se ejecutan al final del lote: si el modelo pide leer y proponer en el mismo turno, la
# propuesta llega con todas las lecturas ya hechas.
TERMINAL_TOOLS = frozenset({"propose_triage", "escalate_to_maintainer"})


class GenerateContentClient(Protocol):
    """Lo único que se usa de `genai.Client`: `client.models.generate_content(...)`."""

    models: Any


@dataclass
class DeciderStats:
    """Uso del modelo en el run, para la traza y las evals."""

    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    parallel_batches: int = 0  # turnos en los que el modelo pidió más de una tool
    tool_requests: list[str] = field(default_factory=list)


@dataclass
class _PendingCall:
    name: str
    args: dict
    call_id: str | None


class GeminiDecider:
    """`decide_next` con estado, sobre Gemini function calling con `mode="ANY"`."""

    def __init__(
        self,
        client: GenerateContentClient,
        model: str,
        system_prompt: str,
        declarations: list[dict],
        *,
        temperature: float = 0.0,
    ):
        self._client = client
        self._model = model
        self._config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(
                    name=d["name"], description=d["description"],
                    parameters_json_schema=d["parameters"],
                )
                for d in declarations
            ])],
            # ANY: el modelo siempre llama una tool, nunca responde en texto libre.
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="ANY"),
            ),
            # El loop lo controla run_basic_agent, no el SDK.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        self._contents: list[types.Content] = []
        self._queue: deque[_PendingCall] = deque()
        self._awaiting: _PendingCall | None = None
        self._responses: list[types.Part] = []
        self._seen = 0
        self.stats = DeciderStats()

    @property
    def contents(self) -> list[types.Content]:
        """Conversación enviada al modelo (para tests y depuración)."""
        return list(self._contents)

    def __call__(self, user_message: str, observations: list[ToolResult]) -> AgentDecision:
        if not self._contents:
            self._contents.append(types.Content(role="user", parts=[types.Part(text=user_message)]))

        for observation in observations[self._seen:]:
            self._seen += 1
            final = self._record_observation(observation)
            if final is not None:
                return final

        if not self._queue:
            no_call = self._ask_model()
            if no_call is not None:
                return no_call

        self._awaiting = self._queue.popleft()
        return AgentDecision(
            action="tool", tool_name=self._awaiting.name, arguments=self._awaiting.args,
        )

    # --- Pasos internos ------------------------------------------------------------

    def _record_observation(self, observation: ToolResult) -> AgentDecision | None:
        """Guarda la observación como respuesta de la llamada pendiente; corta si es terminal."""
        call = self._awaiting
        self._awaiting = None
        if call is None:
            return None  # observación que no pidió el decider: no hay llamada a la cual responder
        if observation.ok and observation.metadata.get("terminal"):
            # Se descarta lo que quedaba en la cola: la tool draft ya cerró el trabajo.
            self._queue.clear()
            return AgentDecision(action="final", final_answer=observation.content)
        self._responses.append(types.Part(function_response=types.FunctionResponse(
            id=call.call_id, name=call.name, response=observation.model_dump(),
        )))
        return None

    def _ask_model(self) -> AgentDecision | None:
        """Manda las respuestas pendientes, llama al modelo y encola las tools que pide."""
        if self._responses:
            self._contents.append(types.Content(role="user", parts=self._responses))
            self._responses = []

        response = self._client.models.generate_content(
            model=self._model, contents=self._contents, config=self._config,
        )
        self.stats.model_calls += 1
        usage = response.usage_metadata
        if usage is not None:
            self.stats.input_tokens += usage.prompt_token_count or 0
            self.stats.output_tokens += usage.candidates_token_count or 0

        calls = response.function_calls or []
        if not calls:
            # Con mode="ANY" no debería pasar. Se corta sin propuesta: el servicio marca
            # el triage como failed.
            text = (response.text or "").strip() if response.candidates else ""
            return AgentDecision(
                action="final",
                final_answer=json.dumps({"error": "sin_llamada_a_tool", "texto": text}, ensure_ascii=False),
            )

        # Se guarda el contenido tal cual: conserva las thought signatures que Gemini
        # necesita para seguir razonando en el próximo turno (hallazgo del spike).
        self._contents.append(response.candidates[0].content)

        if len(calls) > 1:
            self.stats.parallel_batches += 1
        pending = [_PendingCall(c.name, dict(c.args or {}), c.id) for c in calls]
        pending.sort(key=lambda c: c.name in TERMINAL_TOOLS)  # estable: drafts al final
        self._queue.extend(pending)
        self.stats.tool_requests.extend(c.name for c in pending)
        return None


def build_gemini_decider(
    api_key: str,
    model: str,
    system_prompt: str,
    declarations: list[dict],
) -> GeminiDecider:
    """Decider con el cliente real. Solo se usa con USE_REAL_GEMINI=1 (nunca en tests)."""
    from google import genai

    return GeminiDecider(genai.Client(api_key=api_key), model, system_prompt, declarations)
