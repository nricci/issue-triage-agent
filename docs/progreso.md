# Progreso de implementación

Registro corto para retomar el trabajo entre sesiones. Al terminar cada sesión:
qué quedó hecho, qué se decidió y qué sigue. Lo más nuevo, arriba.

## Próximo paso

**Etapa 3 — tools draft/write, agente, memoria SQLite y servicio** (ver plan):
`tools/draft_tools.py` (`propose_triage` valida etiquetas contra `get_repo_labels`;
`escalate_to_maintainer`), `tools/write_tools.py` (`apply_triage`, `kind="write"`,
`idempotent=False`, sin retries), `tools/registry.py`, `agent/prompt.py` y
`agent/decide.py` (la llamada a una tool draft es el final del run), `memory/db.py` y
`memory/repository.py` (que además cumple `TriageHistory`) y `service.py` con las
transiciones de `domain.ALLOWED_TRANSITIONS` como compare-and-set. El fake ya registra
`writes` y simula fallos con `fail_next` para los tests de HITL e idempotencia.

## Decisiones vigentes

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
  en silencio). `GitHubIssueTracker` (etapa 4) debería validar lo mismo para que los dos
  modos se comporten igual. También verificar en la etapa 4 que GitHub acepte
  `state_reason="duplicate"` en `close_issue`.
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
- 2026-12-13: Se cambia el caso del TFI de QuickBooks a triage de issues de GitHub, para
  evitar cualquier cercanía con el dominio del trabajo. Repo nuevo desde cero; el repo
  anterior (`ai-agent-developer-tfi`) no se reutiliza.
- 2026-12-13: Se mantiene el patrón aprobado por Gabriel: agente único, separación
  draft/write con HITL, memoria como referencia, evaluación por recorrido.
- 2026-12-13: RAG no va en la versión base; se evalúa embeddings para duplicados solo si
  sobra tiempo y una medición lo justifica (etapa 6).
- 2026-12-13: Implementación secuencial por etapas numeradas (sin fechas), una
  conversación por etapa; `CLAUDE.md` + este archivo como memoria entre sesiones.

## Pendientes abiertos

- Avisar a Gabriel del cambio de caso (su aprobación era para la propuesta anterior).
- Definir si el repo se entrega público o privado (con el caso nuevo no hay conflicto en
  publicarlo).

## Historial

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
