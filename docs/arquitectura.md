# Arquitectura — Issue Triage Agent

Cómo está armado el sistema **tal como está en el código** (verificado contra `src/` al
cierre de la etapa 7). Cada caja nombra el archivo real. Las razones de cada elección
están en [`decisiones.md`](decisiones.md).

## 1. Capas y armado

Las dependencias van de arriba hacia abajo, nunca al revés. La UI solo habla HTTP con la
API; la API solo traduce HTTP ↔ `TriageService`; nadie fuera del servicio toca tools ni el
`IssueTracker` para escribir.

```mermaid
flowchart TB
    M([Maintainer])

    subgraph UI_L["ui"]
        UI["ui/app.py<br/>Streamlit: Issues nuevos + Bandeja<br/>(solo httpx → API_URL)"]
    end

    subgraph API_L["api"]
        API["api/main.py<br/>FastAPI create_app(settings)<br/>errores → 404 / 409 / 422 · Lock"]
    end

    WIRE["wiring.py<br/>build_app(settings) → TriageApp<br/>único lugar que lee USE_REAL_*"]

    subgraph SVC_L["service"]
        SVC["service.py · TriageService<br/>fetch_issues · process_issue · approve<br/>edit · reject · retry_apply"]
    end

    subgraph MID["agent / tools / memory"]
        direction LR
        AG["agent/<br/>prompt.py · decide.py<br/>fake_decider.py"]
        TL["tools/<br/>read_tools.py · draft_tools.py<br/>write_tools.py · registry.py"]
        MEM["memory/<br/>db.py · repository.py<br/>history.py"]
    end

    subgraph INT_L["integrations"]
        direction LR
        BASE["base.py<br/>IssueTracker (Protocol)"]
        FAKE["fake.py<br/>FakeIssueTracker<br/>(seed_data.py)"]
        GH["github.py<br/>GitHubIssueTracker (httpx)"]
    end

    subgraph RT_L["runtime / domain"]
        direction LR
        RT["runtime/ (copiado del curso)<br/>tools.py · agent_loop.py · providers.py<br/>skills.py · traces.py · errors.py"]
        DOM["domain.py<br/>Issue · Candidate · TriageProposal<br/>ProposalStatus"]
    end

    SK[["skills/issue-triage/<br/>SKILL.md + references/"]]
    DB[("SQLite<br/>data/triage.sqlite<br/>o :memory: en modo fake")]
    TR[("Trazas JSONL<br/>artifacts/traces.jsonl")]
    GHAPI[("GitHub REST API<br/>repo sandbox")]
    GEM[("Gemini API<br/>function calling")]

    M --> UI -->|HTTP| API
    API -->|build_app| WIRE
    WIRE -->|arma| SVC
    WIRE -.->|elige fake / real| FAKE & GH
    WIRE -.->|elige decider| AG
    SVC --> AG & TL & MEM
    TL --> BASE & MEM
    FAKE & GH -.->|cumplen| BASE
    AG --> RT
    TL --> RT
    SVC --> DOM
    AG -->|SkillLoader| SK
    MEM --> DB
    SVC -->|JsonlTraceStore| TR
    GH --> GHAPI
    AG -->|GeminiDecider| GEM
```

**Qué arma `wiring.build_app(settings)`** (`src/triage_agent/wiring.py`):

| Pieza | `USE_REAL_*=0` (por defecto) | `USE_REAL_*=1` |
|---|---|---|
| Tracker (`USE_REAL_GITHUB`) | `FakeIssueTracker.from_seed()`: los 30 issues de `seed_data.py` | `GitHubIssueTracker.from_settings()` sobre `GITHUB_REPO` |
| Base | `:memory:` (vive y muere con el fake) | `DATABASE_PATH` (`data/triage.sqlite`) |
| Decider (`USE_REAL_GEMINI`) | `SeedScriptedDecider` (guiones de N01–N10) con `HeuristicDecider` de respaldo | `GeminiDecider` (`build_gemini_decider`), uno nuevo por run |
| Trazas | `TRACES_PATH` (`artifacts/traces.jsonl`) | igual |

La API (`create_app`) y la demo de consola (`scripts/demo_hito.py`) obtienen el servicio
de ahí; las evals (`evals/run_evals.py`) arman su propio `TriageService` por caso con
`FakeIssueTracker` y base en memoria, y reutilizan `build_decider_factory` para Gemini.

## 2. El agente: loop, registry y policy

El loop es `run_basic_agent` del curso, sin cambios (`runtime/agent_loop.py`). Lo que
cambia entre modo fake y real es solo quién decide (`decide_next`).

