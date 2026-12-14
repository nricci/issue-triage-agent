# Progreso de implementación

Registro corto para retomar el trabajo entre sesiones. Al terminar cada sesión:
qué quedó hecho, qué se decidió y qué sigue. Lo más nuevo, arriba.

## Próximo paso

**Etapa 1 — arranque y spikes de riesgo** (ver plan):

1. Mandarle a Gabriel el cambio de caso con `docs/diseno.md` y confirmar la modalidad de entrega.
2. Crear el repo sandbox `triage-sandbox`, el token fine-grained y `scripts/seed_sandbox.py`
   con ~30 issues ficticios y sus etiquetas.
3. Spike GitHub: listar issues, buscar por texto, comentar con marcador oculto.
4. Spike Gemini: 3 issues ficticios → decisión estructurada con function calling.
5. Entorno Python (`requirements.txt`, settings) y copiar `runtime/` del curso.

## Decisiones vigentes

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

- 2026-12-13: Estructura completa del repo definida en `CLAUDE.md` como referencia
  para las próximas sesiones.
- 2026-12-13: Base del repo creada: diseño, skill borrador, README, `.env.example`,
  `CLAUDE.md` y este archivo.
