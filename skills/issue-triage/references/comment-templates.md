# Plantillas de comentario (borrador)

Todas las plantillas se completan con datos del issue; nunca se inventan valores.
El sistema agrega al final un marcador oculto `<!-- triage-agent:proposal=<id> -->`
para no comentar dos veces. El agente no lo escribe.

## Faltan datos para reproducir

> ¡Gracias por el reporte! Para poder reproducirlo necesitamos:
> {lista de datos faltantes}
> Mientras tanto lo marcamos como `needs-info`.

## Duplicado

> Gracias por reportarlo. Parece el mismo problema que #{número}: {resumen en una línea}.
> Cerramos este issue para seguir la conversación allá. Si ves una diferencia, avisanos y lo reabrimos.

## Pregunta

> ¡Gracias por la consulta! Esto se explica en {sección de la documentación}.
> Si después de leerla el problema sigue, contanos qué probaste.

## Pedir aclaración

> Gracias por abrir el issue. Para entender mejor el caso: {pregunta concreta}.