```mermaid
flowchart LR
    subgraph SVC["service.py · process_issue"]
        CTX["agent_context(run_id)<br/>tools/registry.py<br/>role=support_agent<br/>allow_external_writes=False"]
        PR["build_system_prompt()<br/>agent/prompt.py<br/>base + SKILL.md + 2 referencias"]
        UM["build_user_message(n)<br/>solo el número del issue"]
    end

    subgraph LOOP["runtime/agent_loop.py · run_basic_agent"]
        D["decide_next<br/>(Decide)"]
        A["registry.run(call, context, policy)<br/>(Act)"]
        O["ToolResult<br/>(Observe)"]
        D -->|AgentDecision tool| A --> O -->|observaciones| D
        D -->|final| FIN(["stop_reason"])
    end

    subgraph DEC["deciders (mismo contrato)"]
        GD["GeminiDecider<br/>agent/decide.py<br/>mode=ANY · temp 0"]
        SD["SeedScriptedDecider<br/>+ HeuristicDecider<br/>agent/fake_decider.py"]
    end

    subgraph REG["tools/registry.py · build_registry + ToolPolicy del curso"]
        R1["read (retries=1, 25 s)<br/>get_issue · search_similar_issues<br/>get_issue_summary · get_repo_labels<br/>recall_triage_history"]
        R2["draft (terminales)<br/>propose_triage · escalate_to_maintainer<br/>→ validate_proposal"]
        R3["write · visible_roles={admin}<br/>apply_triage<br/>idempotent=False · retries=0"]
    end

    CTX --> LOOP
    PR --> DEC
    UM --> LOOP
    D -.-|usa| GD
    D -.-|usa| SD
    A --> R1 & R2
    A -.-x|"Policy lo filtra: el agente no lo ve"| R3
```

- **Qué ve el agente.** `registry.function_declarations(context=agent_context(...),
  policy=ToolPolicy())` devuelve solo las 5 `read` y las 2 `draft`. `apply_triage` es
  `kind="write"` con `visible_roles={"admin"}` y el contexto del agente no tiene
  `allow_external_writes`: no aparece en las declaraciones ni se puede ejecutar aunque el
  modelo lo pida (`tests/test_registry.py`, `tests/test_agent_paths.py`).
- **Final del run (regla 2).** Una tool draft con éxito devuelve
  `metadata["terminal"]=True`; el decider responde `final` y el loop corta. Si la draft
  falla (etiqueta inexistente, duplicado incompleto), el error vuelve al modelo como
  observación y corrige. Si el run termina sin draft, el servicio lo marca `failed`.
- **Límites.** `AGENT_MAX_STEPS=10`, `AGENT_MAX_TOOL_CALLS=8`, `AGENT_MAX_SECONDS=60`
  (`settings.py`), aplicados por `run_basic_agent`.
- **`GeminiDecider`** adapta la conversación por turnos de Gemini al contrato de un paso
  por llamada: encola las tools pedidas en paralelo (las draft al final), devuelve una por
  paso y manda todas las respuestas juntas en el turno siguiente. Guarda tokens y llamadas
  en `stats` para la traza y las evals.
- **El issue es dato (regla 4).** `build_system_prompt()` no recibe nada del issue; el
  mensaje de usuario lleva solo el número. Título, cuerpo y comentarios llegan como
  observación de `get_issue`.

### Tools

| Tool | Archivo | Kind | Qué hace |
|---|---|---|---|
| `get_issue` | `tools/read_tools.py` | read | Issue completo con comentarios |
| `search_similar_issues` | `tools/read_tools.py` | read | Query con `OR` (≤ 6 términos), excluye el propio issue, hasta 5 `Candidate` |
| `get_issue_summary` | `tools/read_tools.py` | read | Un candidato concreto, para comparar |
| `get_repo_labels` | `tools/read_tools.py` | read | Etiquetas existentes (regla 7), con caché de 5 min |
| `recall_triage_history` | `tools/read_tools.py` | read | Correcciones del maintainer (`TriageHistory`, la cumple `TriageRepository`) |
| `propose_triage` | `tools/draft_tools.py` | draft | `validate_proposal` → `save_proposal` (`processing` → `pending_review`) |
| `escalate_to_maintainer` | `tools/draft_tools.py` | draft | `save_escalation` (`processing` → `escalated`), sin acción pública |
| `apply_triage` | `tools/write_tools.py` | write | Etiquetas → comentario con marcador (si no está) → cierre como duplicado |

## 3. Máquina de estados de un triage

Una fila de `proposals` por triage. Los estados y transiciones son exactamente
`ProposalStatus` y `ALLOWED_TRANSITIONS` de `src/triage_agent/domain.py`; cada transición
la hace `TriageRepository.transition()` con compare-and-set
(`UPDATE proposals SET status=? ... WHERE id=? AND status=?`).

```mermaid
stateDiagram-v2
    [*] --> fetched: fetch_issues
    fetched --> processing: process_issue
    processing --> pending_review: propose_triage OK
    processing --> escalated: escalate_to_maintainer OK
    processing --> failed: excepción o run sin draft
    pending_review --> approved: approve / edit
    pending_review --> rejected: reject (nota)
    approved --> applying: _apply
    applying --> applied: apply_triage OK
    applying --> apply_failed: apply_triage con error
    apply_failed --> applying: retry_apply (manual)
    applied --> [*]
    rejected --> [*]
    escalated --> [*]
    failed --> [*]: el issue se vuelve a traer
```

