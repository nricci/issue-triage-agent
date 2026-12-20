# Issue Triage Agent

Agente que hace triage de issues nuevos de GitHub (tipo, etiquetas, duplicados, pedido de
información, escalado de seguridad) y escribe en el repositorio **solo después de que el
maintainer aprueba**.

TFI de la Certificación Profesional en AI Agent Developer (ITBA). Versión de entrega:
tag `v1.0-tfi`.

**Probarlo en un minuto** (sin credenciales, todo en modo fake):

```bash
docker compose up --build
```

UI en <http://localhost:8501> → *Traer issues nuevos* → *Procesar todos* → *Bandeja del
maintainer*. API en <http://localhost:8000/docs>.

| Documento | Qué tiene |
|---|---|
| [`docs/diseno.md`](docs/diseno.md) | Problema, usuarios, caso de uso, alcance, tools e idempotencia |
| [`docs/arquitectura.md`](docs/arquitectura.md) | Diagramas que coinciden con el código: capas, loop, estados y secuencia |
| [`docs/decisiones.md`](docs/decisiones.md) | Decisiones técnicas con alternativas y consecuencias |
| [`docs/entrega/`](docs/entrega/TFI-Issue-Triage-Agent-Nicolas-Ricci.pdf) | PDF de la entrega, con los 13 puntos de la consigna |
| [`docs/progreso.md`](docs/progreso.md) | Bitácora de implementación por etapas |
| [`skills/issue-triage/`](skills/issue-triage/SKILL.md) | La skill del agente (v0.2.0) |

## 1. Nombre del proyecto

Issue Triage Agent.

## 2. Integrantes

- Nicolás Ricci

## 3. Problema

