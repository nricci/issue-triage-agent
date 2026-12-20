# Progreso de implementación

Registro corto para retomar el trabajo entre sesiones. Al terminar cada sesión:
qué quedó hecho, qué se decidió y qué sigue. Lo más nuevo, arriba.

## Próximo paso

**Etapa 8 — Entrega.** El repo queda en su versión final (tag `v1.0-tfi`). Falta solo lo que
va fuera del repo: subir `docs/entrega/TFI-Issue-Triage-Agent-Nicolas-Ricci.pdf` al campus,
con el link al repo en el campo de texto (límite: lunes 21/12/2026, 23:59).

## Decisiones vigentes

- 2026-12-20: **Trazas de Docker en un volumen con nombre** (`traces`), no en `./artifacts`.
  Esa carpeta no está en el repo: en Linux, Docker la crea como root y la API (usuario sin
  privilegios) respondía 500 al procesar. En macOS no se ve. El volumen hereda el dueño de
  la imagen. Aparecido en la verificación con clon limpio (etapa 8).
- 2026-12-20: **Se entrega PDF + link al repo, sin video.** El campus pide un PDF con los 13
  puntos y no tiene campo de video; el profesor aclaró el 13/12 en el chat del curso que,
  si se comparte el repo con el README completo, el video no hace falta. El PDF sale de
  `docs/entrega/entrega-tfi.html` (carpeta nueva en el árbol), impreso con Chrome a A4.
- 2026-12-17: **Documentación (etapa 7)**: `docs/arquitectura.md` (diagramas Mermaid
  verificados contra el código: capas, `wiring.build_app`, loop + registry/policy, máquina
  de estados de `ProposalStatus` y secuencia de un triage) y `docs/decisiones.md` (D1–D12,
  más la nota de por qué los resultados dicen `git 250a236+cambios`). README con las 13
  secciones; §13 con limitaciones reales. `docs/diseno.md` corregido donde había quedado
  viejo (RAG medido, búsqueda con `OR`, idempotencia, tool selection por conjuntos).
- 2026-12-17: **Modelo por defecto `gemini-3.1-flash-lite`** (settings, `.env.example` y
  compose), el mismo de las evals; antes decía `gemini-2.5-flash`. No cambia resultados.
- 2026-12-17: **Severidad en `needs-info` y heurística con C13 quedan como limitaciones**
  (README §13): no se tocó la skill después de la corrida 3, para que el `prompt_sha256`
  de los resultados siga siendo el entregado.
- 2026-12-17: **Evals (6a–6c)**: `evals/dataset/cases.jsonl` (18 casos, #101–#118, reparto
  del plan; referencias al seed por clave, p. ej. `"E04"`), `evals/metrics.py` (funciones
  puras) y `evals/run_evals.py`. Cada caso corre aislado: `FakeIssueTracker.from_seed(
  include_new=False, extra=[caso])` (parámetros nuevos; un número que choca con el seed es
  error), base `:memory:` con 2 correcciones comunes + las del caso (campo `history`) y un
  `TriageService` nuevo; nunca se aprueba y se cuentan las escrituras (0). Tool selection
  por conjuntos (requeridas/prohibidas), no por orden. Etiquetas con `required`, `one_of`,
  `acceptable` y `forbidden`. Sin red decide la heurística (baseline); `--decider gemini`
  usa `wiring.build_decider_factory` con `use_real_github=False` siempre. Cuota: pausa de
  8 s entre casos y hasta 2 repeticiones del caso ante 429. `pytest.ini` suma la raíz al
  `pythonpath` (para importar `evals`) y filtra los warnings de `google-genai` y starlette.
  Nuevos en el árbol: `evals/metrics.py`, `tests/test_evals.py`.
- 2026-12-17: **Skill 0.2.0** (tras la corrida 1): duplicado claro = `duplicate` +
  `duplicate_of` + cierre; buscar con sinónimos y reformular si no hay candidatos;
  `recall_triage_history` siempre antes de proponer; severidad de pérdida de datos (datos
  guardados → `critical`, lo escrito sin guardar → `high`; resuelve el pendiente de N08).
- 2026-12-17: **Coherencia de duplicados (6f)**: `validate_proposal` exige que
  `duplicate_of` vaya con la etiqueta `duplicate` y `close=true`, y que la etiqueta no vaya
  sin `duplicate_of` (`inconsistent_duplicate`, después de las validaciones que ya había).
  Sale de la corrida 2 (C08 sin cerrar, C09 sin etiqueta, aun con la regla en la skill).
  Aplica también a `service.edit`: un maintainer que marca un duplicado a medias recibe 422.
