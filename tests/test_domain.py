"""Tests de los modelos del dominio y de la máquina de estados."""
import pytest
from pydantic import ValidationError

from triage_agent.domain import (
    ALLOWED_TRANSITIONS,
    Issue,
    ProposalStatus,
    TriageProposal,
    can_transition,
)


def _proposal(**overrides) -> TriageProposal:
    data = {
        "issue_number": 30,
        "issue_type": "bug",
        "labels": ["bug", "duplicate"],
        "comment": "Duplicado de #12.",
        "close": True,
        "duplicate_of": 12,
        "confidence": 0.9,
        "rationale": "Mismo síntoma (429 al sincronizar) y mismo componente.",
    }
    return TriageProposal(**{**data, **overrides})


def test_issue_defaults():
    issue = Issue(number=1, title="t", author="a")
    assert issue.state == "open"
    assert issue.labels == [] and issue.comments == []


def test_proposal_starts_pending_review():
    assert _proposal().status is ProposalStatus.PENDING_REVIEW


def test_close_requires_duplicate_of():
    with pytest.raises(ValidationError, match="duplicado"):
        _proposal(duplicate_of=None)


def test_issue_cannot_duplicate_itself():
    with pytest.raises(ValidationError, match="sí mismo"):
        _proposal(duplicate_of=30)


def test_duplicate_candidate_without_closing_is_valid():
    """Regla de la skill: ante la duda, se menciona el candidato y no se cierra."""
    assert _proposal(close=False).duplicate_of == 12


@pytest.mark.parametrize("confidence", [-0.1, 1.5])
def test_confidence_must_be_between_0_and_1(confidence):
    with pytest.raises(ValidationError):
        _proposal(confidence=confidence)


def test_every_status_has_transitions_defined():
    assert set(ALLOWED_TRANSITIONS) == set(ProposalStatus)


@pytest.mark.parametrize("current, target", [
    ("fetched", "processing"),
    ("processing", "pending_review"),
    ("processing", "escalated"),
    ("pending_review", "approved"),
    ("approved", "applying"),
    ("applying", "apply_failed"),
    ("apply_failed", "applying"),  # reintento
    ("applying", "applied"),
])
def test_allowed_transitions(current, target):
    assert can_transition(ProposalStatus(current), ProposalStatus(target))


@pytest.mark.parametrize("current, target", [
    ("pending_review", "applying"),  # nunca se aplica sin aprobar
    ("processing", "approved"),      # el agente no se aprueba a sí mismo
    ("escalated", "approved"),
    ("rejected", "approved"),
    ("applied", "applying"),
])
def test_forbidden_transitions(current, target):
    assert not can_transition(ProposalStatus(current), ProposalStatus(target))