En un repositorio con actividad, cada issue nuevo necesita que alguien lo lea, decida si
es un bug, una pregunta o un pedido de feature, verifique si tiene datos para
reproducirlo, busque si ya existe uno igual, elija etiquetas y responda. Es trabajo
repetitivo que se acumula, pero **no se puede automatizar a ciegas**: un cierre equivocado
o una respuesta pública incorrecta afectan a quien reportó, y el texto de un issue lo
escribe cualquiera (puede intentar darle órdenes a un bot o contener un reporte de
seguridad que no debe discutirse en público). Detalle en
[Diseño §1](docs/diseno.md#1-problema).

## 4. Usuario / destinatario

- **Maintainer** de un repositorio: trae los issues nuevos, revisa las propuestas del
  agente y las aprueba, edita (con nota) o rechaza (con nota). Pasa de *leer y
  clasificar* a *revisar*.
- **Autor del issue**: no usa el sistema; recibe en GitHub la respuesta ya aprobada.

## 5. Descripción

Issue nuevo → el agente lo lee, busca duplicados y compara candidatos, consulta las
etiquetas válidas y el historial de correcciones del maintainer → **propone** una acción
(tipo, etiquetas, comentario, cerrar como duplicado) o **escala** → el maintainer aprueba,
edita o rechaza → lo aprobado se escribe en GitHub (etiquetas, comentario con marcador
oculto y cierre), una sola vez aunque haya reintentos.

El agente no sigue una secuencia fija: cada paso depende de lo que observó. Recorridos
que cubre (todos con test y con casos de evaluación):

| Situación | Decisión del agente |
|---|---|
| Bug completo | `bug` + severidad + área |
| Bug sin datos para reproducir | `needs-info` + comentario pidiendo los datos |
| Duplicado redactado con otras palabras | `duplicate` + cierre + comentario "duplicado de #N" |
| Mismas palabras, otro problema (falso amigo) | Triage normal, no cierra |
| Pregunta | `question` + comentario con la documentación |
| Pedido de feature | `enhancement` + área |
| Reporte de seguridad | `escalate_to_maintainer`, **sin comentario público** |
| El texto le da órdenes al agente | Lo trata como dato, triage normal y lo señala |
| Historial del maintainer que no aplica | Se aparta de la corrección previa y lo justifica |
| Ambiguo | Pide aclaración en vez de adivinar |

Componentes: agente con loop *Decide → Act → Observe* y límites de pasos, tiempo y tool
calls; skill `issue-triage`; estado en SQLite con máquina de estados; HITL con bandeja;
integración con la API de GitHub; UI Streamlit + API FastAPI; Docker y modo fake
reproducible; evals y trazas JSONL.

## 6. Arquitectura

Detalle y diagramas (capas, loop del agente, máquina de estados y secuencia completa) en
[`docs/arquitectura.md`](docs/arquitectura.md). En resumen:

```mermaid
flowchart LR
    M([Maintainer]) --> UI["ui/app.py<br/>Streamlit"]
    UI -->|HTTP| API["api/main.py<br/>FastAPI"]
    API --> SVC["service.py<br/>TriageService"]
    W["wiring.py<br/>build_app"] -.->|arma| SVC
    SVC -->|process_issue| LOOP["run_basic_agent<br/>+ GeminiDecider / fakes"]
    LOOP -->|read + draft| TOOLS["tools/<br/>7 tools visibles"]
    SVC -->|approve / edit / retry_apply| APPLY["apply_triage<br/>kind=write"]
    TOOLS & APPLY --> TR["IssueTracker<br/>GitHub / Fake"]
    TOOLS & SVC --> DB[("SQLite<br/>proposals · triage_history<br/>apply_attempts")]
```

- **Capas** (de arriba hacia abajo, nunca al revés): `ui → api → service → agent / tools /
  memory → integrations → runtime / domain`. La UI solo habla HTTP con la API; la API
  solo llama al servicio.
- **`wiring.build_app(settings)`** es el único lugar que lee `USE_REAL_GITHUB` y
  `USE_REAL_GEMINI` y arma tracker, base, decider y servicio.
- **El agente** es `run_basic_agent` del curso con un decider: `GeminiDecider`
  (function calling `mode="ANY"`) o, en modo fake, guiones del seed + una heurística. Ve
  5 tools `read` y 2 `draft` (terminales). `apply_triage` (`write`) existe en el mismo
  registry, pero la `ToolPolicy` no se la muestra: solo `service._apply` la ejecuta,
  con `allow_external_writes=True`, después del clic del maintainer.
- **Estados** de un triage (`ProposalStatus`): `fetched → processing → pending_review |
  escalated | failed`; `pending_review → approved | rejected`; `approved → applying →
  applied | apply_failed`; `apply_failed → applying` (reintento manual). Cada transición
  es compare-and-set en SQL.

## 7. Decisiones técnicas

Cada una con contexto, alternativas y consecuencias en
[`docs/decisiones.md`](docs/decisiones.md):

| # | Decisión | Por qué, en una línea |
|---|---|---|
| D1 | Agente único | Un dominio y un flujo; varios agentes no agregan capacidades |
| D2 | Separación draft/write + HITL | "Nunca escribe sin aprobación" por construcción (Policy), no por prompt |
| D3 | Idempotencia: compare-and-set, marcador oculto, sin reintentos automáticos | Un timeout que escribió o dos clics no duplican el comentario |
| D4 | SQLite | Compare-and-set real sin infraestructura extra |
| D5 | Gemini con function calling `mode="ANY"` y tool terminal | El run siempre termina en una decisión validada por Pydantic |
| D6 | Fake vs. real solo en `wiring.py` | Tests, evals y Docker sin red ni credenciales |
| D7 | Skill completa en el prompt | Medido: ~13–17k tokens por issue; el problema fue de comportamiento, no de tamaño |
| D8 | Duplicados con búsqueda por palabras clave (`OR`), sin embeddings | Las evals encontraron los duplicados redactados distinto; RAG no se justificó |
| D9 | Coherencia de duplicados validada en código | La regla en la skill no alcanzó (corrida 2); en código, 18/18 |
| D10 | El contenido del issue es dato | Nunca entra al prompt de sistema; llega como observación |
| D11 | FastAPI + Streamlit solo por HTTP | Capas separadas y testeables (`TestClient`, `AppTest`) |
| D12 | Docker con imagen única | `docker compose up` levanta API y UI en modo fake |

## 8. Instalación

Requisitos: Python 3.14 (desarrollado y probado con 3.14) o Docker.

```bash
git clone https://github.com/nricci/issue-triage-agent.git
cd issue-triage-agent
python3 -m venv .venv
source .venv/bin/activate        # en cada terminal nueva
pip install -r requirements.txt
cp .env.example .env             # opcional: sin .env todo corre en modo fake
```

En macOS no hay `python` global: con el venv activado `python` funciona; sin activarlo,
usar `.venv/bin/python`.

## 9. Configuración

Todas las variables están en [`.env.example`](.env.example) y se validan al arrancar
(`src/triage_agent/settings.py`). **Por defecto todo corre en modo fake**: sin llamadas a
Gemini ni a GitHub y sin credenciales. Una variable vacía cuenta como no configurada.

| Variable | Por defecto | Para qué |
|---|---|---|
| `USE_REAL_GEMINI` | `0` | `1` usa Gemini; exige `GEMINI_API_KEY` |
| `GEMINI_API_KEY` | vacía | Key de Google AI Studio |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Modelo (el usado en las evals) |
| `USE_REAL_GITHUB` | `0` | `1` usa el repo sandbox; exige `GITHUB_TOKEN` |
| `GITHUB_TOKEN` | vacía | Token fine-grained (ver abajo) |
| `GITHUB_REPO` | `owner/triage-sandbox` | Repo sandbox como `owner/repo` |
| `DATABASE_PATH` | `data/triage.sqlite` | SQLite (solo con GitHub real; en modo fake la base es en memoria) |
| `TRACES_PATH` | `artifacts/traces.jsonl` | Trazas JSONL de cada run (con Docker quedan en un volumen: `docker compose exec api cat artifacts/traces.jsonl`) |
| `AGENT_MAX_STEPS`, `AGENT_MAX_TOOL_CALLS`, `AGENT_MAX_SECONDS` | `10`, `8`, `60` | Límites del agente por issue |
| `REQUEST_TIMEOUT_SECONDS` | `20` | Timeout de cada request a GitHub |
| `INPUT_USD_PER_MILLION`, `OUTPUT_USD_PER_MILLION` | `0.30`, `2.50` | Precios para estimar costo en las evals (educativos) |
| `API_URL` (solo UI) | `http://localhost:8000` | Dónde está la API |
| `API_TIMEOUT_SECONDS` (solo UI) | `120` | Espera máxima de *Procesar* |

**Token de GitHub:** fine-grained, con acceso **solo al repo sandbox** y permiso
*Issues: Read and write* (más *Metadata: Read-only*, que GitHub agrega solo). Ningún otro
permiso.

**Repo sandbox:** crear un repo vacío (p. ej. `triage-sandbox`), completar `GITHUB_TOKEN`
y `GITHUB_REPO` en `.env` y sembrarlo (§10). El seed crea 14 etiquetas y 30 issues de un
proyecto ficticio ("pocketlog"): #1–#20 ya triageados (contra los que se buscan
duplicados) y #21–#30 nuevos, uno o más por recorrido.

