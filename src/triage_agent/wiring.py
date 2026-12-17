"""Armado de la aplicación según la configuración: el único lugar que mira los modos reales.

`USE_REAL_GITHUB` y `USE_REAL_GEMINI` se leen acá y en ningún otro módulo (regla 8: modo
fake por defecto). La demo de consola y la API (etapa 5) piden un `TriageApp` a
`build_app(settings)` y trabajan solo con `app.service`.

| Variable              | 0 (por defecto)                         | 1                               |
|-----------------------|-----------------------------------------|---------------------------------|
| `USE_REAL_GITHUB`     | `FakeIssueTracker` con los datos del seed | `GitHubIssueTracker` (sandbox) |
| `USE_REAL_GEMINI`     | guiones N01–N10, si no `HeuristicDecider` | `GeminiDecider`                |
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from triage_agent.agent.decide import build_gemini_decider
from triage_agent.agent.fake_decider import HeuristicDecider, SeedScriptedDecider
from triage_agent.integrations.base import IssueTracker
from triage_agent.integrations.fake import FakeIssueTracker
from triage_agent.integrations.github import GitHubIssueTracker
from triage_agent.memory.db import connect
from triage_agent.memory.repository import TriageRepository
from triage_agent.runtime.traces import JsonlTraceStore
from triage_agent.service import DeciderFactory, TriageService
from triage_agent.settings import Settings


@dataclass
class TriageApp:
    """Lo que necesita quien usa el servicio: el servicio y cómo cerrarlo.

    `tracker`, `repo` y `traces` quedan expuestos solo para mostrar el estado en la demo; la UI y la
    API pasan siempre por `service` (dependencias entre capas de CLAUDE.md).
    """

    service: TriageService
    tracker: IssueTracker
    repo: TriageRepository
    traces: JsonlTraceStore
    description: str

    def close(self) -> None:
        self.repo.close()
        close = getattr(self.tracker, "close", None)
        if close is not None:
            close()


def build_tracker(settings: Settings) -> IssueTracker:
    if settings.use_real_github:
        return GitHubIssueTracker.from_settings(settings)
    return FakeIssueTracker.from_seed()


def build_decider_factory(settings: Settings) -> DeciderFactory:
    """Una fábrica que crea un decider nuevo por run (cada run tiene su conversación)."""
    if settings.use_real_gemini:
        api_key, model = settings.api_key_value(), settings.gemini_model

        def gemini(prompt: str, declarations: list[dict]):
            return build_gemini_decider(api_key, model, prompt, declarations)

        return gemini
    return lambda prompt, declarations: SeedScriptedDecider(fallback=HeuristicDecider)


def default_database_path(settings: Settings) -> str | Path:
    """La base vive lo mismo que el tracker.

    El `FakeIssueTracker` arranca del seed en cada proceso: con una base persistente, un
    reinicio dejaría triages de issues que el fake ya "olvidó" (y no los volvería a traer).
    Por eso en modo fake la base es en memoria; con GitHub real, `DATABASE_PATH`.
    """
    return settings.database_path if settings.use_real_github else ":memory:"


def describe(settings: Settings) -> str:
    agent = f"Gemini real ({settings.gemini_model})" if settings.use_real_gemini else "fake (guiones del seed + heurística)"
    github = f"real ({settings.github_repo})" if settings.use_real_github else "fake (seed en memoria)"
    return f"Agente: {agent} · GitHub: {github}"


def build_app(
    settings: Settings,
    *,
    database_path: str | Path | None = None,
    traces_path: str | Path | None = None,
) -> TriageApp:
    """Arma tracker, base, trazas, decider y servicio. Las rutas pisan las de `settings`."""
    tracker = build_tracker(settings)
    repo = TriageRepository(connect(database_path or default_database_path(settings)))
    traces = JsonlTraceStore(Path(traces_path or settings.traces_path))
    service = TriageService(tracker, repo, build_decider_factory(settings),
                            settings=settings, traces=traces)
    return TriageApp(service, tracker, repo, traces, describe(settings))
