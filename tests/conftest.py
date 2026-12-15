"""Fixtures compartidas por los tests. Ninguna hace llamadas de red."""
import pytest

from triage_agent.integrations.fake import FakeIssueTracker
from triage_agent.integrations.seed_data import seed_numbers


@pytest.fixture
def tracker() -> FakeIssueTracker:
    """Repo sandbox en memoria, nuevo para cada test (los cambios no se filtran entre tests)."""
    return FakeIssueTracker.from_seed()


@pytest.fixture
def num() -> dict[str, int]:
    """Clave del seed → número de issue (por ejemplo, num["N10"] == 30)."""
    return seed_numbers()