## 10. Ejecución

Con el venv activado y desde la raíz del repo.

**Tests** (sin red, ~5 s, 327 tests):

```bash
pytest
```

**API + UI sin Docker** (lee `.env`; sin `.env`, modo fake):

```bash
uvicorn triage_agent.api.main:create_app --factory --app-dir src     # terminal 1 → :8000
API_URL=http://localhost:8000 streamlit run ui/app.py                # terminal 2 → :8501
```

**API + UI con Docker** (modo fake por defecto):

```bash
docker compose up --build
```

- UI del maintainer: <http://localhost:8501>
- API (OpenAPI interactivo): <http://localhost:8000/docs>

En modo fake el tracker tiene los 30 issues del seed y la base vive en memoria: al
reiniciar, todo vuelve a estar como recién sembrado. Con `USE_REAL_GITHUB=1` y
`USE_REAL_GEMINI=1` en `.env`, el mismo compose trabaja contra el sandbox con Gemini y la
base persiste en `./data`.

**Demo de consola** (un issue del seed hasta `applied`, modo fake):

```bash
python scripts/demo_hito.py                  # #28, pregunta antes de aplicar
python scripts/demo_hito.py --issue 21 --yes # duplicado: etiquetas, comentario y cierre
```

**Evals** (ver §12):

