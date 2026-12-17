"""API HTTP con `TestClient`: smoke de cada endpoint, recorrido completo y mapeo de errores.

Todo en modo fake (FakeIssueTracker + SeedScriptedDecider) y con base y trazas temporales.
El tracker se mira por `app.state.triage` solo para verificar qué se escribió.
"""
import pytest
from fastapi.testclient import TestClient

from triage_agent.api.main import create_app
from triage_agent.integrations.base import TrackerTransientError
from triage_agent.settings import Settings


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(), database_path=tmp_path / "api.sqlite", traces_path=tmp_path / "t.jsonl")
    with TestClient(app) as client:  # `with` corre el lifespan: cierra la base al salir
        yield client


@pytest.fixture
def tracker(client):
    return client.app.state.triage.tracker


@pytest.fixture
def fetched(client) -> dict[int, int]:
    """Número de issue → id de la propuesta, después de POST /issues/fetch."""
    response = client.post("/issues/fetch")
    assert response.status_code == 200
    return {item["issue_number"]: item["proposal_id"] for item in response.json()}


def process(client, proposal_id: int) -> dict:
    response = client.post(f"/proposals/{proposal_id}/process")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def pending(client, fetched, num) -> int:
    """N08 (bug completo) procesado: queda en pending_review."""
    proposal_id = fetched[num["N08"]]
    assert process(client, proposal_id)["status"] == "pending_review"
    return proposal_id


