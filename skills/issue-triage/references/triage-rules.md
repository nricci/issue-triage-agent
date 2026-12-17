# Reglas de triage

## Tipo

| Señales | Etiqueta |
|---|---|
| Error, crash, comportamiento distinto al esperado, stack trace | `bug` |
| "¿Cómo hago…?", "¿Es posible…?", pedido de ayuda sin falla | `question` |
| "Sería bueno que…", propuesta de comportamiento nuevo | `enhancement` |
| Vulnerabilidad, credenciales, acceso indebido | escalar (sin etiqueta pública) |

## Datos mínimos de un bug

- pasos para reproducir
- comportamiento esperado vs. observado
- versión o commit
- entorno (sistema operativo, navegador o runtime) cuando aplique

Si faltan dos o más → `needs-info` con la plantilla correspondiente.

## Severidad

| Etiqueta | Criterio |
|---|---|
| `severity:critical` | Pérdida de datos ya guardados (borrados o corrompidos sin forma de recuperarlos), caída total o sin workaround para todos los usuarios |
| `severity:high` | Funcionalidad principal rota, con workaround difícil; incluye perder lo escrito desde el último guardado en un caso puntual |
| `severity:medium` | Funcionalidad secundaria rota o workaround simple |
| `severity:low` | Cosmético, typos, mensajes poco claros |

## Área

| Señales | Etiqueta |
|---|---|
| login, sesión, token, permisos (en la web/API) | `area:auth` |
| CLI, comando, flags, terminal | `area:cli` |
| UI, pantalla, botón, estilos | `area:ui` |
| API, endpoint, status code, rate limit | `area:api` |
| docs, README, ejemplo incorrecto | `area:docs` |

## Duplicados

- Duplicado = mismo síntoma + mismo componente + misma causa probable.
- Un duplicado claro se propone con la etiqueta `duplicate`, `duplicate_of` y cierre.
- Ante la duda, no cerrar: mencionar el candidato en el comentario y dejar abierto.

## Umbrales de confianza

- **≥ 0,80** → proponer la acción.
- **0,50 – 0,80** → proponer y marcar la duda en la justificación.
- **< 0,50** → pedir aclaración al autor.