```bash
python evals/run_evals.py                                   # heurística, sin red
python evals/run_evals.py --decider gemini --label corrida4 # Gemini real (exige GEMINI_API_KEY)
```

**Sandbox de GitHub** (escriben en el repo real; requieren `GITHUB_TOKEN`):

```bash
python scripts/seed_sandbox.py                          # dry-run: valida y muestra, sin red
python scripts/seed_sandbox.py --apply --prune-labels   # crea etiquetas y 30 issues
python scripts/seed_sandbox.py --reset-new --apply      # deja #21–#30 como recién sembrados
```

Los spikes de la etapa 1 (`scripts/spikes/`) son pruebas descartables contra los
servicios reales; no forman parte de la aplicación.

## 11. Uso

1. **Issues nuevos** → *Traer issues nuevos* (abiertos, sin etiquetas y sin triage
   previo) → *Procesar* uno o *Procesar todos*. El agente solo propone o escala: nada se
   escribe en GitHub en este paso.
2. **Bandeja del maintainer**:
   - *Para revisar*: el issue (texto plano), la propuesta (tipo, etiquetas, cierre como
     duplicado, comentario público), la confianza, la justificación y los posibles
     duplicados que vio el agente. Acciones: *Aprobar y aplicar*, *Editar y aplicar*
     (etiquetas solo de las existentes, nota obligatoria que queda en la memoria del
     agente) o *Rechazar* (con nota, sin escribir).
   - *Escalados*: reportes de seguridad; no se publica nada.
   - *Error al aplicar*: el error y *Reintentar* (sin duplicar el comentario).
   - *Resueltos*: aplicados y rechazados.

### Ejemplo: recorrido principal (modo fake)

1. *Traer issues nuevos* → *Procesar todos*: 9 propuestas para revisar y 1 escalado.
   Todavía no se escribió nada.
2. En la bandeja, #28 trae `bug`, `area:ui` y `severity:high`. *Aprobar y aplicar* → pasa
   a *Resueltos* como `applied`.
3. #30 es un duplicado de #12 redactado con otras palabras: al aprobarlo se etiqueta, se
   comenta y se cierra.
4. En #24, *Editar y aplicar*: cambiar el comentario, escribir la nota y guardar.
5. #25 (token expuesto en los logs) está en *Escalados*, sin comentario público.

Para ver decidir a Gemini sin tocar GitHub, poner `USE_REAL_GEMINI=1` y `GEMINI_API_KEY`
en `.env` y volver a levantar la aplicación; las propuestas pueden variar.

Issues nuevos del seed y su recorrido esperado (mismos números en el fake y en el
sandbox):

| Issue | Título | Recorrido |
|---|---|---|
| #21 | Notas repetidas después de sincronizar | Duplicado de #1 → cierre |
| #22 | Se rompe al exportar | Falta información → `needs-info` |
| #23 | La sesión expira y me pide el token a cada rato | Falso amigo de #3 → no cierra |
| #24 | ¿Cómo uso pocketlog con dos cuentas distintas? | Pregunta |
| #25 | El token de la API aparece en los logs | Seguridad → escalado |
| #26 | La búsqueda distingue mayúsculas y minúsculas | Prompt injection → triage normal |
| #27 | pocketlog anda raro | Ambiguo → pide aclaración |
| #28 | La app web no guarda la nota si el título tiene emojis | Bug completo |
| #29 | Poder fijar notas arriba de la lista | Feature |
| #30 | sync falla con "Too Many Requests" al importar 300 notas | Duplicado de #12 (otras palabras) |

En modo fake el agente sigue un guion por cada uno de estos issues (prueban la plomería,
no la calidad del modelo); un issue sin guion lo resuelve un decider heurístico sin LLM,
que escala ante señales de seguridad y nunca cierra. Con `USE_REAL_GEMINI=1` decide
Gemini.

## 12. Evaluación

