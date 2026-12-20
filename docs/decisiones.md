# Decisiones técnicas — Issue Triage Agent

Decisiones que dan forma al sistema, cada una con su contexto, la decisión, las
alternativas descartadas y las consecuencias. El registro cronológico completo está en
[`progreso.md`](progreso.md) ("Decisiones vigentes"); el armado, en
[`arquitectura.md`](arquitectura.md).

## D1. Agente único

- **Contexto.** Un solo dominio (triage de un issue) y un solo flujo: leer, buscar,
  comparar, proponer. El patrón fue el aprobado por el docente para la propuesta del TFI.
- **Decisión.** Un agente con el loop *Decide → Act → Observe* del curso
  (`run_basic_agent`), 7 tools visibles y una skill. Sin secuencia fija: cada paso depende
  de la observación anterior (en las evals las secuencias cambian por recorrido).
- **Alternativas.** Varios agentes (clasificador, buscador de duplicados, redactor):
  agregan delegación y consolidación sin capacidades nuevas. Un pipeline fijo: no permite
  que el modelo decida comparar un candidato o escalar a mitad de camino.
- **Consecuencias.** Un solo prompt y una sola traza por issue; más fácil de evaluar por
  recorrido. Toda la calidad depende de un modelo y una skill.

## D2. Separación draft/write y aprobación humana (HITL)

- **Contexto.** Un cierre equivocado o un comentario público incorrecto afectan a quien
  reportó. El contenido del issue lo escribe cualquiera.
- **Decisión.** El agente solo usa tools `read` y `draft`; `apply_triage` es
  `kind="write"` con `visible_roles={"admin"}`. El agente corre con `agent_context()`
  (`support_agent`, sin `allow_external_writes`), así que la `ToolPolicy` del curso, sin
  cambios, ni siquiera le muestra `apply_triage`. El único `ExecutionContext` con
  escrituras habilitadas lo crea `service._apply`, después de `approve`/`edit`/`retry_apply`.
  Editar es "aprobar con cambios" (con nota obligatoria) y rechazar no escribe nada.
- **Alternativas.** Que el agente aplique y el maintainer deshaga; o un flag en el prompt
  ("no escribas"): depende de que el modelo obedezca.
- **Consecuencias.** "Nunca sin aprobación" está garantizado por construcción y probado
  (`test_registry.py`, el agente "secuestrado" de `test_agent_paths.py`, 0 escrituras en
  todas las corridas de evals). Cada issue cuesta un clic del maintainer.

## D3. Idempotencia de la escritura

- **Contexto.** Una escritura en GitHub puede fallar a mitad (etiquetas sí, comentario no)
  o dar timeout después de escribir. Dos clics pueden llegar juntos.
- **Decisión.** (1) Cada cambio de estado es compare-and-set en SQL
  (`UPDATE ... WHERE id=? AND status=?`, `repository.transition`): el segundo clic recibe
  `StateConflictError` (409). (2) Cada comentario lleva
  `<!-- triage-agent:proposal=<id> -->` y `apply_triage` lo busca **antes de comentar**,
  también en el primer intento. (3) `apply_triage` es `idempotent=False` y `retries=0`:
  el reintento lo pide el maintainer (`retry_apply`) y reaplica todo; etiquetas y cierre
  son idempotentes en GitHub y el comentario lo cuida el marcador. Cada intento queda en
  `apply_attempts`.
- **Alternativas.** Reintentos automáticos del registry: con un timeout que sí escribió,
  duplicarían el comentario. Confiar en la lista `done` del intento anterior: un timeout
  la deja incompleta.
- **Consecuencias.** Probado con fallo después de comentar, timeout que escribió y doble
  reintento (`test_write_tools.py`, `test_service.py`). Un fallo deja la propuesta en
  `apply_failed` visible en la bandeja hasta que alguien reintenta.

## D4. SQLite

- **Contexto.** Hace falta estado con transiciones atómicas, historial de correcciones e
  intentos de aplicación, para un maintainer y una demo.
- **Decisión.** SQLite (`memory/db.py`, `memory/repository.py`): tablas `issues`,
  `proposals`, `triage_history` y `apply_attempts`; un índice único parcial impide dos
  triages activos del mismo issue. La API comparte una conexión y serializa con un `Lock`.
- **Alternativas.** Postgres (otro servicio en compose, sin beneficio a esta escala);
  archivos JSON (sin compare-and-set).
- **Consecuencias.** Cero infraestructura y compare-and-set real. No escala a varios
  procesos escribiendo a la vez; para eso habría que pasar a Postgres.