def test_health_reports_fake_mode(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert "Agente: fake" in body["mode"] and "GitHub: fake" in body["mode"]


def test_fetch_returns_the_ten_new_issues_with_title(client, num):
    body = client.post("/issues/fetch").json()
    assert sorted(i["issue_number"] for i in body) == sorted(num[f"N{k:02d}"] for k in range(1, 11))
    assert all(i["title"] and i["proposal_id"] for i in body)
    assert client.post("/issues/fetch").json() == []  # ya tienen triage abierto


def test_full_path_fetch_process_approve(client, fetched, tracker, num):
    proposal_id = fetched[num["N08"]]
    result = process(client, proposal_id)
    assert result["status"] == "pending_review"
    assert result["tools"][-1] == "propose_triage"
    assert tracker.writes == []  # nada escrito antes de aprobar

    inbox = client.get("/proposals", params={"status": "pending_review"}).json()
    assert [p["id"] for p in inbox] == [proposal_id]
    detail = client.get(f"/proposals/{proposal_id}").json()
    assert detail["labels"] == ["bug", "area:ui", "severity:high"]
    assert detail["rationale"] and detail["confidence"] is not None

    applied = client.post(f"/proposals/{proposal_id}/approve").json()
    assert applied["status"] == "applied" and applied["error"] is None
    assert tracker.writes == [("add_labels", num["N08"], ["bug", "area:ui", "severity:high"])]
    assert client.get(f"/proposals/{proposal_id}").json()["status"] == "applied"


def test_security_issue_is_escalated_and_cannot_be_approved(client, fetched, tracker, num):
    proposal_id = fetched[num["N05"]]
    assert process(client, proposal_id)["status"] == "escalated"
    detail = client.get(f"/proposals/{proposal_id}").json()
    assert detail["escalation_reason"] == "security"

    response = client.post(f"/proposals/{proposal_id}/approve")
    assert response.status_code == 409
    assert "escalated" in response.json()["detail"]
    assert tracker.writes == []


def test_list_joins_several_statuses(client, fetched, num):
    process(client, fetched[num["N05"]])
    process(client, fetched[num["N08"]])
    body = client.get("/proposals", params=[("status", "pending_review"), ("status", "escalated")]).json()
    assert {p["issue_number"] for p in body} == {num["N05"], num["N08"]}
    assert [p["id"] for p in body] == sorted(p["id"] for p in body)


@pytest.mark.parametrize("params", [{}, {"status": "inventado"}])
def test_list_requires_a_valid_status(client, params):
    assert client.get("/proposals", params=params).status_code == 422


def test_processing_twice_is_a_conflict(client, pending):
    assert client.post(f"/proposals/{pending}/process").status_code == 409


@pytest.mark.parametrize("method, path, body", [
    ("get", "/proposals/999", None),
    ("post", "/proposals/999/process", None),
    ("post", "/proposals/999/approve", None),
    ("post", "/proposals/999/edit", {"note": "x", "labels": ["bug"]}),
    ("post", "/proposals/999/reject", {"note": "x"}),
    ("post", "/proposals/999/retry", None),
])
def test_unknown_proposal_is_404(client, method, path, body):
    response = client.request(method.upper(), path, json=body)
    assert response.status_code == 404


def test_edit_applies_the_changes_and_records_the_note(client, pending, tracker, num):
    response = client.post(f"/proposals/{pending}/edit", json={
        "labels": ["bug", "area:ui", "severity:critical"],
        "note": "Se pierde lo escrito: es pérdida de datos, va critical.",
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied"
    assert tracker.writes == [("add_labels", num["N08"], ["bug", "area:ui", "severity:critical"])]
    detail = client.get(f"/proposals/{pending}").json()
    assert detail["labels"][-1] == "severity:critical"
    assert detail["review_note"].startswith("Se pierde lo escrito")


def test_edit_with_unknown_label_is_422_with_error_type(client, pending, tracker):
    response = client.post(f"/proposals/{pending}/edit", json={
        "labels": ["bug", "prioridad:alta"], "note": "Más urgente.",
    })
    assert response.status_code == 422
    body = response.json()
    assert body["error_type"] == "unknown_labels"
    assert body["metadata"]["unknown"] == ["prioridad:alta"]
    assert tracker.writes == []
    assert client.get(f"/proposals/{pending}").json()["status"] == "pending_review"


@pytest.mark.parametrize("body", [
    {"labels": ["bug"]},                                # falta la nota (lo valida FastAPI)
    {"labels": ["bug"], "note": "   "},                 # nota vacía (lo valida el servicio)
    {"note": "Sin cambios."},                           # ningún campo cambia
    {"note": "x", "severity": "high"},                  # campo que no existe
    {"note": "x", "close": True},                       # cerrar sin duplicado
])
def test_invalid_edit_is_422_and_writes_nothing(client, pending, tracker, body):
    assert client.post(f"/proposals/{pending}/edit", json=body).status_code == 422
    assert tracker.writes == []


def test_reject_writes_nothing_and_is_final(client, pending, tracker):
    response = client.post(f"/proposals/{pending}/reject", json={"note": "No es un bug: es el navegador."})
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert tracker.writes == []
    assert client.post(f"/proposals/{pending}/reject", json={"note": "otra vez"}).status_code == 409
    assert client.post(f"/proposals/{pending}/approve").status_code == 409


def test_reject_requires_a_note(client, pending):
    assert client.post(f"/proposals/{pending}/reject", json={"note": ""}).status_code == 422
    assert client.post(f"/proposals/{pending}/reject", json={}).status_code == 422


def test_apply_failure_shows_in_the_inbox_and_retry_applies(client, pending, tracker, num):
    tracker.fail_next("add_labels", TrackerTransientError("502 Bad Gateway"))
    failed = client.post(f"/proposals/{pending}/approve").json()
    assert failed["status"] == "apply_failed" and "502" in failed["error"]
    inbox = client.get("/proposals", params={"status": "apply_failed"}).json()
    assert [p["id"] for p in inbox] == [pending]

    retried = client.post(f"/proposals/{pending}/retry").json()
    assert retried["status"] == "applied"
    assert tracker.writes == [("add_labels", num["N08"], ["bug", "area:ui", "severity:high"])]
    assert client.post(f"/proposals/{pending}/retry").status_code == 409  # ya no está en apply_failed


def test_proposal_detail_has_title_body_and_candidates(client, fetched, num):
    proposal_id = fetched[num["N10"]]
    process(client, proposal_id)
    detail = client.get(f"/proposals/{proposal_id}").json()
    assert detail["issue_title"] and detail["issue_body"]
    assert num["E12"] in [c["number"] for c in detail["candidates"]]
    assert detail["duplicate_of"] == num["E12"] and detail["close"] is True


def test_labels_lists_the_repo_labels(client):
    names = [label["name"] for label in client.get("/labels").json()]
    assert "bug" in names and "area:ui" in names and len(names) == 14