- 2026-12-17: **Tokens**: no se recorta la skill. ~13k tokens de entrada por issue con 0.1.0
  y ~17k con 0.2.0 (una llamada más por el historial); US$ 0,004–0,006 por issue con los
  precios educativos. El problema medido fue de comportamiento, no de tamaño del prompt.

- 2026-12-17: **Bandeja (5b)**: cada `ProposalRecord` trae `issue_title` e `issue_body`
  (JOIN con la foto de `issues`) y `candidates`: los `Candidate` que devolvió
  `search_similar_issues` en ese run. El servicio los saca de las observaciones del run
  (`_seen_candidates`) y los guarda en `proposals.candidates` (JSON; `_migrate` agrega la
  columna). No se leen las trazas: en modo fake no persisten igual que la base, y así la
  bandeja muestra exactamente lo que el agente vio. `GET /labels` (`service.repo_labels`)
  para editar eligiendo solo etiquetas existentes.
- 2026-12-17: **Decider heurístico (5c)**: `HeuristicDecider` + `classify()` en
  `fake_decider.py`, sin LLM. `SeedScriptedDecider(fallback=HeuristicDecider)` en
  `wiring.py`: los guiones siguen siendo la demo de N01–N10 y la heurística cubre un
  issue creado a mano. Reglas de `triage-rules.md` por palabras clave; escala si hay una
  señal inequívoca o "dato sensible + exposición" (no basta "token": N03); nunca cierra
  ni marca duplicado (los nombra en la justificación) y no pone severidad. La
  justificación empieza con `[Heurística sin LLM]`.
- 2026-12-17: **UI (5d)**: `ui/app.py` (Streamlit) habla solo con la API por HTTP
  (`API_URL`); no importa `triage_agent`. El contenido del issue y lo que el agente derivó
  de él se muestran con `st.text` (sin Markdown). Después de cada acción se guarda un
  mensaje en `session_state` y se hace `st.rerun()`. Tests con `streamlit.testing.v1.AppTest`
  inyectando un `TestClient` de la API real como cliente HTTP (`tests/test_ui.py`, nuevo
  en el árbol).
- 2026-12-17: **Docker (5e)**: imagen única `python:3.14-slim` (usuario sin privilegios),
  la API es el `CMD` y la UI cambia el comando. Compose pasa solo las variables
  necesarias con default fake (`${USE_REAL_GEMINI:-0}`), monta `./data` y `./artifacts`
  y la UI espera al healthcheck de la API. `.dockerignore` deja afuera `.env`, `.venv`,
  `data` y `artifacts` (nuevo en el árbol). Settings con `env_ignore_empty=True`: una
  variable vacía cuenta como no configurada.
- 2026-12-16: **API (5a)**: `api/main.py` con `create_app(settings, database_path=,
  traces_path=)`; se levanta con `uvicorn triage_agent.api.main:create_app --factory`
  (no hay `app` a nivel de módulo: importar no lee `.env`). Procesar es
  `POST /proposals/{id}/process` en vez de `/issues/{n}/triage`: el servicio trabaja por
  id de propuesta y `fetch` ya lo devuelve. Errores: inexistente → 404,
  `StateConflictError` → 409, `InvalidProposalError` (con `error_type` y `metadata`) y
  `ValueError` → 422. `process` es sincrónico (espera al agente). Endpoints `def` +
  un `Lock` que serializa las llamadas al servicio (una conexión SQLite compartida).
- 2026-12-16: **Base en memoria con el tracker fake**: `wiring.default_database_path`
  devuelve `:memory:` si `USE_REAL_GITHUB=0` y `DATABASE_PATH` si es real. Base y fake
  viven y mueren juntos (resuelve el pendiente "base persistente + fake tracker").
- 2026-12-16: **Recorridos alternativos con guiones**: `script_for(key, num)` en
  `fake_decider.py` tiene el guion esperado de N01–N10 y `tests/test_agent_paths.py` un
  test por recorrido (duplicado ×2, needs-info, falso amigo, pregunta, seguridad, prompt
  injection, ambiguo, feature) más un agente "secuestrado" que intenta `apply_triage`,
  cerrar sin duplicado e inventar un número, y la Policy y las validaciones lo frenan.
  Prueban plomería; la calidad del modelo se mide en la etapa 6.
