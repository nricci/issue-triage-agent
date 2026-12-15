"""Fixtures compartidas por los tests. Ninguna hace llamadas de red."""
import pytest

from triage_agent.domain import TriageCorrection
from triage_agent.integrations.fake import FakeIssueTracker
from triage_agent.integrations.seed_data import seed_numbers
from triage_agent.memory.db import connect
from triage_agent.memory.history import InMemoryTriageHistory
from triage_agent.memory.repository import TriageRepository


@pytest.fixture
def tracker() -> FakeIssueTracker:
    """Repo sandbox en memoria, nuevo para cada test (los cambios no se filtran entre tests)."""
    return FakeIssueTracker.from_seed()


@pytest.fixture
def num() -> dict[str, int]:
    """Clave del seed → número de issue (por ejemplo, num["N10"] == 30)."""
    return seed_numbers()


@pytest.fixture
def history() -> InMemoryTriageHistory:
    """Historial con dos correcciones del maintainer, para `recall_triage_history`."""
    return InMemoryTriageHistory([
        TriageCorrection(
            issue_number=4, issue_title="`pocketlog search` no encuentra palabras con tilde",
            proposed_labels=["bug", "area:cli", "severity:low"],
            final_labels=["bug", "area:cli", "severity:medium"],
            note="La búsqueda es funcionalidad principal de la CLI: no es cosmético, va medium.",
        ),
        TriageCorrection(
            issue_number=19, issue_title="El ejemplo de la API en la documentación usa un endpoint que ya no existe",
            proposed_labels=["bug", "area:api"],
            final_labels=["bug", "area:docs", "area:api", "severity:low"],
            note="Si el error está en un ejemplo de la documentación, también lleva area:docs.",
        ),
    ])


@pytest.fixture
def repo(tmp_path) -> TriageRepository:
    """Repositorio sobre una base SQLite nueva en un directorio temporal del test."""
    conn = connect(tmp_path / "triage.sqlite")
    yield TriageRepository(conn)
    conn.close()
