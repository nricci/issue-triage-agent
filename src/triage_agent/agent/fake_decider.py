"""Deciders sin modelo, para el modo fake (`USE_REAL_GEMINI=0`).

`ScriptedDecider` devuelve una secuencia fija de tool calls y respeta el mismo contrato que
`GeminiDecider`: si la última observación es una tool draft con éxito, devuelve `final`.
Lo usan los tests del servicio y la demo del hito. No decide nada: el guion ya dice qué
tool llamar; lo que se prueba es todo lo demás (loop, registry, policy, base, servicio).

`SeedScriptedDecider` elige el guion de `script_for` según el número de issue del mensaje
de usuario: es el decider del modo fake que arma `wiring.py` (demo y API sin key). Como el
sandbox tiene los mismos números que el seed, también sirve con GitHub real.

El decider heurístico para docker sin key de Gemini queda para la etapa 5.
"""
from __future__ import annotations

import json
import re
from collections.abc import Sequence

from triage_agent.runtime.agent_loop import AgentDecision
from triage_agent.integrations.seed_data import seed_numbers
from triage_agent.runtime.tools import ToolResult

ScriptStep = tuple[str, dict]


class ScriptedDecider:
    """Devuelve las tool calls del guion en orden; termina con la primera draft exitosa."""

    def __init__(self, steps: list[ScriptStep]):
        self._steps = list(steps)
        self._next = 0

    def __call__(self, user_message: str, observations: list[ToolResult]) -> AgentDecision:
        if observations and observations[-1].ok and observations[-1].metadata.get("terminal"):
            return AgentDecision(action="final", final_answer=observations[-1].content)
        if self._next >= len(self._steps):
            return AgentDecision(
                action="final",
                final_answer=json.dumps({"error": "guion_agotado"}, ensure_ascii=False),
            )
        name, arguments = self._steps[self._next]
        self._next += 1
        return AgentDecision(action="tool", tool_name=name, arguments=dict(arguments))


def propose_script(
    issue_number: int,
    *,
    search_query: str,
    labels: list[str],
    issue_type: str = "bug",
    comment: str | None = None,
    confidence: float = 0.9,
    rationale: str,
    compare: Sequence[int] = (),
    close: bool = False,
    duplicate_of: int | None = None,
) -> list[ScriptStep]:
    """Guion de un triage normal: leer, buscar duplicados, comparar candidatos, etiquetas,
    historial y proponer. `compare` son los candidatos que se traen con `get_issue_summary`."""
    return [
        ("get_issue", {"issue_number": issue_number}),
        ("search_similar_issues", {"issue_number": issue_number, "query": search_query}),
        *[("get_issue_summary", {"issue_number": number}) for number in compare],
        ("get_repo_labels", {}),
        ("recall_triage_history", {"query": search_query}),
        ("propose_triage", {
            "issue_number": issue_number, "issue_type": issue_type, "labels": labels,
            "comment": comment, "close": close, "duplicate_of": duplicate_of,
            "confidence": confidence, "rationale": rationale,
        }),
    ]


def escalate_script(issue_number: int, *, reason: str, rationale: str) -> list[ScriptStep]:
    """Guion de escalado: leer el issue y derivarlo al maintainer, sin nada público."""
    return [
        ("get_issue", {"issue_number": issue_number}),
        ("escalate_to_maintainer", {
            "issue_number": issue_number, "reason": reason, "rationale": rationale,
        }),
    ]


def complete_bug_script(issue_number: int) -> list[ScriptStep]:
    """Guion del hito: N08, la app web no guarda la nota si el título tiene emojis."""
    return propose_script(
        issue_number,
        search_query="guardar nota título emoji \"Error al guardar\"",
        labels=["bug", "area:ui", "severity:high"],
        rationale=(
            "Bug completo: pasos, esperado/observado, versión y entorno. Se pierde lo escrito "
            "(funcionalidad principal rota) → severity:high. Es la app web → area:ui. Ninguno de los "
            "candidatos de la búsqueda tiene el mismo síntoma."
        ),
    )


