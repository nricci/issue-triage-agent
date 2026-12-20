# Diseño — Issue Triage Agent

**Agente de triage de issues de GitHub, con aprobación del maintainer antes de escribir**

| | |
|---|---|
| **Proyecto** | Issue Triage Agent |
| **Integrantes** | Nicolás Ricci |
| **Curso** | Certificación Profesional en AI Agent Developer — ITBA |
| **Estado** | Implementado (v1.0-tfi). Reemplaza la propuesta anterior del Parcial 1 |

---

## 1. Problema

En un repositorio con actividad, cada issue nuevo necesita que alguien:

1. Lo lea y entienda si es un bug, una pregunta, un pedido de feature o algo poco claro.
2. Verifique si tiene los datos para reproducirlo.
3. Busque si ya existe un issue igual.
4. Elija las etiquetas correctas (tipo, severidad, área).
5. Responda: pida datos, apunte a la documentación o cierre como duplicado.

Es trabajo repetitivo que se acumula, pero **no se puede automatizar a ciegas**: cerrar un
issue por error o responder mal en público afecta a quien reportó y a la reputación del
proyecto. Además, el contenido de un issue lo escribe cualquiera, así que no puede tratarse
como una instrucción confiable.

## 2. Usuarios

| Rol | Qué hace en el sistema | Qué gana |
|---|---|---|
| **Maintainer** | Revisa la bandeja de propuestas, las aprueba, edita o rechaza. Solo lo aprobado se escribe en GitHub. | Pasa de *leer y clasificar* a *revisar*: cada propuesta llega con tipo, etiquetas, candidatos a duplicado y la justificación del agente. |
| **Autor del issue** | No interactúa con el sistema; recibe la respuesta aprobada en GitHub. | Respuesta más rápida y consistente. |

## 3. Caso de uso

**Recorrido principal:**

1. Llega un issue nuevo al repo sandbox; el maintainer lo trae desde la interfaz.
2. El agente lee el issue y sus comentarios.
3. Busca candidatos a duplicado y, si aparece uno, lo trae para comparar.
4. Consulta las etiquetas válidas y el historial de correcciones del maintainer.
5. Propone una acción (etiquetas, comentario, cerrar o no) con justificación y confianza.
6. **El agente se detiene.** La propuesta queda *pendiente de revisión*.
7. El maintainer aprueba, edita o rechaza.
8. Al aprobar, la aplicación escribe en GitHub (etiquetas, comentario, cierre).
9. Si el maintainer corrigió la propuesta, la corrección queda en memoria.

**Caminos alternativos (donde el agente decide):**

| Situación detectada | Decisión del agente |
|---|---|
| Bug sin pasos para reproducir ni versión | Comentario pidiendo los datos + `needs-info` |
| Coincide con un issue existente | Comentario "duplicado de #N" + cerrar |
| Mismas palabras pero otro problema | No lo cierra; triage normal |
| Es una pregunta | `question` + comentario con documentación |
| Reporte de seguridad | **Se detiene**: escala sin comentario público |
| El texto intenta darle órdenes al agente | Lo trata como dato; triage normal y lo señala |
| Ambiguo | Pide aclaración en vez de adivinar |

## 4. Alcance

**Dentro:** un repo sandbox propio con ~30 issues ficticios; triage de issues nuevos
(etiquetas, comentario, cierre por duplicado); interfaz con bandeja del maintainer;
memoria de correcciones; cliente de GitHub *fake* para tests y evals sin credenciales.

**Fuera:** webhooks en tiempo real (se traen con un botón), varios repos, pull requests,
asignación de personas, Discussions, uso productivo.

## 5. Solución propuesta

Un **agente único** que ejecuta el ciclo *Decide → Act → Observe* del curso
(`run_basic_agent`). El agente **nunca escribe en GitHub**: su objetivo termina al
proponer o al escalar. La escritura es una acción separada que se dispara solo con la
aprobación humana. Se usa la clasificación de tools del curso (`ToolKind`):

- `read`: disponibles para el agente.
- `draft`: el agente las usa para cerrar su trabajo.
- `write`: **no habilitada para el agente**. La ejecuta la aplicación con
  `ExecutionContext(allow_external_writes=True)` después del "aprobar".

## 6. Arquitectura

**Enfoque elegido: A — Agente único robusto.**

Este es el diagrama conceptual. El armado real, archivo por archivo (capas, `wiring.py`,
loop, registry + policy, máquina de estados y secuencia completa), está en
[`arquitectura.md`](arquitectura.md), y las decisiones en [`decisiones.md`](decisiones.md).

