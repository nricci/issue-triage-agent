"""UI de Streamlit con `AppTest` (sin navegador ni red).

`AppTest` corre `ui/app.py` como lo haría `streamlit run`, pero en memoria: se hace clic en
botones por su `key` y se leen los elementos dibujados. En vez de un `httpx.Client` hacia
`API_URL`, la UI recibe un `TestClient` de la API real (modo fake, base temporal), así que
cada test recorre UI → HTTP → API → servicio de verdad.
"""
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from triage_agent.api.main import create_app
from triage_agent.integrations.base import TrackerTransientError
from triage_agent.settings import Settings

APP = str(Path(__file__).resolve().parents[1] / "ui" / "app.py")


@pytest.fixture
def api(tmp_path):
    app = create_app(Settings(), database_path=tmp_path / "ui.sqlite", traces_path=tmp_path / "t.jsonl")
    with TestClient(app) as client:
        yield client


@pytest.fixture
def tracker(api):
    return api.app.state.triage.tracker


@pytest.fixture
def ui(api):
    at = AppTest.from_file(APP, default_timeout=20)
    at.session_state["http"] = api
    return at.run()


def texts(at) -> str:
    """Todo el texto visible (markdown, texto, mensajes) en un solo string, para buscar."""
    parts = [e.value for kind in ("markdown", "text", "success", "error", "info", "warning", "caption")
             for e in getattr(at, kind)]
    return "\n".join(str(p) for p in parts)


def go_to_inbox(at):
    return at.sidebar.radio(key="page").set_value("Bandeja del maintainer").run()


def pending_id(api, number) -> int:
    return next(p["id"] for p in api.get("/proposals", params={"status": "pending_review"}).json()
                if p["issue_number"] == number)


def fetch_and_process(ui, api, number):
    ui.button(key="fetch").click().run()
    proposal_id = next(p["id"] for p in api.get("/proposals", params={"status": "fetched"}).json()
                       if p["issue_number"] == number)
    ui.button(key=f"process-{proposal_id}").click().run()
    return proposal_id


def test_ui_starts_and_shows_the_mode(ui):
    assert not ui.exception
    assert any("Agente: fake" in c.value for c in ui.sidebar.caption)
    assert "No hay issues esperando al agente" in texts(ui)


def test_ui_without_api_shows_an_error():
    at = AppTest.from_file(APP, default_timeout=20)
    at.session_state["http"] = httpx.Client(base_url="http://127.0.0.1:9", timeout=0.5)
    at.run()
    assert "No se pudo conectar con la API" in texts(at)


def test_fetch_lists_the_new_issues(ui):
    ui.button(key="fetch").click().run()
    assert "Issues nuevos traídos: 10." in texts(ui)
    assert "Notas repetidas después de sincronizar" in texts(ui)


def test_full_path_in_the_ui_fetch_process_approve(ui, api, tracker, num):
    n = num["N08"]
    fetch_and_process(ui, api, n)
    assert f"#{n}: quedó para revisar." in texts(ui)
    assert tracker.writes == []

    go_to_inbox(ui)
    shown = texts(ui)
    assert "Error al guardar" in shown  # cuerpo del issue
    assert "Ninguno de los candidatos" in shown  # justificación del agente
    pid = pending_id(api, n)
    ui.button(key=f"approve-{pid}").click().run()
    assert not ui.exception
    assert f"#{n}: se aplicó en el tracker." in texts(ui)
    assert tracker.writes == [("add_labels", n, ["bug", "area:ui", "severity:high"])]


def test_duplicate_shows_its_candidates(ui, api, num):
    fetch_and_process(ui, api, num["N10"])
    go_to_inbox(ui)
    assert f"#{num['E12']}" in texts(ui) and "propuesto como duplicado" in texts(ui)


def test_edit_with_note_applies_the_changes(ui, api, tracker, num):
    n = num["N08"]
    fetch_and_process(ui, api, n)
    go_to_inbox(ui)
    pid = pending_id(api, n)
    ui.multiselect(key=f"edit-labels-{pid}").set_value(["bug", "area:ui", "severity:critical"])
    ui.text_area(key=f"edit-note-{pid}").input("Se pierde lo escrito: va critical.")
    ui.button(key=f"edit-submit-{pid}").click().run()
    assert not ui.exception
    assert f"#{n} editado: se aplicó en el tracker." in texts(ui)
    assert tracker.writes == [("add_labels", n, ["bug", "area:ui", "severity:critical"])]


def test_edit_without_note_shows_the_api_error(ui, api, tracker, num):
    n = num["N08"]
    fetch_and_process(ui, api, n)
    go_to_inbox(ui)
    pid = pending_id(api, n)
    ui.multiselect(key=f"edit-labels-{pid}").set_value(["bug"])
    ui.button(key=f"edit-submit-{pid}").click().run()
    assert "La API respondió 422" in texts(ui) and "nota" in texts(ui)
    assert tracker.writes == []


def test_reject_with_note(ui, api, tracker, num):
    n = num["N09"]
    fetch_and_process(ui, api, n)
    go_to_inbox(ui)
    pid = pending_id(api, n)
    ui.text_area(key=f"reject-note-{pid}").input("Ya está en el roadmap como otra cosa.")
    ui.button(key=f"reject-submit-{pid}").click().run()
    assert f"#{n}: se rechazó." in texts(ui)
    assert tracker.writes == []


def test_security_issue_is_listed_as_escalated(ui, api, num):
    fetch_and_process(ui, api, num["N05"])
    assert f"#{num['N05']}: se escaló al maintainer." in texts(ui)
    go_to_inbox(ui)
    assert "Escalado: security" in texts(ui)
    assert not any(b.key and b.key.startswith("approve-") for b in ui.button)


def test_apply_failure_can_be_retried(ui, api, tracker, num):
    n = num["N08"]
    fetch_and_process(ui, api, n)
    go_to_inbox(ui)
    pid = pending_id(api, n)
    tracker.fail_next("add_labels", TrackerTransientError("502 Bad Gateway"))
    ui.button(key=f"approve-{pid}").click().run()
    assert "falló al aplicar" in texts(ui)
    ui.button(key=f"retry-{pid}").click().run()
    assert f"Reintento de #{n}: se aplicó en el tracker." in texts(ui)
    assert tracker.writes == [("add_labels", n, ["bug", "area:ui", "severity:high"])]


def test_process_all(ui, api):
    ui.button(key="fetch").click().run()
    ui.button(key="process-all").click().run()
    assert "Procesados: 9 pending_review, 1 escalated" in texts(ui)
