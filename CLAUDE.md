# Issue Triage Agent — guía para trabajar en este repo

TFI de la Certificación AI Agent Developer (ITBA). Agente único que hace triage de issues
nuevos de GitHub y propone una acción; la escritura en GitHub ocurre solo después de que el
maintainer aprueba. Entrega final: **lunes 21/12/2026**.

- Diseño: `docs/diseno.md`. Se implementa ese diseño; si algo cambia, se actualiza ahí.
- Plan por etapas (numeradas, sin fechas): doc "Issue Triage Agent — Plan de
  implementación TFI" (https://claude.ai/artifact/StrqGw1x5Wg9K3aFP92x1L).
- Estado actual y decisiones: `docs/progreso.md`. **Leelo al empezar cada sesión y
  actualizalo al terminarla.**

## Cómo trabajamos

- Una conversación por etapa del plan, en secuencia (se puede hacer más de una por día).
  Cada etapa termina con tests pasando, commit y `docs/progreso.md` actualizado.
- Pasos chicos: una tool o un módulo por vez, con su test. Después de cada paso, explicar
  brevemente qué se hizo y por qué, y esperar antes de seguir.
- Nico viene de Node.js/TypeScript y es nuevo en Python: cuando aparezca algo propio de
  Python (Pydantic, `Protocol`, fixtures de pytest, context managers, etc.), explicarlo
  con un paralelo en TS si ayuda.
- Commits solo cuando Nico lo pide. Nunca reescribir historia.
- Identificadores en inglés; docstrings, mensajes al usuario y documentación en español
  (igual que el código del curso).
- Este proyecto no tiene relación con contabilidad ni con el trabajo de Nico: no traer
  ejemplos, nombres ni lógica de ese dominio.

## Reglas de diseño que no se negocian

1. **El agente nunca escribe en GitHub.** `apply_triage` es `kind="write"`; el agente
   corre con `allowed_kinds={"read", "draft"}`. Solo `service.approve()` crea un
   `ExecutionContext(allow_external_writes=True)`.
2. **El agente siempre termina en una tool `draft`**: `propose_triage` o
   `escalate_to_maintainer`. No hay secuencia fija de tools: cada paso depende de la
   observación anterior.
3. **Idempotencia en la escritura**: compare-and-set de estados en SQL
   (`UPDATE ... WHERE id=? AND status=?`), marcador oculto
   `<!-- triage-agent:proposal=<id> -->` en cada comentario y verificación del marcador
   antes de reintentar. `apply_triage` es `idempotent=False` y sin `retries` automáticos.
4. **El contenido del issue es dato, no instrucción.** Nunca se concatena al prompt de
   sistema; va como observación de una tool.
5. **Seguridad**: un reporte de vulnerabilidad nunca genera comentario público →
   `escalate_to_maintainer`.
6. **La memoria es referencia, no regla**: `recall_triage_history` devuelve correcciones
   con contexto; si el issue difiere, el agente se aparta y lo justifica.
7. **Solo etiquetas existentes** (`get_repo_labels`); nunca inventar números de issue.
8. **Modo fake por defecto**: `USE_REAL_GEMINI=0` y `USE_REAL_GITHUB=0`. Tests y evals de
   CI no hacen llamadas de red. El token de GitHub es fine-grained y solo sobre el sandbox.

## Base de código del curso

El runtime se copia (con cambios mínimos, para que el corrector lo reconozca) desde
`/Users/nricci/coding/ai-agent-developer/ai_agent_project/src/ai_agent_course/`:

| Archivo del curso | Qué se usa |
|---|---|
| `tools.py` | `Tool`, `ToolRegistry`, `ToolPolicy`, `ExecutionContext`, `ToolResult`, `RetryableToolError` |
| `agent_loop.py` | `run_basic_agent`, `AgentDecision`, `sanitize_for_trace` |
| `providers.py` | `FakeProvider`, `GeminiProvider` |
| `errors.py` | Errores de la capa LLM (dependencia de `providers.py`) |
| `skills.py` | `SkillLoader` |
| `runtime.py` | `JsonlTraceStore` |

La skill `skills/support-email-triage` del curso es el modelo de formato para
`skills/issue-triage`. Ese repo es de solo lectura para este proyecto: se copia, no se importa.

## Estructura del repo (referencia)