- 2026-12-16: **Editar = aprobar con cambios**: `service.edit(id, changes, note)` acepta
  `issue_type`, `labels`, `comment`, `close` y `duplicate_of` (confianza y justificación
  del agente no se tocan), exige nota y al menos un cambio, valida con
  `validate_proposal` (la misma función que `propose_triage`), guarda con
  `save_edit` (compare-and-set `pending_review` → `approved`, contenido y estado en un
  UPDATE), registra la corrección y aplica en el mismo paso. Un comentario vacío = no
  comentar.
- 2026-12-16: **Rechazar**: `service.reject(id, note)` exige nota, no escribe en el
  tracker y también va a `triage_history` (etiquetas finales vacías). El issue rechazado
  no se vuelve a traer. La nota queda en `proposals.review_note` (columna nueva; `db.py`
  la agrega a una base vieja con `_migrate`).
- 2026-12-16: **Marcador verificado en cada aplicación**: `apply_triage` busca
  `<!-- triage-agent:proposal=<id> -->` en los comentarios antes de comentar (también en
  el primer intento); si está, lo informa en `skipped`; si la lectura falla, el paso es
  `check_marker` y no comenta. `done` es solo informativo: un timeout puede haber escrito.
- 2026-12-16: **`retry_apply` reaplica todo** desde `apply_failed` (compare-and-set
  `apply_failed` → `applying`): etiquetas y cierre son idempotentes y el comentario lo
  cuida el marcador. Un reintento OK limpia `error` (`transition(clear_error=True)`); el
  historial queda en `apply_attempts`. Sin reintentos automáticos.
- 2026-12-16: **`GitHubIssueTracker`** (httpx): pagina con `Link` (los comentarios
  completos, para el marcador), valida etiquetas antes de `add_labels`, busca con
  `repo:<repo> is:issue`, excluye PRs y ordena los abiertos por número como el fake.
  Errores: 404/410 de un issue → `IssueNotFoundError`; 429, 5xx, timeout, red y **403
  por límite de uso** (`x-ratelimit-remaining: 0` o `retry-after`) →
  `TrackerTransientError`; 401, 403 de permisos, 422 y otros 4xx → `TrackerError`.
  Tests con `httpx.MockTransport` en `tests/test_github.py` (nuevo en el árbol).
- 2026-12-16: **`wiring.py`** (nuevo en el árbol): `build_app(settings)` es el único
  lugar que lee `USE_REAL_GITHUB` / `USE_REAL_GEMINI`; devuelve `TriageApp` (servicio,
  tracker, repo, trazas, `close()`). En modo fake el agente es `SeedScriptedDecider`, que
  elige el guion por el número del mensaje de usuario; como el sandbox tiene los mismos
  números, sirve también con GitHub real sin gastar Gemini. La demo y la API lo usan.