- `fetched`, `processing`, `pending_review`, `approved`, `applying` y `apply_failed` son
  *activos*: un índice único parcial (`one_active_proposal_per_issue`, `memory/db.py`)
  impide dos triages activos del mismo issue.
- `edit` guarda contenido y estado en un solo UPDATE (`save_edit`, `pending_review` →
  `approved`) y después aplica igual que `approve`.
- `failed` es final para esa fila, pero `fetch_issues` vuelve a traer el issue y abre una
  fila nueva.

## 4. Secuencia de un triage

```mermaid
sequenceDiagram
    autonumber
    actor M as Maintainer
    participant UI as ui/app.py
    participant API as api/main.py
    participant S as service.py
    participant L as run_basic_agent
    participant D as Decider
    participant T as Tools (registry)
    participant DB as repository.py (SQLite)
    participant GH as IssueTracker

    M->>UI: Traer issues nuevos
    UI->>API: POST /issues/fetch
    API->>S: fetch_issues()
    S->>GH: list_open_issues()
    S->>DB: save_issue + create_proposal → fetched

    M->>UI: Procesar
    UI->>API: POST /proposals/{id}/process
    API->>S: process_issue(id)
    S->>DB: transition fetched → processing
    S->>L: mensaje con el número, agent_context (read + draft)
    loop Decide → Act → Observe (sin secuencia fija)
        L->>D: decide_next(observaciones)
        D-->>L: tool + args
        L->>T: get_issue / search_similar_issues / get_issue_summary / get_repo_labels / recall_triage_history
        T->>GH: lecturas
        T-->>L: ToolResult
    end
    L->>T: propose_triage o escalate_to_maintainer
    T->>DB: validate_proposal + save_proposal → pending_review<br/>(o save_escalation → escalated)
    S->>DB: save_candidates · trazas JSONL
    Note over GH: Nada se escribió en GitHub hasta acá

    alt Aprobar
        M->>UI: Aprobar y aplicar
        UI->>API: POST /proposals/{id}/approve
        API->>S: approve(id): pending_review → approved
    else Editar
        M->>UI: Guardar cambios y aplicar (nota)
        UI->>API: POST /proposals/{id}/edit
        API->>S: edit(id, cambios, nota): validate_proposal + save_edit → approved<br/>+ corrección en triage_history
    else Rechazar
        M->>UI: Rechazar (nota)
        UI->>API: POST /proposals/{id}/reject
        API->>S: reject: pending_review → rejected + triage_history (fin, sin escribir)
    end
    Note over S,GH: Solo aprobar y editar siguen a la aplicación

    S->>DB: approved → applying · start_apply_attempt
    S->>T: apply_triage con ExecutionContext(role=admin, allow_external_writes=True)
    T->>GH: add_labels
    T->>GH: get_issue: ¿marcador ya está?
    T->>GH: add_comment (con marcador) si no estaba
    T->>GH: close_issue(duplicate) si es duplicado
    T-->>S: ToolResult (done / skipped / failed_step)
    S->>DB: applying → applied o apply_failed

    opt apply_failed
        M->>UI: Reintentar
        UI->>API: POST /proposals/{id}/retry
        API->>S: retry_apply: apply_failed → applying → apply_triage otra vez
    end
```

`service._apply` es el único lugar del código que crea un `ExecutionContext` con
`allow_external_writes=True` (regla 1).

## 5. Datos y trazas

| Tabla (`memory/db.py`) | Qué guarda |
|---|---|
| `issues` | Foto del issue al traerlo (título, cuerpo, autor) para la bandeja |
| `proposals` | Un triage: estado, `run_id`, propuesta o escalado, `error`, `review_note`, `candidates` (JSON) |
| `triage_history` | Correcciones del maintainer (editar o rechazar) que lee `recall_triage_history` |
| `apply_attempts` | Cada intento de `apply_triage` (inicio, fin, ok, error) |

Cada run deja en `artifacts/traces.jsonl` (`runtime/traces.py`, `JsonlTraceStore`) los
eventos `run_start` (skill y tools visibles), decisiones y observaciones del loop
(sanitizadas), `run_end` (estado, `stop_reason`, tools, tokens) y, en la revisión, `edit`,
`reject` y `apply`. Las evals guardan sus trazas al lado del resultado, en
`evals/results/<fecha>-<decider>-<label>.traces.jsonl`.

## 6. Despliegue

`Dockerfile` arma una sola imagen (`python:3.14-slim`, usuario sin privilegios);
`docker-compose.yml` levanta dos servicios con ella: `api` (uvicorn en `:8000`, con
healthcheck en `/health`) y `ui` (streamlit en `:8501`, `API_URL=http://api:8000`, espera
a que la API esté sana). Sin `.env` todo corre en modo fake.
