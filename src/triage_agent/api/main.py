"""API HTTP del agente de triage (FastAPI), sobre `wiring.build_app`.

La API solo traduce HTTP ↔ `TriageService`: no llama a tools ni al `IssueTracker`
(dependencias entre capas de CLAUDE.md). Para levantarla:

    uvicorn triage_agent.api.main:create_app --factory --port 8000

| Método y ruta                     | Servicio                  | Devuelve           |
|-----------------------------------|---------------------------|--------------------|
| `GET  /health`                    | —                         | modo (fake/real)   |
| `POST /issues/fetch`              | `fetch_issues`            | `FetchedIssue[]`   |
| `POST /proposals/{id}/process`    | `process_issue`           | `ProcessResult`    |
| `GET  /labels`                    | `repo_labels`             | `Label[]`          |
| `GET  /proposals?status=...`      | `list_proposals`          | `ProposalRecord[]` |
| `GET  /proposals/{id}`            | `get_proposal`            | `ProposalRecord`   |
| `POST /proposals/{id}/approve`    | `approve`                 | `ApplyResult`      |
| `POST /proposals/{id}/edit`       | `edit`                    | `ApplyResult`      |
| `POST /proposals/{id}/reject`     | `reject`                  | `ProposalRecord`   |
| `POST /proposals/{id}/retry`      | `retry_apply`             | `ApplyResult`      |

Errores del servicio → HTTP: propuesta inexistente → 404, `StateConflictError` → 409,
`InvalidProposalError` y `ValueError` → 422 (el mismo código que usa FastAPI para un body
inválido).

Un solo proceso: el tracker fake y la conexión SQLite se comparten entre requests. Los
endpoints son sincrónicos (FastAPI los corre en un pool de threads), así que un `Lock`
serializa las llamadas al servicio: alcanza para un maintainer y una demo, y evita que dos
requests mezclen transacciones en la misma conexión. `process` espera a que el agente
termine (con Gemini real, unos segundos).
"""
from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from triage_agent.domain import IssueType, Label
from triage_agent.domain import ProposalStatus as S
from triage_agent.memory.repository import ProposalRecord
from triage_agent.service import (
    ApplyResult,
    FetchedIssue,
    ProcessResult,
    StateConflictError,
    TriageService,
)
from triage_agent.settings import Settings
from triage_agent.tools.draft_tools import InvalidProposalError
from triage_agent.wiring import TriageApp, build_app


# --- Bodies de los requests ----------------------------------------------------------


class EditRequest(BaseModel):
    """Solo viajan los campos que cambian; los que no se mandan quedan como los propuso el agente."""

    model_config = ConfigDict(extra="forbid")

    note: str
    issue_type: IssueType | None = None
    labels: list[str] | None = None
    comment: str | None = None
    close: bool | None = None
    duplicate_of: int | None = None

    def changes(self) -> dict:
        # exclude_unset: distingue "no lo mandé" de "lo mandé en null" (p. ej. quitar duplicate_of).
        return self.model_dump(exclude_unset=True, exclude={"note"})


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str


# --- Armado --------------------------------------------------------------------------


def create_app(
    settings: Settings | None = None,
    *,
    database_path: str | Path | None = None,
    traces_path: str | Path | None = None,
) -> FastAPI:
    """Arma la API. Sin argumentos lee `.env` (lo usa `uvicorn --factory`); los tests pasan rutas temporales."""
    settings = settings or Settings.from_env()
    triage = build_app(settings, database_path=database_path, traces_path=traces_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        triage.close()

    app = FastAPI(title="Issue Triage Agent", lifespan=lifespan)
    app.state.triage = triage
    app.state.lock = threading.Lock()
    _register_error_handlers(app)
    _register_routes(app)
    return app


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StateConflictError)
    async def conflict(_: Request, exc: StateConflictError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    # Va antes que ValueError: FastAPI elige el handler de la clase más específica.
    @app.exception_handler(InvalidProposalError)
    async def invalid_proposal(_: Request, exc: InvalidProposalError):
        return JSONResponse(status_code=422, content={
            "detail": str(exc), "error_type": exc.error_type, "metadata": exc.metadata,
        })

    @app.exception_handler(ValueError)
    async def invalid_request(_: Request, exc: ValueError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})


def _service(request: Request) -> TriageService:
    triage: TriageApp = request.app.state.triage
    return triage.service


def _lock(request: Request) -> threading.Lock:
    return request.app.state.lock


def _require(service: TriageService, proposal_id: int) -> ProposalRecord:
    record = service.get_proposal(proposal_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"La propuesta {proposal_id} no existe.")
    return record


def _register_routes(app: FastAPI) -> None:
    @app.get("/health")
    def health(request: Request) -> dict:
        return {"status": "ok", "mode": request.app.state.triage.description}

    @app.post("/issues/fetch")
    def fetch_issues(request: Request) -> list[FetchedIssue]:
        with _lock(request):
            return _service(request).fetch_issues()

    @app.get("/labels")
    def labels(request: Request) -> list[Label]:
        with _lock(request):
            return _service(request).repo_labels()

    @app.get("/proposals")
    def list_proposals(
        request: Request, status: Annotated[list[S], Query(min_length=1)],
    ) -> list[ProposalRecord]:
        """`?status=pending_review&status=escalated` junta varios estados, ordenados por id."""
        service = _service(request)
        with _lock(request):
            records = [r for s in status for r in service.list_proposals(s)]
        return sorted(records, key=lambda r: r.id)

    @app.get("/proposals/{proposal_id}")
    def get_proposal(request: Request, proposal_id: int) -> ProposalRecord:
        with _lock(request):
            return _require(_service(request), proposal_id)

    @app.post("/proposals/{proposal_id}/process")
    def process(request: Request, proposal_id: int) -> ProcessResult:
        service = _service(request)
        with _lock(request):
            _require(service, proposal_id)
            return service.process_issue(proposal_id)

    @app.post("/proposals/{proposal_id}/approve")
    def approve(request: Request, proposal_id: int) -> ApplyResult:
        service = _service(request)
        with _lock(request):
            _require(service, proposal_id)
            return service.approve(proposal_id)

    @app.post("/proposals/{proposal_id}/edit")
    def edit(request: Request, proposal_id: int, body: EditRequest) -> ApplyResult:
        service = _service(request)
        with _lock(request):
            _require(service, proposal_id)
            return service.edit(proposal_id, body.changes(), body.note)

    @app.post("/proposals/{proposal_id}/reject")
    def reject(request: Request, proposal_id: int, body: RejectRequest) -> ProposalRecord:
        service = _service(request)
        with _lock(request):
            _require(service, proposal_id)
            return service.reject(proposal_id, body.note)

    @app.post("/proposals/{proposal_id}/retry")
    def retry(request: Request, proposal_id: int) -> ApplyResult:
        service = _service(request)
        with _lock(request):
            _require(service, proposal_id)
            return service.retry_apply(proposal_id)
