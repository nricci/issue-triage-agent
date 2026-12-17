# Issue Triage Agent

Agente que hace triage de issues nuevos de GitHub (tipo, etiquetas, duplicados, pedido de
información) y escribe en el repositorio solo después de la aprobación del maintainer.

> **Estado:** diseño e inicio de la implementación. El detalle está en
> [`docs/diseno.md`](docs/diseno.md).

## 1. Nombre del proyecto

Issue Triage Agent.

## 2. Integrantes

- Nicolás Ricci

## 3. Problema

Clasificar y responder issues es repetitivo, pero no se puede automatizar a ciegas: un
cierre equivocado o una respuesta pública incorrecta afectan a quien reportó. Ver
[Diseño §1](docs/diseno.md#1-problema).

## 4. Usuario / destinatario

Maintainer de un repositorio: revisa, edita, aprueba o rechaza las propuestas del agente.

## 5. Descripción

Issue nuevo → el agente lo lee, busca duplicados y consulta etiquetas e historial → propone
una acción o escala → el maintainer decide → lo aprobado se escribe en GitHub. Ver
[Diseño §3](docs/diseno.md#3-caso-de-uso).

## 6. Arquitectura

_Pendiente. Diagrama preliminar en [Diseño §6](docs/diseno.md#6-arquitectura)._

## 7. Decisiones técnicas

_Pendiente._

## 8. Instalación

Desarrollado y probado con Python 3.14.

```bash
git clone <url-del-repo> issue-triage-agent
cd issue-triage-agent
python3 -m venv .venv
source .venv/bin/activate        # en cada terminal nueva
pip install -r requirements.txt
cp .env.example .env
```

## 9. Configuración

Todas las variables están en [`.env.example`](.env.example) y se validan al arrancar
(`src/triage_agent/settings.py`). **Por defecto todo corre en modo fake**: sin llamadas a
Gemini ni a GitHub y sin credenciales.

| Variable | Para qué |
|---|---|
| `USE_REAL_GEMINI`, `GEMINI_API_KEY`, `GEMINI_MODEL` | Usar Gemini de verdad (`1` exige la key). |
| `USE_REAL_GITHUB`, `GITHUB_TOKEN`, `GITHUB_REPO` | Usar el repo sandbox (`1` exige el token; el repo va como `owner/repo`). |
| `DATABASE_PATH`, `TRACES_PATH` | SQLite local y trazas JSONL. |
| `AGENT_MAX_*`, `REQUEST_TIMEOUT_SECONDS`, `MAX_RETRIES` | Límites del agente y de las llamadas. |

**Token de GitHub:** fine-grained, con acceso solo al repo sandbox y permisos
*Issues: Read and write* (más *Metadata: Read-only*, que GitHub agrega solo). Ningún otro
permiso.

**Repo sandbox:** crear un repo vacío (p. ej. `triage-sandbox`), completar `GITHUB_TOKEN`
y `GITHUB_REPO` y sembrarlo (ver §10).

## 10. Ejecución

Con el venv activado y desde la raíz del repo:

```bash
pytest                                              # tests (sin red)
python scripts/seed_sandbox.py                      # dry-run del seed: muestra qué crearía
python scripts/seed_sandbox.py --apply --prune-labels   # crea etiquetas y 30 issues en el sandbox
```

Spikes de la etapa 1 (pruebas descartables contra los servicios reales):

```bash
python scripts/spikes/gemini_function_calling.py    # 3 issues → decisión con function calling
python scripts/spikes/github_api.py                 # listar y buscar issues (solo lectura)
python scripts/spikes/github_api.py --comment       # comentario con marcador, idempotente
python scripts/spikes/github_api.py --cleanup       # borra el comentario del spike
```

### API + UI con Docker (modo fake por defecto)

```bash
docker compose up --build
```

- UI del maintainer: <http://localhost:8501>
- API (OpenAPI interactivo): <http://localhost:8000/docs>

Sin `.env` (o con `USE_REAL_*=0`) no hay llamadas a Gemini ni a GitHub: el tracker es un
fake con los 30 issues del seed y la base vive en memoria (al reiniciar, vuelve a estar
como recién sembrado). Con `USE_REAL_GITHUB=1` y `USE_REAL_GEMINI=1` en `.env`, el mismo
compose trabaja contra el sandbox con Gemini; la base persiste en `./data`.

### API + UI sin Docker

```bash
uvicorn triage_agent.api.main:create_app --factory --app-dir src     # terminal 1
API_URL=http://localhost:8000 streamlit run ui/app.py                # terminal 2
```

## 11. Uso

1. **Issues nuevos** → *Traer issues nuevos* (abiertos, sin etiquetas y sin triage
   previo) → *Procesar* uno o *Procesar todos*. El agente solo propone o escala: nada se
   escribe en GitHub en este paso.
2. **Bandeja del maintainer**:
   - *Para revisar*: el issue (texto plano), la propuesta (tipo, etiquetas, cierre como
     duplicado, comentario público), la confianza, la justificación y los posibles
     duplicados que vio el agente. Acciones: *Aprobar y aplicar*, *Editar y aplicar*
     (con nota obligatoria, que queda en la memoria del agente) o *Rechazar* (con nota,
     sin escribir).
   - *Escalados*: reportes de seguridad; no se publica nada.
   - *Error al aplicar*: el error y *Reintentar* (sin duplicar el comentario).
   - *Resueltos*: aplicados y rechazados.

En modo fake el agente sigue los guiones de los 10 issues nuevos del seed (#21–#30); un
issue sin guion lo resuelve un decider heurístico sin LLM, que escala ante señales de
seguridad y nunca cierra.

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
python evals/run_evals.py --decider gemini --label corrida1 # Gemini real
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

Ver alcance en [Diseño §4](docs/diseno.md#4-alcance).
