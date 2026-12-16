"""`scripts/seed_sandbox.py --reset-new`: deja N01–N10 como recién sembrados (sin red)."""
import importlib.util
from pathlib import Path

import httpx
import pytest

from triage_agent.tools.write_tools import comment_with_marker

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_sandbox.py"
REPO = "nico/sandbox"


@pytest.fixture(scope="module")
def seed():
    """Importa el script como módulo (no es un paquete): como un `import` dinámico en TS."""
    spec = importlib.util.spec_from_file_location("seed_sandbox", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _issue(number, *, labels=(), state="open", comments=0):
    return {"number": number, "state": state, "comments": comments,
            "labels": [{"name": name} for name in labels]}


def test_untouched_issue_needs_nothing(seed):
    assert seed.reset_plan(REPO, _issue(21), []) == []


def test_triaged_duplicate_is_fully_reset(seed):
    comments = [
        {"id": 7, "body": "Comentario de una persona, sin marcador."},
        {"id": 8, "body": comment_with_marker("Duplicado de #1.", 3)},
    ]
    plan = seed.reset_plan(REPO, _issue(21, labels=["bug", "duplicate"], state="closed", comments=2), comments)
    assert [(m, p, j) for m, p, j, _ in plan] == [
        ("DELETE", f"/repos/{REPO}/issues/21/labels", None),
        ("DELETE", f"/repos/{REPO}/issues/comments/8", None),  # solo el del agente
        ("PATCH", f"/repos/{REPO}/issues/21", {"state": "open", "state_reason": "reopened"}),
    ]


def test_reset_new_dry_run_only_reads_and_apply_writes(seed, monkeypatch):
    monkeypatch.setattr(seed.time, "sleep", lambda s: None)
    issues = {28: _issue(28, labels=["bug", "area:ui"]), 21: _issue(21)}
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        number = int(request.url.path.rstrip("/").split("/")[-1]) if request.method == "GET" else None
        if request.method == "GET":
            return httpx.Response(200, json=issues[number])
        return httpx.Response(200, json={})

    numbers = {"N01": 21, "N08": 28}
    with httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler)) as client:
        assert seed.reset_new(client, REPO, numbers, apply=False) == 1
        assert all(method == "GET" for method, _ in requests)  # dry-run: ninguna escritura

        requests.clear()
        assert seed.reset_new(client, REPO, numbers, apply=True) == 1
        assert [r for r in requests if r[0] != "GET"] == [("DELETE", f"/repos/{REPO}/issues/28/labels")]