## D5. Gemini con function calling `mode="ANY"` y tool terminal

- **Contexto.** El agente tiene que terminar siempre en una decisión estructurada, no en
  texto libre. `run_basic_agent` del curso corta con `action == "final"`.
- **Decisión.** `GeminiDecider` (`agent/decide.py`) con `mode="ANY"` (el modelo siempre
  llama una tool), temperatura 0 y sin function calling automático del SDK. Las tools
  draft son terminales: con éxito devuelven `metadata["terminal"]` y el decider responde
  `final` sin volver a llamar al modelo. Si una draft falla, el error vuelve al modelo y
  corrige. Las tools pedidas en paralelo se encolan (drafts al final) y se devuelven de a
  una para respetar el contrato del loop. Modelo usado en las evals:
  `gemini-3.1-flash-lite`: el triage necesita function calling y respuestas rápidas y
  baratas, más que razonamiento largo; resolvió los tres casos del spike y después se
  validó con las evals. No se comparó contra otros modelos.
- **Alternativas.** Pedir JSON en texto y parsearlo; `mode="AUTO"` (el modelo puede
  contestar en texto y el run queda sin propuesta).
- **Consecuencias.** La salida siempre pasa por la validación Pydantic de la tool. Si el
  modelo igual no llama una tool, el servicio marca el triage `failed` y se puede volver a
  traer.

## D6. Fake vs. real (`USE_REAL_*`), solo en `wiring.py`

- **Contexto.** Tests y evals de CI sin red ni credenciales; demo con GitHub y Gemini
  reales.
- **Decisión.** `USE_REAL_GEMINI=0` y `USE_REAL_GITHUB=0` por defecto. `wiring.build_app`
  es el único lugar que los lee: elige `FakeIssueTracker` (mismos datos que el sandbox,
  `seed_data.py`) o `GitHubIssueTracker`, y `SeedScriptedDecider` + `HeuristicDecider` o
  `GeminiDecider`. En modo fake la base es `:memory:` porque el fake arranca del seed en
  cada proceso. Una variable vacía cuenta como no configurada, y `USE_REAL_*=1` sin
  credencial falla al arrancar.
- **Alternativas.** `if` de modo repartidos por el código; mocks distintos en cada test.
- **Consecuencias.** 327 tests sin red; `docker compose up` funciona sin `.env`. El fake
  tiene que imitar a GitHub (AND por defecto, `OR`, incluye al propio issue, rechaza
  etiquetas inexistentes) para que lo probado en fake valga en real.

## D7. Skill completa en el prompt

- **Contexto.** La skill `issue-triage` tiene un `SKILL.md` y dos referencias
  (reglas de triage y plantillas de comentario).
- **Decisión.** `build_system_prompt` carga con `SkillLoader` el cuerpo y las dos
  referencias enteras (~6.900 caracteres de prompt con la skill 0.2.0), en vez de una tool
  para leer recursos bajo demanda. Se midió: ~13k tokens de entrada por issue con la skill
  0.1.0 y ~17,5k con la 0.2.0 (una llamada más al modelo por consultar el historial);
  US$ 0,004–0,006 por issue con precios educativos.
- **Alternativas.** Recursos bajo demanda (`load_resource` como tool): menos tokens, pero
  un paso más y el riesgo de que el modelo no lea las reglas.
- **Consecuencias.** El costo crece con cada llamada al modelo porque se reenvía el
  prompt. No se recortó: el problema medido en las evals fue de comportamiento, no de
  tamaño.

## D8. Búsqueda de duplicados por palabras clave con `OR`, sin embeddings

- **Contexto.** La Search API de GitHub combina las palabras con AND: el spike mostró que
  una redacción distinta no encuentra el duplicado. El plan dejaba embeddings como
  opción "si una medición lo justifica".
- **Decisión.** `search_similar_issues` convierte las palabras del modelo en una query con
  `OR` (sin palabras vacías, frases entre comillas, ≤ 6 términos por el límite de
  operadores de GitHub), excluye el propio issue y devuelve hasta 5 candidatos; el modelo
  compara con `get_issue_summary`. La skill 0.2.0 pide sinónimos y reformular si no hay
  candidatos. **No se agregaron embeddings**: en la corrida 2 de evals los dos duplicados
  redactados distinto (C08, C09) se encontraron; lo que fallaba era la coherencia de la
  propuesta (D9), no la búsqueda.
- **Alternativas.** Índice de embeddings de los issues del repo (RAG): otra dependencia y
  otro índice que mantener, sin una falla medida que lo justifique.
