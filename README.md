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

_Pendiente._

## 9. Configuración

_Pendiente. Variables previstas en [`.env.example`](.env.example)._

## 10. Ejecución

_Pendiente._

## 11. Uso

_Pendiente._

## 12. Evaluación

_Pendiente. Plan en [Diseño §10](docs/diseno.md#10-plan-de-evaluación)._

## 13. Limitaciones

Ver alcance en [Diseño §4](docs/diseno.md#4-alcance).
