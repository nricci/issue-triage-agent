# Progreso de implementación

Registro corto para retomar el trabajo entre sesiones. Al terminar cada sesión:
qué quedó hecho, qué se decidió y qué sigue. Lo más nuevo, arriba.

## Próximo paso

**Etapa 2 — dominio, `IssueTracker` y tools de lectura** (ver plan): `domain.py`,
`integrations/base.py` (Protocol), `integrations/fake.py` con datos semilla (reusar los
issues de `scripts/seed_sandbox.py`) y `tools/read_tools.py`, cada una con su test.
Tener en cuenta los hallazgos del spike de GitHub para `search_similar_issues` (ver
decisiones del 2026-12-15).

## Decisiones vigentes

- 2026-12-15: El agente termina con una **tool terminal**: llamar a `propose_triage` o
  `escalate_to_maintainer` corta el loop, y Gemini corre con `mode="ANY"` para que no
  pueda responder en texto libre. `run_basic_agent` del curso corta con
  `action == "final"`; en la etapa 3, `decide.py` tiene que tratar la llamada a una tool
  draft como el final.
- 2026-12-15: Hallazgos del spike de GitHub para `search_similar_issues`: la Search API
  exige todas las palabras (AND), así que una redacción distinta no encuentra el
  duplicado (N10 → #12 con "sync importar notas"); el propio issue aparece en sus
  resultados y hay que excluirlo; la Search API tiene un límite de 30 requests/min.
  Opciones: queries con `OR`, varias queries cortas o dejar que el modelo reformule.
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