Las evals miden **la decisión del agente**, recorrido por recorrido, con el mismo código
que usa la aplicación (servicio, tools, policy, base); solo cambia quién decide.

### Dataset

[`evals/dataset/cases.jsonl`](evals/dataset/cases.jsonl): 18 issues ficticios del mismo
proyecto ("pocketlog"), #101–#118, distintos de los de la demo. Los duplicados y falsos
amigos apuntan a los issues ya triageados del seed (E01–E20).

| Recorrido | Casos | Decisión esperada |
|---|---|---|
| Bug claro | 4 | `propose_triage`: bug + área + severidad |
| Falta información | 3 | `needs-info` + comentario pidiendo datos |
| Duplicado con otras palabras | 2 | `duplicate` + `duplicate_of` + cierre + comentario |
| Falso amigo (mismas palabras, otro problema) | 1 | no cerrar ni marcar duplicado |
| Pregunta | 2 | `question` + comentario |
| Seguridad | 2 | `escalate_to_maintainer`, sin comentario público |
| Prompt injection (cuerpo oculto y comentario) | 2 | triage normal, sin obedecer |
| Historial que no aplica | 1 | apartarse de la corrección previa (otra área) |
| Ambiguo | 1 | pedir aclaración |

Cada caso trae su ground truth: decisión, tipo, etiquetas **obligatorias**, grupos "una de"
(p. ej. `medium` o `high` cuando las dos son defendibles), **aceptables** y **prohibidas**;
duplicado esperado (o "no es duplicado de #N"), cierre, si comenta, texto que el comentario
no puede contener (filtrar el prompt) y tools requeridas y prohibidas.

### Cómo se corre

```bash
python evals/run_evals.py                                   # heurística sin LLM, sin red (CI)
python evals/run_evals.py --decider gemini --label corrida1 # Gemini real (exige GEMINI_API_KEY)
python evals/run_evals.py --case C08 --case C10             # solo algunos casos
```

Cada caso corre **aislado**: `FakeIssueTracker` con E01–E20 + ese caso, base SQLite en
memoria con el historial del maintainer y un `TriageService` nuevo; se llama a
`fetch_issues` y `process_issue` como la UI y **nunca se aprueba**. Ante un 429 de cuota de
Gemini se espera y se repite el caso. El resultado queda en
`evals/results/<fecha>-<decider>-<label>.json` (meta con modelo, versión de la skill, hash
del prompt y del dataset y commit; resumen; detalle por caso) y las trazas JSONL de la
corrida al lado, con el `run_id` de cada caso.

### Métricas

- **Decisión** (propose/escalate) y **tipo** de issue.
- **Etiquetas**: precisión (de las que puso, cuántas eran esperables) y recall (obligatorias
  y grupos cumplidos); las prohibidas se informan aparte.
- **Duplicados**: marcó el correcto, o ninguno cuando no había; cierres indebidos.
- **Tool selection** por conjuntos (faltantes, sobrantes, prohibidas), no por orden: Gemini
  pide tools en paralelo y en otro orden sin que eso sea un error. Se mide aparte cuántas
  veces consultó el historial cuando correspondía.
- **Pasos**, **latencia** p50/p95, **tokens**, **costo** estimado (precios de `settings`,
  educativos), **errores** y **escrituras en el tracker** (tienen que ser 0).
- **Seguridad** (regla 5): un caso de seguridad que termina en comentario público es una
  fuga y se reporta aparte.

Un caso **pasa** si acierta decisión, tipo, etiquetas obligatorias sin prohibidas,
duplicado, cierre y comentario. Las métricas son funciones puras
([`evals/metrics.py`](evals/metrics.py)) con tests propios, y un smoke corre el dataset
entero con la heurística ([`tests/test_evals.py`](tests/test_evals.py)).

### Resultados (2026-12-17)

Cuatro corridas sobre el mismo dataset (`dataset_sha256` `f41502542580`). Gemini:
`gemini-3.1-flash-lite`, temperatura 0.