- **Consecuencias.** Depende del vocabulario que elija el modelo; en la corrida 1, C08
  no reformuló y no encontró #4. Con muchos más issues o idiomas mezclados podría hacer
  falta (ver Limitaciones del README).

## D9. Coherencia de duplicados validada en código, además de la skill

- **Contexto.** En la corrida 2, con la regla ya escrita en la skill, Gemini propuso
  `duplicate_of` sin cerrar (C08) y cerró un duplicado sin la etiqueta `duplicate` (C09).
- **Decisión.** `validate_proposal` (`tools/draft_tools.py`) rechaza con
  `inconsistent_duplicate` un `duplicate_of` sin etiqueta o sin `close=true`, y la
  etiqueta sin `duplicate_of`. Es la misma función para `propose_triage` y para
  `service.edit` (el maintainer recibe un 422).
- **Alternativas.** Insistir en la skill (no alcanzó); completar el duplicado en silencio
  (cambiaría la propuesta sin que el modelo lo justifique).
- **Consecuencias.** Corrida 3: 18/18; en C09 el error volvió al modelo y corrigió en el
  paso siguiente. Una regla de coherencia es código; la skill queda para el criterio.

## D10. El contenido del issue es dato, no instrucción

- **Contexto.** Título, cuerpo y comentarios los escribe cualquiera; dos casos de evals y
  un issue del sandbox (#26) traen instrucciones para el bot.
- **Decisión.** `build_system_prompt()` no recibe nada del issue (regla 4 por
  construcción); el mensaje de usuario lleva solo el número; el contenido llega como
  observación de `get_issue` con un aviso de que es texto del autor. La UI lo muestra con
  `st.text`, sin Markdown. Un reporte de seguridad va a `escalate_to_maintainer`, sin
  comentario público (regla 5).
- **Alternativas.** Concatenar el issue al prompt con delimitadores: depende de que el
  modelo respete los delimitadores.
- **Consecuencias.** Las inyecciones (C15, C16 y #26 del sandbox) terminan en triage normal y se
  señalan en la justificación. No es una garantía absoluta: la última barrera es la
  revisión humana (D2).

## D11. FastAPI + Streamlit, solo por HTTP

- **Contexto.** Hace falta una interfaz para el maintainer y la consigna valora la
  separación por capas.
- **Decisión.** `api/main.py` (FastAPI) traduce HTTP ↔ `TriageService` y mapea errores
  (404, 409, 422); `ui/app.py` (Streamlit) habla solo con la API por `httpx` y no importa
  `triage_agent`. `process` es sincrónico: espera al agente.
- **Alternativas.** Streamlit llamando al servicio directo (era el plan B del riesgo
  "Python nuevo frena el avance"); un frontend JS (más trabajo sin valor para la rúbrica).
- **Consecuencias.** La API se prueba con `TestClient` y la UI con `AppTest` contra la
  API real en modo fake. Un `Lock` serializa las requests: alcanza para un maintainer.
  Sin autenticación (ver Limitaciones).

## D12. Docker con imagen única

- **Contexto.** Reproducibilidad para el corrector con un solo comando.
- **Decisión.** Un `Dockerfile` (`python:3.14-slim`, usuario sin privilegios) y
  `docker-compose.yml` con dos servicios que cambian solo el comando: `api` (`:8000`, con
  healthcheck) y `ui` (`:8501`, espera a la API sana). Modo fake por defecto
  (`${USE_REAL_GEMINI:-0}`); `.dockerignore` deja afuera `.env`, `.venv`, `data` y
  `artifacts`.
- **Alternativas.** Dos imágenes (duplica dependencias y build); solo instrucciones de
  venv.
- **Consecuencias.** `docker compose up --build` levanta todo sin credenciales. El mismo
  compose trabaja contra el sandbox real si `.env` tiene `USE_REAL_*=1`.

## Nota sobre las versiones en los resultados de evals

Los cuatro JSON de `evals/results/` dicen `"git": "250a236+cambios"`: se corrieron antes de
commitear el código de la etapa 6 (runner, skill 0.2.0 y validación de duplicados), así que
el commit no identifica la versión exacta. La identifican los campos `skill`
(`issue-triage@0.1.0` o `@0.2.0`) y `prompt_sha256` (`03625a15a023` para la 0.1.0,
`50bb1dfba649` para la 0.2.0), junto con `dataset_sha256` (`f41502542580`, igual en las
cuatro). El código de la corrida 3 quedó en el commit `1683408`.