- 2026-12-16: **GitHub acepta `state_reason="duplicate"`** en `close_issue` (verificado
  contra el sandbox con #21: etiquetas, comentario con marcador y cierre → `applied`).
  No hace falta fallback.
- 2026-12-16: **Reset del sandbox**: `seed_sandbox.py --reset-new [--apply]` deja N01–N10
  como recién sembrados (quita etiquetas, borra solo comentarios con el marcador del
  agente, reabre). Sin `--apply` solo lee. `reset_plan` es pura y se testea en
  `tests/test_seed_sandbox.py` (nuevo en el árbol).
- 2026-12-15: **Un triage por fila de `proposals`**, desde `fetched` hasta su estado final;
  los campos de la propuesta quedan en NULL hasta `propose_triage`. Un índice único
  parcial impide dos triages activos del mismo issue. `issues` guarda la foto del issue.
- 2026-12-15: **Compare-and-set adelantado a la etapa 3**: `repository.transition()` valida
  con `can_transition` y hace `UPDATE ... WHERE id=? AND status=?` (devuelve `False` si
  otro proceso ganó). `save_proposal` y `save_escalation` guardan contenido y estado en
  el mismo UPDATE. `apply_attempts` ya registra cada intento. Quedan para la etapa 4 la
  verificación del marcador y `retry_apply`.
- 2026-12-15: **Las tools draft solo actúan sobre el triage en `processing`** del issue
  pedido; si el modelo usa otro número, fallan con `no_active_triage`. Un resultado OK
  lleva `metadata["terminal"]=True`; un error vuelve al modelo para que corrija.
- 2026-12-15: **`apply_triage` recibe solo `proposal_id`**: lee el contenido aprobado de la
  base y escribe solo si la propuesta está en `applying`; no cambia estados (eso es del
  servicio). `visible_roles={"admin"}`, timeout 70 s. Ante un fallo informa `failed_step`
  y `done`. No lleva guard `authorize`: la Policy ya filtra `write` sin
  `allow_external_writes`.
- 2026-12-15: **Contextos**: `tools/registry.py` solo arma `agent_context()`
  (`support_agent`, drafts sí, writes no). El `ExecutionContext` con
  `allow_external_writes=True` se crea únicamente en `service.approve()`.
- 2026-12-15: **Prompt**: instrucciones base + `SKILL.md` + sus dos referencias, enteras
  (~4.500 caracteres), cargadas con `SkillLoader`. `build_system_prompt` no recibe nada
  del issue (regla 4 por construcción); el mensaje de usuario lleva solo el número.
- 2026-12-15: **`GeminiDecider`** adapta Gemini al contrato `decide_next` sin tocar
  `run_basic_agent`: una instancia por run guarda la conversación (con thought
  signatures), encola las llamadas en paralelo (drafts al final), devuelve una por paso
  y manda todas las respuestas juntas en el turno siguiente. Una draft OK devuelve
  `final` sin llamar al modelo. Respuesta sin tool → `final` y el servicio marca `failed`.
- 2026-12-15: **Modo fake del agente**: `ScriptedDecider` (guion fijo, mismo contrato) para
  tests y demo; el decider heurístico para docker sin key queda para la etapa 5.
- 2026-12-15: **Issue nuevo** = abierto, sin etiquetas y sin un triage previo que no sea
  `failed` (en el sandbox: #21–#30). Un triage `failed` se vuelve a traer.
- 2026-12-15: Límites por defecto del agente: `AGENT_MAX_STEPS=10` y
  `AGENT_MAX_TOOL_CALLS=8` (un run típico usa ~7 tool calls + el paso final).
- 2026-12-15: El hito se muestra con `scripts/demo_hito.py` (consola, fake tracker, base
  temporal, pregunta antes de aplicar). Se agregan al árbol de `CLAUDE.md`
  `agent/fake_decider.py`, `scripts/demo_hito.py` y los tests `test_repository.py`,
  `test_draft_tools.py`, `test_write_tools.py`, `test_registry.py`, `test_prompt.py` y
  `test_decide.py`.
- 2026-12-15: **Datos semilla compartidos**: `integrations/seed_data.py` es la fuente única
  de etiquetas e issues; lo importan `scripts/seed_sandbox.py` y `FakeIssueTracker`.
  `seed_numbers()` reproduce la numeración del sandbox (E01–E20 → #1–#20, N01–N10 →
  #21–#30) y el fake incluye el marcador `<!-- seed:key=… -->` en el cuerpo, igual que
  GitHub. El campo `expected` nunca llega a un `Issue`.
- 2026-12-15: **Historial sin SQLite todavía**: `memory/history.py` define `TriageHistory`
  (Protocol) e `InMemoryTriageHistory`; `recall_triage_history` depende solo del
  contrato. En la etapa 3 el repositorio SQLite lo cumple. Las correcciones son
  `TriageCorrection` (issue, etiquetas propuestas y finales, nota del maintainer).
- 2026-12-15: **Estrategia de `search_similar_issues`**: la tool convierte las palabras
  del modelo en una query con `OR` (sin palabras vacías ni repetidas, frases entre
  comillas conservadas, máximo 6 términos por el límite de 5 operadores de GitHub),
  excluye el propio issue y devuelve hasta 5 candidatos. El fake imita a GitHub (AND por
  defecto, `OR`, frases, incluye al propio issue). Con esto N10 encuentra #12.
- 2026-12-15: **Errores del tracker**: `IssueNotFoundError` no se reintenta;
  `TrackerTransientError` hereda de `RetryableToolError`, así que las tools de lectura
  (`retries=1`) lo reintentan y `apply_triage` (sin retries) no. Timeout de las tools de
  lectura: 25 s, mayor que los 20 s de la request HTTP.
- 2026-12-15: El fake rechaza etiquetas inexistentes en `add_labels` (GitHub las crearía
  en silencio). `GitHubIssueTracker` valida lo mismo (etapa 4).
- 2026-12-15: `TriageProposal` solo permite `close=True` con `duplicate_of`, y un issue
  no puede ser duplicado de sí mismo. Las etiquetas se validan contra el repo en
  `propose_triage`, no en el modelo.
- 2026-12-15: Se agregan al árbol de `CLAUDE.md` `integrations/seed_data.py`,
  `memory/history.py`, `tests/test_domain.py` y `tests/test_integrations.py`.
- 2026-12-15: El agente termina con una **tool terminal**: llamar a `propose_triage` o
  `escalate_to_maintainer` corta el loop, y Gemini corre con `mode="ANY"` para que no
  pueda responder en texto libre. `run_basic_agent` del curso corta con
  `action == "final"`; en la etapa 3, `decide.py` tiene que tratar la llamada a una tool
  draft como el final.
- 2026-12-15: Hallazgos del spike de GitHub para `search_similar_issues`: la Search API
  exige todas las palabras (AND), así que una redacción distinta no encuentra el
  duplicado (N10 → #12 con "sync importar notas"); el propio issue aparece en sus
  resultados y hay que excluirlo; la Search API tiene un límite de 30 requests/min.
  Resuelto en la etapa 2 con queries `OR` (ver la estrategia de `search_similar_issues`).
- 2026-12-15: `httpx` como cliente HTTP para GitHub (ya venía con `google-genai`; se
  declara explícito en `requirements.txt`).
- 2026-12-15: Repo sandbox `nricci/triage-sandbox` con 14 etiquetas y 30 issues
  de un proyecto ficticio ("pocketlog"): #1–#20 ya triageados, #21–#30 nuevos, uno o más
  por recorrido. El mapa clave → número y el recorrido esperado quedan en
  `artifacts/seed_sandbox_map.json`. Se borraron las etiquetas por defecto de GitHub
  que no usamos (p. ej. `documentation`, que competía con `area:docs`).
- 2026-12-14: `errors.py` del curso se copia a `runtime/` aunque no estaba previsto:
  `providers.py` lo importa.
- 2026-12-14: `APP_ENV=development` (no `dev`): el `Literal` de settings del curso no
  acepta `dev`.
- 2026-12-14: Se suma `PyYAML` a `requirements.txt`: `skills.py` lo importa y el curso no
  lo declaraba. `runtime.py` del curso se renombra a `runtime/traces.py`.
- 2026-12-13: El caso del TFI pasa a ser triage de issues de GitHub. Repo nuevo desde
  cero; no se reutiliza código de la propuesta anterior.
- 2026-12-13: Se mantiene el patrón aprobado por Gabriel: agente único, separación
  draft/write con HITL, memoria como referencia, evaluación por recorrido.
- 2026-12-13: RAG no va en la versión base; se evalúa embeddings para duplicados solo si
  sobra tiempo y una medición lo justifica (etapa 6).
- 2026-12-13: Implementación secuencial por etapas numeradas (sin fechas), una
  conversación por etapa; `CLAUDE.md` + este archivo como memoria entre sesiones.

## Pendientes abiertos

- Opcional sin hacer: guard `authorize` en las tools draft que limite el run a su issue
  (`workspace_ids`). Hoy ya fallan con `no_active_triage` si el número no es el del triage.
- Avisar a Gabriel del cambio de caso (su aprobación era para la propuesta anterior).

## Historial

- 2026-12-20: **Etapa 8 (verificación final).** 327 tests sin red, en el repo y en un clon con
  venv nuevo; sin secretos en los archivos ni en el historial; métricas del PDF y del README
  iguales a `evals/results/`, con el mismo `prompt_sha256` y `dataset_sha256`. Clon limpio
  desde GitHub, sin `.env`, con `docker compose up --build` y el ejemplo del README §11 (9
  propuestas y 1 escalado; #28 y #30 aprobados, #24 editado, #25 en Escalados). De ahí salió
  el arreglo de las trazas en Linux, probado con una simulación y no en una máquina Linux.
  En GitHub, sin sesión: abren los links del PDF y se ven los diagramas Mermaid de README,
  `arquitectura.md` y `diseno.md`. `.env.example` suma las dos variables de la UI.
- 2026-12-17: **Etapa 7 (documentación).** `docs/arquitectura.md`, `docs/decisiones.md`,
  README completo (13 secciones), diseño y árbol de `CLAUDE.md` al día, modelo por
  defecto alineado con las evals. Verificado sin red: `pytest` (327), seed dry-run,
  `demo_hito.py` (#28 y #21), evals con la heurística (8/18, igual que la línea de base),
  API (`/health`) y UI locales (traer → procesar todos: 9 para revisar, 1 escalado).
  El 20/12 se sumó el PDF de la entrega y se descartó el video.
- 2026-12-17: **Etapa 6 cerrada.** Dataset de 18 casos, métricas, runner y 19 tests nuevos
  (sin red, sin warnings). Corridas en `evals/results/`: heurística 8/18 (una fuga de
  seguridad, C13); Gemini con skill 0.1.0 16/18; con skill 0.2.0 16/18, pero con duplicados
  100%, tool selection 94% e historial 100% (antes 86%, 78% y 40%), a +30% de tokens. Los
  dos fallos eran de coherencia en duplicados → validación en `propose_triage` (6f) y
  corrida 3: 18/18 (en C09 la validación devolvió el error y el modelo corrigió). 327 tests.
  README §12 con la tabla comparativa de las cuatro corridas. Embeddings (6f) no se hicieron: la búsqueda por palabras clave encontró los
  dos duplicados en la corrida 2.
- 2026-12-17: **Etapa 5 cerrada.** API FastAPI (5a), título y candidatos en la bandeja
  (5b), decider heurístico (5c), UI Streamlit (5d) y Docker (5e). Recorrido probado en la
  UI real (uvicorn + streamlit locales, modo fake): traer → procesar todos (9 en revisión,
  1 escalado) → aprobar #21 (etiquetas, comentario y cierre). 303 tests sin red, incluidos
  los de la API (`TestClient`) y la UI (`AppTest`). `docker compose up --build` probado
  por Nico en su copia de trabajo (no en un clon limpio; `.dockerignore` deja afuera lo
  local): build en ~34 s, la UI espera al healthcheck y desde la UI en Docker se trajeron
  y procesaron los 10 issues y se abrió la bandeja, todo con 200.
- 2026-12-16: **Etapa 4 cerrada.** Recorridos alternativos (4a), `edit` y `reject` con
  la corrección en el historial (4b), marcador verificado + `retry_apply` (4c),
  `GitHubIssueTracker` (4d), `wiring.build_app` y demo para #21–#30 (4e) y
  `--reset-new` del sandbox (4f). Idempotencia demostrada en modo fake (fallo después de
  comentar, timeout que escribió, doble reintento). Contra el sandbox real: lectura
  completa (listar, buscar #21 → #1, etiquetas), #28 → `applied` (etiquetas) y #21 →
  `applied` (etiquetas, comentario con marcador y cierre como duplicado); reset probado.
  251 tests sin red.
- 2026-12-15: **Etapa 3 cerrada — hito cumplido.** SQLite (`memory/db.py`,
  `memory/repository.py`), tools draft y write, registry + policy, prompt con la skill,
  `GeminiDecider`, `ScriptedDecider`, `TriageService` (`fetch_issues`, `process_issue`,
  `approve`) y `scripts/demo_hito.py`. #28 → `propose_triage` → `pending_review` →
  aprobación → `applied`, con las etiquetas en el tracker y nada escrito antes de
  aprobar. Probado en modo fake (tests y demo) y con Gemini real
  (`gemini-3.1-flash-lite`, fake de GitHub): 4 tools, 4 llamadas, ~12,9k/178 tokens,
  `bug, severity:medium, area:ui`. 168 tests sin red.
- 2026-12-15: **Etapa 2 cerrada.** `domain.py` (modelos y máquina de estados),
  `integrations/base.py` (Protocol `IssueTracker` y errores), `seed_data.py` +
  `FakeIssueTracker`, `memory/history.py` y las 5 tools de lectura en
  `tools/read_tools.py`. 67 tests sin red (dominio, contrato, fake y tools a través del
  `ToolRegistry`).
- 2026-12-15: **Etapa 1 cerrada.** Spike de Gemini (`gemini-3.1-flash-lite`): los 3
  issues ficticios terminaron en la tool draft esperada (needs-info, duplicado de #12,
  escalado por seguridad), en 2–5 pasos y ~2–6k tokens de entrada por issue. Spike de
  GitHub: listar OK; búsqueda 3/4; comentario con marcador oculto creado una sola vez en
  dos intentos y después borrado. Seed del sandbox aplicado. README §8–10 y comandos de
  `CLAUDE.md` completos.
- 2026-12-14: Etapa 1a: entorno, settings con modo fake por defecto y runtime copiado
  del curso (7 tests de humo).
- 2026-12-13: Estructura completa del repo definida en `CLAUDE.md` como referencia
  para las próximas sesiones.
- 2026-12-13: Base del repo creada: diseño, skill borrador, README, `.env.example`,
  `CLAUDE.md` y este archivo.