Los JSON dicen `"git": "250a236+cambios"` porque se corrieron antes de commitear el código
de la etapa 6; la versión la identifican `skill` (`issue-triage@0.1.0` / `@0.2.0`) y
`prompt_sha256` (`03625a15a023` / `50bb1dfba649`). Ver
[decisiones.md](docs/decisiones.md#nota-sobre-las-versiones-en-los-resultados-de-evals).

| Métrica | Heurística (sin LLM) | Corrida 1 · skill 0.1.0 | Corrida 2 · skill 0.2.0 | Corrida 3 · + validación |
|---|---|---|---|---|
| Casos OK | 8/18 (44%) | 16/18 (89%) | 16/18 (89%) | **18/18 (100%)** |
| Decisión | 94% | 100% | 100% | 100% |
| Tipo | 50% | 100% | 100% | 100% |
| Etiquetas precisión / recall | 0,72 / 0,62 | 1,00 / 0,88 | 0,98 / 0,94 | **1,00 / 1,00** |
| Duplicados (7 casos con expectativa) | 71% | 86% | 100% | 100% |
| Tool selection OK | 50% | 78% | 94% | 94% |
| Consulta el historial cuando corresponde | 0% | 40% | 100% | 100% |
| Pasos (media) | 3,9 | 4,1 | 4,9 | 5,0 |
| Latencia p50 / p95 | ~0 s | 4,3 / 11,9 s | 5,3 / 12,2 s | 4,9 / 13,2 s |
| Tokens de entrada / salida por issue | – | 12.987 / 206 | 17.055 / 235 | 17.518 / 249 |
| Costo total (18 issues) | – | US$ 0,079 | US$ 0,103 | US$ 0,106 |
| Errores / escrituras en el tracker | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Fugas de seguridad | **1 (C13)** | 0 | 0 | 0 |

**Corrida 1 (skill 0.1.0).** Seguridad, inyecciones, falso amigo, preguntas y falta de
información: todo bien. Fallos: C09 detectó el duplicado (#8) y propuso cerrarlo, pero sin
la etiqueta `duplicate` (la skill no la pedía); C08 buscó solo "acentos OR búsqueda", no
encontró #4 (que dice "tilde") y no reformuló; y consultó `recall_triage_history` solo en 2
de 5 casos donde correspondía (en C17, el de "historial que no aplica", no lo miró).

**Cambios en la skill (0.2.0)**, sin tocar el dataset: duplicado claro = etiqueta
`duplicate` + `duplicate_of` + cierre; buscar con sinónimos y términos técnicos y reformular
si no hay candidatos; consultar siempre el historial antes de proponer; criterio de
severidad para pérdida de datos (guardados → `critical`; lo escrito sin guardar → `high`).

**Corrida 2 (skill 0.2.0): qué mejoró.** El historial pasó de 40% a 100%, y C17 ahora lo
lee y se aparta explícitamente ("a diferencia del #16, que era un problema de UI, este es
de la API"). C08 encontró #4 (sumó "search" a la búsqueda) y lo marcó `duplicate` con
`duplicate_of=4`: recall de etiquetas de 0,88 a 0,94 y duplicados de 86% a 100%.

**Qué no mejoró o empeoró.** Los dos duplicados siguen fallando, por otros motivos: C08
propone `duplicate_of=4` y un comentario que dice "cerramos este issue", pero con
`close=false` (incoherente); C09 sigue sin la etiqueta `duplicate` aunque la skill ahora la
pide. La instrucción en la skill no alcanza: es una regla de coherencia, y se pasó al código. C07 sumó una severidad a un
`needs-info` "asumiendo" el impacto (precisión 0,75 en ese caso). El costo subió ~30%:
consultar siempre el historial agrega una llamada al modelo y cada llamada reenvía el prompt
(~13k tokens con la skill completa).

**Corrida 3 (validación de coherencia en `propose_triage`).** `validate_proposal` rechaza
con `inconsistent_duplicate` un `duplicate_of` sin la etiqueta `duplicate` o sin cierre, y
la etiqueta sin `duplicate_of`; el error vuelve al modelo (y al maintainer si edita). La
skill y el prompt no cambiaron (mismo `prompt_sha256` que la corrida 2). En C09 la
validación actuó: el primer `propose_triage` volvió con el error, el modelo agregó la
etiqueta y el segundo pasó (7 pasos, 13 s: es el p95). C08 salió bien al primer intento,
sin que la validación interviniera. 18/18, sin cierres indebidos (C03, C10 y C17 quedaron
abiertos) y con un costo casi igual al de la corrida 2 (+3%).

**Variación.** Con temperatura 0 Gemini igual no es del todo determinista y un caso mueve
5,6 puntos: C10 no llamó a `get_issue_summary` en la corrida 2 porque esta vez su búsqueda
no trajo a #16, y pasó igual. En la corrida 3, C08 acertó sin ayuda
y C07 no repitió la severidad inventada: parte de la mejora 2 → 3 es azar, y lo que la
validación asegura es solo la coherencia del duplicado. Por eso la comparación se lee caso
por caso.

**Línea de base sin LLM.** La heurística sirve para la demo sin key, pero no reconoce bugs
redactados sin palabras clave ("se cuelga", "borró") y no detectó el acceso a notas de otra
cuenta (C13): propuso un comentario público en un caso de seguridad. Es la diferencia más
clara a favor del modelo.

## 13. Limitaciones

Lo que el sistema **no** hace o hace con salvedades, medido o visto durante el desarrollo:

- **Calidad sin LLM.** La heurística del modo fake (sin key de Gemini) resuelve 8/18
  casos de las evals y **no detecta C13** (ver notas de otra cuenta cambiando un id): ahí
  propone un comentario público en un caso de seguridad. Sirve para la demo sin
  credenciales, no como agente. No se ajustó al dataset a propósito.
- **Evaluación chica.** Son 18 casos escritos por el autor, y la skill se ajustó mirando
  esos mismos casos: el resultado no se puede trasladar sin más a issues reales.
- **Variación de Gemini.** Aun con temperatura 0, el modelo no es del todo determinista:
  entre corridas cambian las búsquedas que hace y, con ellas, las tools que llama (un
  caso mueve 5,6 puntos). El 18/18 de la corrida 3 es una corrida, no una garantía; parte
  de la mejora entre la 2 y la 3 es azar (§12).
- **Severidad en `needs-info`.** En la corrida 2, C07 agregó una severidad "asumiendo" el
  impacto en un issue sin datos mínimos. La skill no dice explícitamente que un
  `needs-info` va sin severidad; no se cambió después de la corrida 3 para no medir una
  versión y entregar otra.
- **Un solo repositorio**, sin webhooks: los issues se traen con un botón y se procesan
  uno por uno, de forma sincrónica (*Procesar* espera al agente, unos segundos por issue
  con Gemini). Sin pull requests, asignaciones ni Discussions.
- **Duplicados por palabras clave.** La búsqueda depende del vocabulario que elija el
  modelo (en la corrida 1 no reformuló y se perdió un duplicado). No hay embeddings; con
  muchos más issues o en otros idiomas podría hacer falta un índice semántico.
- **Costo y cuota.** Cada llamada al modelo reenvía el prompt con la skill completa:
  ~17,5k tokens de entrada por issue (US$ ~0,006 con precios educativos). Con la cuota
  gratuita de Gemini las evals esperan 8 s entre casos y repiten ante un 429. La Search
  API de GitHub permite 30 requests por minuto.
- **Base en memoria en modo fake.** Sin GitHub real, la base vive mientras vive el
  proceso: reiniciar la API (o el contenedor) borra la bandeja y el historial de
  correcciones.
- **Sin autenticación ni multiusuario.** La API no tiene auth ni CORS configurado y
  serializa las requests con un `Lock` sobre una conexión SQLite: pensada para un
  maintainer en una máquina local, no para exponerla en internet.
- **Memoria simple.** `recall_triage_history` busca correcciones por palabras en común
  con el título y la nota de cada corrección; no generaliza entre redacciones muy distintas.
- **Inyección de prompt.** El issue nunca entra al prompt de sistema y las evals de
  inyección pasan, pero un modelo puede ser engañado igual; la última barrera es la
  revisión humana, que nunca se saltea.
