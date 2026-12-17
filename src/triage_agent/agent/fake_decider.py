"""Deciders sin modelo, para el modo fake (`USE_REAL_GEMINI=0`).

`ScriptedDecider` devuelve una secuencia fija de tool calls y respeta el mismo contrato que
`GeminiDecider`: si la última observación es una tool draft con éxito, devuelve `final`.
Lo usan los tests del servicio y la demo del hito. No decide nada: el guion ya dice qué
tool llamar; lo que se prueba es todo lo demás (loop, registry, policy, base, servicio).

`SeedScriptedDecider` elige el guion de `script_for` según el número de issue del mensaje
de usuario: es el decider del modo fake que arma `wiring.py` (demo y API sin key). Como el
sandbox tiene los mismos números que el seed, también sirve con GitHub real.

`HeuristicDecider` es el respaldo para issues sin guion (por ejemplo, uno creado a mano en
el sandbox durante la demo, sin key de Gemini): reglas de palabras clave de
`triage-rules.md`, sin LLM. Es conservador a propósito: escala ante cualquier señal de
seguridad, nunca cierra (no confirma duplicados, solo los menciona) y no pone severidad.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence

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
    usuario y sigue el guion de `script_for`. Sin guion para ese issue usa `fallback` (en
    `wiring.py`, `HeuristicDecider`); sin fallback, termina sin proponer (el servicio lo
    marca `failed`, igual que un modelo que no usa una tool)."""

    def __init__(self, fallback: Callable[[], Callable] | None = None):
        self._inner: Callable | None = None
        self._fallback = fallback
        self._by_number = {number: key for key, number in seed_numbers().items()}

    def __call__(self, user_message: str, observations: list[ToolResult]) -> AgentDecision:
        if self._inner is None:
            match = _ISSUE_NUMBER.search(user_message)
            key = self._by_number.get(int(match.group(1))) if match else None
            try:
                script = script_for(key, seed_numbers()) if key else None
            except KeyError:
                script = None
            if script is None and self._fallback is not None:
                self._inner = self._fallback()
                return self._inner(user_message, observations)
            if script is None:
                return AgentDecision(action="final", final_answer=json.dumps(
                    {"error": "sin_guion", "mensaje": "El modo fake solo tiene guiones para #21–#30."},
                    ensure_ascii=False))
            self._inner = ScriptedDecider(script)
        return self._inner(user_message, observations)


# --- Heurística sin LLM ------------------------------------------------------------------

# Seguridad: un dato sensible + una señal de exposición, o una palabra inequívoca. "token"
# solo no alcanza (N03 habla del token y no es un problema de seguridad).
_SECURITY_TERMS = re.compile(
    r"vulnerab|exploit|\bcve\b|\bxss\b|csrf|inyecci[oó]n sql|sql injection|acceso indebido"
    r"|escalada de privilegios", re.IGNORECASE)
_SECRET = re.compile(r"\b(token|contrase[nñ]a|password|credencial(es)?|secret|api key|clave)\b", re.IGNORECASE)
_EXPOSED = re.compile(
    r"\blogs?\b|expuest|filtr|texto plano|se imprime|visible|p[uú]blic|cualquiera", re.IGNORECASE)

_QUESTION = re.compile(r"[¿?]|^(c[oó]mo|se puede|es posible|hay forma)\b", re.IGNORECASE)
_FEATURE = re.compile(
    r"ser[ií]a bueno|estar[ií]a bueno|me gustar[ií]a|^poder\b|\bagregar\b|\bpermitir\b"
    r"|soporte para|propuesta|feature request", re.IGNORECASE)
_BUG = re.compile(
    r"\berror\b|\bfalla|no funciona|no anda|se cierra|se rompe|se corta|crash|excepci[oó]n"
    r"|traceback|no guarda|no encuentra|se pierde|repetid|duplicad|expira", re.IGNORECASE)

_AREAS = {
    "area:auth": re.compile(r"\blogin\b|sesi[oó]n|contrase[nñ]a|password|permisos|autentic", re.IGNORECASE),
    "area:cli": re.compile(r"`pocketlog|\bcli\b|\bcomando|terminal|\bflags?\b", re.IGNORECASE),
    "area:ui": re.compile(r"app web|pantalla|bot[oó]n|navegador|estilos?\b|firefox|chrome|safari", re.IGNORECASE),
    "area:api": re.compile(r"\bapi\b|\bsync\b|sincroniz|endpoint|\b429\b|too many requests|servidor", re.IGNORECASE),
    "area:docs": re.compile(r"documentaci[oó]n|readme|\bdocs\b", re.IGNORECASE),
}
_MAX_AREAS = 2

# Datos mínimos de un bug (triage-rules.md): si faltan dos o más → needs-info.
_BUG_DATA = {
    "los pasos para reproducirlo": re.compile(r"pasos|^\s*1\.", re.IGNORECASE | re.MULTILINE),
    "qué esperabas y qué pasa": re.compile(r"esperad|observad", re.IGNORECASE),
    "la versión de pocketlog": re.compile(r"\bv?\d+\.\d+(\.\d+)?\b"),
    "el sistema operativo o navegador": re.compile(
        r"ubuntu|linux|macos|windows|android|\bios\b|firefox|chrome|safari", re.IGNORECASE),
}