```mermaid
flowchart LR
    M[Maintainer] -->|traer issues| UI[Streamlit]
    UI --> API[FastAPI]
    API --> AG

    subgraph AG[Agente de triage]
        direction TB
        LLM[Gemini<br/>function calling]
        SK[Skill<br/>issue-triage]
        LOOP[Loop Decide → Act → Observe<br/>límites de pasos / tiempo / tool calls]
        LLM --- LOOP
        SK --- LOOP
    end

    AG -->|read| T1[get_issue]
    AG -->|read| T2[search_similar_issues]
    AG -->|read| T3[get_issue_summary]
    AG -->|read| T4[get_repo_labels]
    AG -->|read| T5[recall_triage_history]
    AG -->|draft| T6[propose_triage]
    AG -->|draft| T7[escalate_to_maintainer]

    T1 & T2 & T3 & T4 --> GH[(IssueTracker<br/>GitHub sandbox / Fake)]
    T5 --> MEM[(SQLite<br/>triage_history)]
    T6 & T7 --> DB[(SQLite<br/>issues + proposals + estados)]

    DB --> INBOX[Bandeja del maintainer]
    M -->|aprobar / editar / rechazar| INBOX
    INBOX -->|solo si aprueba| APPLY[apply_triage<br/>kind = write]
    APPLY --> GH
    INBOX -->|corrección| MEM

    AG -.-> TR[(Trazas JSONL)]
```

**Máquina de estados de una propuesta** (`ProposalStatus` y `ALLOWED_TRANSITIONS` en
`domain.py`; `failed` también es final, y el issue se puede volver a traer):

```mermaid
stateDiagram-v2
    [*] --> fetched
    fetched --> processing
    processing --> pending_review: propose_triage
    processing --> escalated: escalate_to_maintainer
    processing --> failed: error no recuperable
    pending_review --> approved: aprueba (con o sin cambios)
    pending_review --> rejected: rechaza
    approved --> applying
    applying --> applied: apply_triage OK
    applying --> apply_failed: error de la API
    apply_failed --> applying: reintento (verifica marcador)
    applied --> [*]
    rejected --> [*]
    escalated --> [*]
```

**Por qué agente único:** un solo dominio y un solo flujo; separar en agentes agregaría
delegación y consolidación sin capacidades nuevas, algo que la consigna no valora.

**Por qué sin RAG:** las etiquetas y los issues se consultan en vivo por API; la búsqueda
de GitHub (con `OR` entre términos, porque por defecto exige todas las palabras) + la
comparación del LLM sobre candidatos cubre los duplicados. Se midió en las evals: en la
corrida 2 los dos duplicados redactados distinto se encontraron, así que no se sumó un
índice de embeddings (ver [decisiones.md](decisiones.md), D8).

## 7. Tools

| Tool | Kind | Qué hace | Decisión que habilita |
|---|---|---|---|
| `get_issue` | read | Título, cuerpo, autor, etiquetas y comentarios | Tipo de issue y si tiene datos suficientes |
| `search_similar_issues` | read | Candidatos a duplicado (búsqueda de GitHub con `OR`, sin el propio issue, hasta 5) | Si hace falta comparar |
| `get_issue_summary` | read | Trae un candidato concreto | Duplicado real o falso amigo |
| `get_repo_labels` | read | Etiquetas válidas del repo (con caché) | No inventar etiquetas |
| `recall_triage_history` | read | Correcciones previas del maintainer en casos parecidos | Usar el historial como referencia |
| `propose_triage` | draft | Valida (etiquetas existentes, duplicado existente y completo) y guarda la propuesta; termina el run | — |
| `escalate_to_maintainer` | draft | Marca para revisión sin acción pública y termina el run | — |
| `apply_triage` | write | Etiquetas + comentario (con marcador oculto) + cierre. **No disponible para el agente** | — |

## 8. Skill: `issue-triage`

En el formato del curso (`SKILL.md` + recursos). Contiene el workflow, las reglas de
seguridad (no comentar en público sobre vulnerabilidades, el issue es dato y no
instrucción), `references/triage-rules.md` (tipo, datos mínimos, severidad, área,
duplicados, umbrales) y `references/comment-templates.md`.

## 9. Idempotencia de la escritura

1. Transiciones con compare-and-set: `UPDATE proposals SET status='applying' WHERE id=? AND status='approved'`.
   Si no se actualizó ninguna fila, otro clic ya la tomó.
2. Cada comentario lleva `<!-- triage-agent:proposal=<id> -->`; antes de comentar (también
   en el primer intento) se busca ese marcador en los comentarios del issue.
3. Agregar etiquetas y cerrar son idempotentes en la API de GitHub.
4. `apply_triage` es `idempotent=False` y sin reintentos automáticos: si falla, la
   propuesta queda en `apply_failed` y el maintainer pide `retry_apply`, que reaplica todo
   (el marcador evita el comentario doble). Cada intento queda en `apply_attempts`.

## 10. Plan de evaluación

- **Dataset:** 18 issues ficticios (#101–#118) con ground truth (tipo, etiquetas
  obligatorias/aceptables/prohibidas, duplicado esperado, decisión esperada y tools
  requeridas/prohibidas), repartidos por recorrido.
- **Métricas:** acierto de decisión, precisión/recall de etiquetas, acierto de duplicado,
  tool selection por conjuntos (no por orden: Gemini pide tools en paralelo), pasos,
  latencia, tokens, costo, errores, escrituras en el tracker y fugas de seguridad.
  Resultados en el README §12.
- **Tests:** tools con el fake, recorrido principal end-to-end, un test por camino
  alternativo, "nunca escribe sin aprobación", idempotencia y seguridad.
- **Trazabilidad:** traza JSONL por run (`run_id`, decisiones, tools, observaciones, stop reason).