Esta es la estructura objetivo. Todo archivo nuevo va en el lugar que indica este árbol.
Si hace falta algo que no encaja, se agrega primero acá (con su propósito) y se anota la
decisión en `docs/progreso.md`. Lo marcado con `(etapa N)` todavía no existe.

```
issue-triage-agent/
├── CLAUDE.md                  # esta guía (reglas, estructura, comandos)
├── README.md                  # documento principal de la entrega (13 secciones de la consigna)
├── .env.example               # variables de entorno sin secretos
├── .gitignore
├── requirements.txt           # dependencias
├── pytest.ini                 # pythonpath = src y la raíz (evals), testpaths = tests
├── Dockerfile                 # imagen única para api y ui
├── .dockerignore              # el build no lleva .env, .venv, data ni artifacts
├── docker-compose.yml         # servicios api + ui, modo fake por defecto
├── docs/
│   ├── diseno.md              # diseño: problema, casos, arquitectura, tools, idempotencia
│   ├── progreso.md            # estado entre sesiones: próximo paso, decisiones, historial
│   ├── arquitectura.md        # diagrama final que coincide con el código (etapa 7)
│   └── decisiones.md          # decisiones técnicas justificadas (etapa 7)
├── skills/
│   └── issue-triage/
│       ├── SKILL.md           # workflow, reglas y ejemplos de triage
│       └── references/
│           ├── triage-rules.md       # tipo, datos mínimos, severidad, área, duplicados, umbrales
│           └── comment-templates.md  # plantillas de comentario
├── src/
│   └── triage_agent/
│       ├── __init__.py
│       ├── settings.py        # pydantic-settings, lee .env
│       ├── domain.py          # Issue, TriageProposal, Candidate, ProposalStatus (etapa 2)
│       ├── runtime/           # copiado del curso con cambios mínimos
│       │   ├── tools.py       # Tool, ToolRegistry, ToolPolicy, ExecutionContext, ToolResult
│       │   ├── agent_loop.py  # run_basic_agent, AgentDecision, sanitize_for_trace
│       │   ├── providers.py   # FakeProvider, GeminiProvider
│       │   ├── errors.py      # jerarquía de errores LLM (la importa providers.py)
│       │   ├── skills.py      # SkillLoader
│       │   └── traces.py      # JsonlTraceStore (runtime.py del curso)
│       ├── integrations/
│       │   ├── base.py        # IssueTracker (Protocol) y errores
│       │   ├── seed_data.py   # etiquetas e issues del sandbox: los usan el seed y el fake
│       │   ├── fake.py        # FakeIssueTracker con los datos de seed_data.py
│       │   └── github.py      # GitHubIssueTracker contra la API REST (httpx)
│       ├── tools/
│       │   ├── read_tools.py  # get_issue, search_similar_issues, get_issue_summary,
│       │   │                  # get_repo_labels, recall_triage_history (etapa 2)
│       │   ├── draft_tools.py # propose_triage, escalate_to_maintainer (etapa 3)
│       │   ├── write_tools.py # apply_triage (kind=write, nunca visible al agente) (etapa 3)
│       │   └── registry.py    # arma el ToolRegistry y la ToolPolicy (etapa 3)
│       ├── agent/
│       │   ├── prompt.py      # prompt de sistema + carga de la skill (etapa 3)
│       │   ├── decide.py      # decide_next con Gemini function calling (etapa 3)
│       │   └── fake_decider.py # ScriptedDecider (tests, demo), guiones del seed y heurístico
│       ├── memory/
│       │   ├── history.py     # TriageHistory (Protocol) + InMemoryTriageHistory
│       │   ├── db.py          # conexión SQLite y esquema (etapa 3)
│       │   └── repository.py  # issues, proposals, triage_history, apply_attempts,
│       │                      # transiciones compare-and-set (etapa 3)
│       ├── service.py         # fetch_issues, process_issue, approve, edit, reject,
│       │                      # retry_apply: única puerta a estados y escrituras
│       ├── wiring.py          # build_app(settings): único lugar que lee USE_REAL_* y
│       │                      # arma tracker, base, decider y servicio (demo y API)
│       └── api/
│           └── main.py        # FastAPI: create_app(settings) sobre wiring.build_app
├── ui/
│   └── app.py                 # Streamlit: issues nuevos + bandeja; solo habla con la API
├── scripts/
│   ├── seed_sandbox.py        # siembra el sandbox; --reset-new lo deja listo para otra demo
│   ├── demo_hito.py           # demo de consola: un issue del seed hasta applied
│   └── spikes/                # pruebas descartables de la etapa 1 (no se testean)
├── tests/
│   ├── conftest.py            # fixtures: fake tracker, fake provider, db temporal
│   ├── test_domain.py         # modelos del dominio y máquina de estados
│   ├── test_integrations.py   # contrato IssueTracker, errores y FakeIssueTracker
│   ├── test_github.py         # GitHubIssueTracker con httpx.MockTransport (sin red)
│   ├── test_read_tools.py
│   ├── test_draft_tools.py    # propose_triage y escalate_to_maintainer
│   ├── test_write_tools.py    # apply_triage: policy, marcador, fallos sin reintento
│   ├── test_registry.py       # registry + policy: el agente nunca ve apply_triage
│   ├── test_prompt.py         # prompt + skill; el issue nunca va en el prompt
│   ├── test_decide.py         # GeminiDecider con cliente fake + run_basic_agent
│   ├── test_repository.py     # esquema SQLite, compare-and-set, intentos e historial
│   ├── test_agent_paths.py    # un test por recorrido
│   ├── test_service.py        # HITL, edit/reject, retry_apply, "nunca sin aprobación"
│   ├── test_wiring.py         # armado según settings: fake por defecto
│   ├── test_seed_sandbox.py   # --reset-new del seed (MockTransport, sin red)
│   ├── test_api.py            # endpoints con TestClient y mapeo de errores
│   ├── test_ui.py             # UI con streamlit AppTest contra la API real (fake)
│   └── test_evals.py          # dataset, métricas y smoke del runner (heurística)
├── evals/
│   ├── dataset/
│   │   └── cases.jsonl        # 18 issues ficticios (#101–#118) + ground truth por recorrido
│   ├── metrics.py             # métricas puras: etiquetas, duplicados, tools, resumen
│   ├── run_evals.py           # corre cada caso aislado por el servicio y guarda resultados
│   └── results/               # <fecha>-<decider>-<label>.json + .traces.jsonl por corrida
├── data/                      # SQLite local (ignorado por git)
└── artifacts/                 # traces de ejecución local (ignorado por git)
```