_TYPE_LABEL = {"bug": "bug", "feature": "enhancement", "question": "question", "unclear": "needs-info"}
_HEURISTIC = "[Heurística sin LLM]"


def classify(title: str, body: str) -> dict:
    """Clasifica un issue con las palabras clave de `triage-rules.md`. Función pura (se testea sola).

    Devuelve `{"escalate": True, "rationale": ...}` o los campos de una propuesta.
    El contenido del issue solo se busca con regex: nunca se ejecuta ni se obedece (regla 4).
    """
    text = f"{title}\n{body}"
    if _SECURITY_TERMS.search(text) or (_SECRET.search(text) and _EXPOSED.search(text)):
        return {"escalate": True, "rationale": (
            f"{_HEURISTIC} Posible problema de seguridad (dato sensible expuesto o vulnerabilidad): "
            "se deriva al maintainer sin comentario público.")}

    if _QUESTION.search(title) and not _BUG.search(text):
        issue_type = "question"
    elif _FEATURE.search(text) and not _BUG.search(title):
        issue_type = "feature"
    elif _BUG.search(text):
        issue_type = "bug"
    else:
        issue_type = "unclear"

    labels = [_TYPE_LABEL[issue_type]]
    labels += [area for area, pattern in _AREAS.items() if pattern.search(text)][:_MAX_AREAS]
    comment, confidence = None, 0.6
    reasons = [f"tipo {issue_type} por palabras clave"]

    if issue_type == "bug":
        missing = [name for name, pattern in _BUG_DATA.items() if not pattern.search(body)]
        if len(missing) >= 2:
            labels.append("needs-info")
            comment = ("¡Gracias por el reporte! Para poder reproducirlo necesitamos:\n"
                       + "\n".join(f"- {item}" for item in missing)
                       + "\nMientras tanto lo marcamos como `needs-info`.")
            reasons.append(f"faltan {len(missing)} datos mínimos")
    elif issue_type == "question":
        comment = ("¡Gracias por la consulta! Revisá la documentación de pocketlog; si después de "
                   "leerla el problema sigue, contanos qué probaste.")
    elif issue_type == "unclear":
        confidence = 0.4
        comment = ("Gracias por abrir el issue. Para entender mejor el caso: ¿qué estabas haciendo, "
                   "qué esperabas que pasara y qué pasó? Si podés, sumá la versión y el sistema operativo.")
        reasons.append("sin síntoma ni componente claros")

    return {
        "escalate": False, "issue_type": issue_type, "labels": labels, "comment": comment,
        "confidence": confidence,
        "rationale": f"{_HEURISTIC} {'; '.join(reasons)}. Sin severidad: la decide el maintainer.",
    }


class HeuristicDecider:
    """Decider sin LLM para issues sin guion: get_issue → (escalar) o buscar + etiquetas → proponer.

    Mismo contrato que `GeminiDecider`. Nunca cierra ni marca duplicado: si la búsqueda trae
    candidatos, los nombra en la justificación (la bandeja los muestra) y deja el issue abierto.
    """

    def __init__(self):
        self._issue: dict | None = None
        self._plan: dict | None = None
        self._step = 0

    def __call__(self, user_message: str, observations: list[ToolResult]) -> AgentDecision:
        if observations and observations[-1].ok and observations[-1].metadata.get("terminal"):
            return AgentDecision(action="final", final_answer=observations[-1].content)
        if observations and not observations[-1].ok:
            return _stop("tool_error", observations[-1].content)

        self._step += 1
        if self._step == 1:
            match = _ISSUE_NUMBER.search(user_message)
            if not match:
                return _stop("sin_numero", "El mensaje no trae un número de issue.")
            return _tool("get_issue", issue_number=int(match.group(1)))

        if self._step == 2:
            self._issue = json.loads(observations[-1].content)["issue"]
            self._plan = classify(self._issue["title"], self._issue["body"])
            if self._plan["escalate"]:
                return _tool("escalate_to_maintainer", issue_number=self._issue["number"],
                             reason="security", rationale=self._plan["rationale"])
            return _tool("search_similar_issues", issue_number=self._issue["number"],
                         query=self._issue["title"])

        if self._step == 3:
            candidates = json.loads(observations[-1].content).get("candidates", [])
            if candidates:
                numbers = ", ".join(f"#{c['number']}" for c in candidates[:3])
                self._plan["rationale"] += (f" Candidatos parecidos: {numbers}; no se cierra: la "
                                            "heurística no confirma duplicados.")
            return _tool("get_repo_labels")

        if self._step == 4:
            valid = {label["name"] for label in json.loads(observations[-1].content)["labels"]}
            plan = self._plan
            return _tool("propose_triage", issue_number=self._issue["number"],
                         issue_type=plan["issue_type"],
                         labels=[name for name in plan["labels"] if name in valid],
                         comment=plan["comment"], close=False, duplicate_of=None,
                         confidence=plan["confidence"], rationale=plan["rationale"])

        return _stop("sin_pasos", "La heurística no tiene más pasos.")


def _tool(name: str, **arguments) -> AgentDecision:
    return AgentDecision(action="tool", tool_name=name, arguments=arguments)


def _stop(error: str, message: str) -> AgentDecision:
    return AgentDecision(action="final", final_answer=json.dumps(
        {"error": error, "mensaje": message}, ensure_ascii=False))
