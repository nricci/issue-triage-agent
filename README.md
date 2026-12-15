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

_La API y la interfaz se agregan en etapas posteriores._

## 11. Uso

_Pendiente._

## 12. Evaluación

_Pendiente. Plan en [Diseño §10](docs/diseno.md#10-plan-de-evaluación)._

## 13. Limitaciones

Ver alcance en [Diseño §4](docs/diseno.md#4-alcance).
