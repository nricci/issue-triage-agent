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

_Pendiente. Plan en [Diseño §10](docs/diseno.md#10-plan-de-evaluación)._

## 13. Limitaciones

Ver alcance en [Diseño §4](docs/diseno.md#4-alcance).