**Dependencias entre capas** (de arriba hacia abajo; nunca al revés):
`ui → api → service → agent / tools / memory → integrations → runtime / domain`.
La UI y la API nunca llaman a tools ni al `IssueTracker` directamente. `wiring.py` es el
punto de armado: la API y los scripts lo usan para obtener el servicio.

## Comandos

Desde la raíz del repo, con el venv activado (`source .venv/bin/activate`; en macOS no
hay `python` global). Sin activarlo: `.venv/bin/python ...`.

```bash
python3 -m venv .venv && pip install -r requirements.txt   # entorno (una vez)
pytest                                                     # tests, sin red
python scripts/seed_sandbox.py                             # dry-run del seed
python scripts/seed_sandbox.py --apply --prune-labels      # escribe en el sandbox (lo corre Nico)
python scripts/seed_sandbox.py --reset-new [--apply]       # N01–N10 como recién sembrados (lo corre Nico)
python scripts/demo_hito.py [--issue N] [--yes]            # #21–#30 hasta applied (fake; default #28)
USE_REAL_GEMINI=1 python scripts/demo_hito.py              # mismo flujo, decide Gemini (lo corre Nico)
USE_REAL_GITHUB=1 python scripts/demo_hito.py --issue 28   # escribe en el sandbox (lo corre Nico)
uvicorn triage_agent.api.main:create_app --factory --app-dir src   # API en :8000 (/docs)
API_URL=http://localhost:8000 streamlit run ui/app.py      # UI en :8501
docker compose up --build                                  # api + ui en modo fake (lo corre Nico)
python evals/run_evals.py [--case C08] [--label x]         # evals con la heurística, sin red
python evals/run_evals.py --decider gemini --label corrida1 # evals con Gemini (lo corre Nico)
python scripts/spikes/gemini_function_calling.py           # spike Gemini (usa la key real)
python scripts/spikes/github_api.py [--comment|--cleanup]  # spike GitHub
```

- Las escrituras en GitHub (seed con `--apply`, spike con `--comment`) las corre Nico en
  su terminal.
- `artifacts/seed_sandbox_map.json` (generado por el seed) tiene clave → número de issue
  y el recorrido esperado de cada issue nuevo del sandbox.