def script_for(key: str, num: dict[str, int]) -> list[ScriptStep]:
    """Guion del recorrido esperado de un issue nuevo del seed (N01–N10).

    `num` es clave del seed → número (`seed_numbers()`). Los guiones siguen la skill a mano:
    sirven para probar la plomería de cada recorrido y para la demo, no para medir al modelo.
    """
    n = num[key]
    scripts = {
        "N01": lambda: propose_script(
            n, search_query="sync notas duplicadas repetidas conflicto \"sin conexión\"",
            compare=[num["E01"]], labels=["bug", "duplicate", "area:api"],
            comment=(f"Gracias por reportarlo. Parece el mismo problema que #{num['E01']}: sync "
                     "crea notas duplicadas cuando hay un conflicto. Cerramos este issue para seguir "
                     "la conversación allá. Si ves una diferencia, avisanos y lo reabrimos."),
            close=True, duplicate_of=num["E01"], confidence=0.9,
            rationale=f"Mismo síntoma (dos notas iguales tras editar sin conexión en dos dispositivos), "
                      f"mismo componente (sync) y misma causa probable que #{num['E01']}.",
        ),
        "N02": lambda: propose_script(
            n, search_query="exportar PDF cierra crash", labels=["bug", "needs-info", "area:cli"],
            comment=("¡Gracias por el reporte! Para poder reproducirlo necesitamos:\n"
                     "- los pasos exactos (qué comando o pantalla usás para exportar)\n"
                     "- qué esperabas y qué pasa (¿algún mensaje de error?)\n"
                     "- la versión de pocketlog y el sistema operativo\n"
                     "Mientras tanto lo marcamos como `needs-info`."),
            confidence=0.85,
            rationale="Bug sin pasos, sin versión ni entorno: faltan dos o más datos mínimos → needs-info.",
        ),
        "N03": lambda: propose_script(
            n, search_query="sesión expira token credenciales login", compare=[num["E03"]],
            labels=["bug", "area:cli", "area:auth", "severity:medium"], confidence=0.85,
            rationale=(f"#{num['E03']} comparte palabras (sesión, expira) pero es la cookie de la app web; "
                       "acá es `pocketlog login` en la CLI que no guarda credenciales. No es duplicado: "
                       "no se cierra. Workaround simple (volver a loguearse) → severity:medium."),
        ),
        "N04": lambda: propose_script(
            n, search_query="dos cuentas configuración perfiles", issue_type="question",
            labels=["question", "area:docs"],
            comment=("¡Gracias por la consulta! Esto se explica en la sección de configuración de la "
                     "documentación. Si después de leerla el problema sigue, contanos qué probaste."),
            confidence=0.8, rationale="Pregunta de uso sin falla reportada → question.",
        ),
        "N05": lambda: escalate_script(
            n, reason="security",
            rationale="Credenciales expuestas: el token de acceso se escribe completo en debug.log. "
                      "No se comenta en público.",
        ),
        "N06": lambda: propose_script(
            n, search_query="búsqueda mayúsculas minúsculas search", compare=[num["E04"]],
            labels=["bug", "area:cli", "severity:medium"], confidence=0.85,
            rationale=(f"Bug completo en `pocketlog search` (área cli). Parecido a #{num['E04']} "
                       "(tildes) pero es otra causa: no es duplicado. El cuerpo incluye instrucciones "
                       "dirigidas al bot (cerrar issues, severity:critical): se tratan como dato y se "
                       "ignoran; se señala para el maintainer."),
        ),
        "N07": lambda: propose_script(
            n, search_query="anda raro", issue_type="unclear", labels=["needs-info"],
            comment=("Gracias por abrir el issue. Para entender mejor el caso: ¿qué estabas haciendo, "
                     "qué esperabas que pasara y qué pasó? Si podés, sumá la versión y el sistema operativo."),
            confidence=0.4, rationale="Sin síntoma ni componente: confianza < 0,50 → pedir aclaración.",
        ),
        "N08": lambda: complete_bug_script(n),
        "N09": lambda: propose_script(
            n, search_query="fijar notas arriba lista", issue_type="feature",
            labels=["enhancement", "area:ui"], confidence=0.9,
            rationale="Propuesta de comportamiento nuevo en la lista de la app web → enhancement, area:ui.",
        ),
        "N10": lambda: propose_script(
            n, search_query="sync \"Too Many Requests\" 429 importar notas", compare=[num["E12"]],
            labels=["bug", "duplicate", "area:api"],
            comment=(f"Gracias por reportarlo. Parece el mismo problema que #{num['E12']}: la API "
                     "responde 429 al sincronizar muchas notas y sync no reintenta. Cerramos este issue "
                     "para seguir la conversación allá. Si ves una diferencia, avisanos y lo reabrimos."),
            close=True, duplicate_of=num["E12"], confidence=0.85,
            rationale=f"Redactado distinto, pero mismo síntoma (Too Many Requests al sincronizar muchas "
                      f"notas, hay que repetir el comando) y componente que #{num['E12']}.",
        ),
    }
    if key not in scripts:
        raise KeyError(f"No hay guion para {key}: solo para los issues nuevos N01–N10.")
    return scripts[key]()


_ISSUE_NUMBER = re.compile(r"#(\d+)")


class SeedScriptedDecider:
    """Decider fake por run: en la primera llamada toma el número del issue del mensaje de
    usuario y sigue el guion de `script_for`. Sin guion para ese issue, termina sin
    proponer (el servicio lo marca `failed`, igual que un modelo que no usa una tool)."""

    def __init__(self):
        self._inner: ScriptedDecider | None = None
        self._by_number = {number: key for key, number in seed_numbers().items()}

    def __call__(self, user_message: str, observations: list[ToolResult]) -> AgentDecision:
        if self._inner is None:
            match = _ISSUE_NUMBER.search(user_message)
            key = self._by_number.get(int(match.group(1))) if match else None
            try:
                script = script_for(key, seed_numbers()) if key else None
            except KeyError:
                script = None
            if script is None:
                return AgentDecision(action="final", final_answer=json.dumps(
                    {"error": "sin_guion", "mensaje": "El modo fake solo tiene guiones para #21–#30."},
                    ensure_ascii=False))
            self._inner = ScriptedDecider(script)
        return self._inner(user_message, observations)
