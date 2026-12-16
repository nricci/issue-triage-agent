"""`GitHubIssueTracker` contra un GitHub simulado con `httpx.MockTransport` (sin red).

`GitHubStub` responde como la API REST para el repo `nico/sandbox`: issues, comentarios
paginados con el header `Link`, etiquetas y búsqueda. Registra cada request para verificar
qué se mandó, y permite forzar una respuesta (`fail`) o una excepción de red (`raise_`).
"""
import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from triage_agent.integrations.base import (
    IssueNotFoundError,
    IssueTracker,
    TrackerError,
    TrackerTransientError,
)
from triage_agent.integrations.github import GitHubIssueTracker
from triage_agent.settings import Settings

REPO = "nico/sandbox"
BASE = f"/repos/{REPO}"


class GitHubStub:
    def __init__(self):
        self.labels = ["bug", "needs-info", "duplicate", "area:cli"]
        self.issues = {
            1: {"number": 1, "title": "sync duplica notas", "body": "Pasos...", "state": "open",
                "user": {"login": "ana"}, "labels": [{"name": "bug"}], "comments": 0},
            2: {"number": 2, "title": "Se rompe", "body": None, "state": "open",
                "user": {"login": "beto"}, "labels": [], "comments": 0},
            3: {"number": 3, "title": "Un PR", "state": "open", "user": {"login": "c"},
                "labels": [], "comments": 0, "pull_request": {"url": "..."}},
        }
        self.comments: dict[int, list[dict]] = {1: [], 2: []}
        self.requests: list[httpx.Request] = []
        self._fail: list[tuple[httpx.Response, object]] = []
        self._raise: list[Exception] = []

    def fail(self, status: int, headers: dict | None = None, message: str = "error", *,
             when=None) -> None:
        """La próxima request (o la próxima que cumpla `when(request)`) responde `status`."""
        self._fail.append((httpx.Response(status, headers=headers, json={"message": message}), when))

    def raise_(self, exc: Exception) -> None:
        self._raise.append(exc)

    def writes(self) -> list[tuple[str, str, dict]]:
        return [(r.method, r.url.path, json.loads(r.content)) for r in self.requests
                if r.method != "GET"]

    # --- handler de httpx.MockTransport ----------------------------------------------

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._raise:
            raise self._raise.pop(0)
        for index, (response, when) in enumerate(self._fail):
            if when is None or when(request):
                return self._fail.pop(index)[0]
        path, query = request.url.path, parse_qs(urlparse(str(request.url)).query)
        body = json.loads(request.content) if request.content else {}
        parts = path.removeprefix(BASE).strip("/").split("/")

        if path == "/search/issues":
            # Búsqueda mínima: alcanza con que una palabra (no calificador ni OR) esté en el título.
            words = [w for w in query["q"][0].split() if ":" not in w and w != "OR"]
            items = [i for i in self.issues.values() if "pull_request" not in i
                     and any(w.lower() in i["title"].lower() for w in words)]
            return httpx.Response(200, json={"total_count": len(items), "items": items})
        if parts == ["labels"]:
            return self._page(request, [{"name": n, "description": None} for n in self.labels])
        if parts == ["issues"]:
            items = [i for i in self.issues.values() if i["state"] == query.get("state", ["open"])[0]]
            return self._page(request, items)

        number = int(parts[1])
        issue = self.issues.get(number)
        if issue is None:
            return httpx.Response(404, json={"message": "Not Found"})
        if len(parts) == 2 and request.method == "GET":
            return httpx.Response(200, json=issue)
        if len(parts) == 2 and request.method == "PATCH":
            issue.update(body)
            return httpx.Response(200, json=issue)
        if parts[2] == "comments" and request.method == "GET":
            return self._page(request, self.comments[number])
        if parts[2] == "comments" and request.method == "POST":
            self.comments[number].append({"user": {"login": "maintainer"}, "body": body["body"]})
            issue["comments"] += 1
            return httpx.Response(201, json={"id": 99, "body": body["body"]})
        if parts[2] == "labels" and request.method == "POST":
            for name in body["labels"]:  # GitHub crearía las que no existen
                if {"name": name} not in issue["labels"]:
                    issue["labels"].append({"name": name})
            return httpx.Response(200, json=issue["labels"])
        return httpx.Response(405)

    @staticmethod
    def _page(request: httpx.Request, items: list) -> httpx.Response:
        """Pagina como GitHub: `per_page` y `page`, con `Link: <...>; rel="next"`."""
        params = parse_qs(urlparse(str(request.url)).query)
        per_page, page = int(params.get("per_page", ["30"])[0]), int(params.get("page", ["1"])[0])
        chunk = items[(page - 1) * per_page: page * per_page]
        headers = {}
        if page * per_page < len(items):
            nxt = request.url.copy_merge_params({"page": page + 1, "per_page": per_page})
            headers["link"] = f'<{nxt}>; rel="next"'
        return httpx.Response(200, json=chunk, headers=headers)


@pytest.fixture
def gh() -> GitHubStub:
    return GitHubStub()


@pytest.fixture
def tracker_gh(gh) -> GitHubIssueTracker:
    with GitHubIssueTracker(REPO, "tok-123", transport=httpx.MockTransport(gh)) as tracker:
        yield tracker


# --- Contrato y configuración --------------------------------------------------------------

def test_github_tracker_fulfills_the_contract(tracker_gh):
    assert isinstance(tracker_gh, IssueTracker)


def test_requests_carry_auth_and_api_version(tracker_gh, gh):
    tracker_gh.list_labels()
    headers = gh.requests[0].headers
    assert headers["authorization"] == "Bearer tok-123"
    assert headers["x-github-api-version"] == "2022-11-28"
    assert headers["accept"] == "application/vnd.github+json"


def test_from_settings_uses_repo_token_and_timeout():
    settings = Settings(use_real_github=True, github_token="tok", github_repo=REPO,
                        request_timeout_seconds=7)
    tracker = GitHubIssueTracker.from_settings(settings)
    assert tracker.repo == REPO and tracker._client.timeout.read == 7
    tracker.close()


def test_from_settings_without_token_fails():
    with pytest.raises(TrackerError, match="GITHUB_TOKEN"):
        GitHubIssueTracker.from_settings(Settings())


# --- Lectura -------------------------------------------------------------------------------

def test_get_issue_maps_fields(tracker_gh):
    issue = tracker_gh.get_issue(1)
    assert (issue.number, issue.title, issue.author, issue.state) == (1, "sync duplica notas", "ana", "open")
    assert issue.labels == ["bug"] and issue.comments == []


def test_get_issue_with_null_body(tracker_gh):
    assert tracker_gh.get_issue(2).body == ""


def test_get_issue_reads_every_page_of_comments(tracker_gh, gh):
    """El marcador puede estar en la página 2: `apply_triage` tiene que verlo."""
    gh.comments[1] = [{"user": {"login": "x"}, "body": f"c{i}"} for i in range(150)]
    gh.comments[1][-1]["body"] = "ok\n\n<!-- triage-agent:proposal=7 -->"
    gh.issues[1]["comments"] = 150
    issue = tracker_gh.get_issue(1)
    assert len(issue.comments) == 150
    assert issue.comments[-1].body.endswith("proposal=7 -->")
    assert len([r for r in gh.requests if r.url.path.endswith("/comments")]) == 2


@pytest.mark.parametrize("number", [404, 3])
def test_missing_issue_or_pull_request_is_not_found(tracker_gh, number):
    with pytest.raises(IssueNotFoundError):
        tracker_gh.get_issue(number)


def test_search_scopes_to_repo_and_issues(tracker_gh, gh):
    found = tracker_gh.search_issues("sync OR notas", limit=5)
    q = parse_qs(urlparse(str(gh.requests[0].url)).query)
    assert q["q"] == [f"repo:{REPO} is:issue sync OR notas"] and q["per_page"] == ["5"]
    assert [c.number for c in found] == [1] and found[0].labels == ["bug"]


def test_list_open_issues_skips_pull_requests(tracker_gh):
    assert [i.number for i in tracker_gh.list_open_issues()] == [1, 2]


def test_list_open_issues_oldest_first_like_the_fake(tracker_gh, gh):
    """GitHub devuelve los más nuevos primero; el tracker los ordena como el fake."""
    gh.issues = dict(reversed(list(gh.issues.items())))
    assert [i.number for i in tracker_gh.list_open_issues()] == [1, 2]


def test_list_labels_with_null_description(tracker_gh):
    labels = tracker_gh.list_labels()
    assert [label.name for label in labels][:2] == ["bug", "needs-info"]
    assert labels[0].description == ""


# --- Escritura -----------------------------------------------------------------------------

def test_add_labels_posts_existing_labels(tracker_gh, gh):
    tracker_gh.add_labels(2, ["bug", "area:cli"])
    assert gh.writes() == [("POST", f"{BASE}/issues/2/labels", {"labels": ["bug", "area:cli"]})]


def test_add_labels_rejects_unknown_labels_before_writing(tracker_gh, gh):
    """GitHub crearía `prioridad-alta` en silencio; el tracker lo frena (como el fake)."""
    with pytest.raises(TrackerError, match="prioridad-alta"):
        tracker_gh.add_labels(2, ["bug", "prioridad-alta"])
    assert gh.writes() == []


def test_add_comment_posts_the_body(tracker_gh, gh):
    tracker_gh.add_comment(2, "Hola\n\n<!-- triage-agent:proposal=1 -->")
    assert gh.writes() == [("POST", f"{BASE}/issues/2/comments",
                            {"body": "Hola\n\n<!-- triage-agent:proposal=1 -->"})]
    assert tracker_gh.get_issue(2).comments[0].author == "maintainer"


def test_close_issue_sends_state_reason(tracker_gh, gh):
    tracker_gh.close_issue(1, "duplicate")
    assert gh.writes() == [("PATCH", f"{BASE}/issues/1", {"state": "closed", "state_reason": "duplicate"})]
    assert tracker_gh.get_issue(1).state == "closed"


# --- Errores -------------------------------------------------------------------------------

@pytest.mark.parametrize("status, headers, error", [
    (401, None, TrackerError),
    (403, None, TrackerError),                                   # sin permiso
    (403, {"x-ratelimit-remaining": "0"}, TrackerTransientError),  # límite de uso
    (403, {"retry-after": "60"}, TrackerTransientError),         # límite secundario
    (422, None, TrackerError),
    (429, None, TrackerTransientError),
    (500, None, TrackerTransientError),
    (502, None, TrackerTransientError),
])
def test_http_errors_map_to_contract_errors(tracker_gh, gh, status, headers, error):
    gh.fail(status, headers, message="detalle de GitHub")
    with pytest.raises(error, match="detalle de GitHub") as exc:
        tracker_gh.add_comment(1, "x")
    assert type(exc.value) is error  # 403/422 no son IssueNotFoundError


def test_404_outside_an_issue_is_a_tracker_error(tracker_gh, gh):
    gh.fail(404, message="repo no encontrado")
    with pytest.raises(TrackerError) as exc:
        tracker_gh.list_labels()
    assert not isinstance(exc.value, IssueNotFoundError)


@pytest.mark.parametrize("exc", [httpx.ReadTimeout("lento"), httpx.ConnectError("sin red")])
def test_timeouts_and_network_errors_are_transient(tracker_gh, gh, exc):
    gh.raise_(exc)
    with pytest.raises(TrackerTransientError):
        tracker_gh.get_issue(1)


def test_transient_error_is_retried_by_read_tools(tracker_gh, gh):
    """`TrackerTransientError` es un `RetryableToolError`: get_issue (retries=1) se recupera."""
    from triage_agent.runtime.tools import ToolCall, ToolRegistry
    from triage_agent.memory.history import InMemoryTriageHistory
    from triage_agent.tools.read_tools import build_read_tools

    registry = ToolRegistry()
    for tool in build_read_tools(tracker_gh, InMemoryTriageHistory([])):
        registry.register(tool)
    gh.fail(502)
    result = registry.run(ToolCall(tool_name="get_issue", arguments={"issue_number": 1}))
    assert result.ok


# --- De punta a punta con el servicio ------------------------------------------------------

def test_service_retry_against_github_does_not_duplicate_the_comment(tracker_gh, gh, repo):
    """Aprobar → falla el cierre (502) después de comentar → reintento: un solo comentario."""
    from triage_agent.agent.fake_decider import ScriptedDecider
    from triage_agent.domain import ProposalStatus as S
    from triage_agent.service import TriageService

    script = [
        ("get_issue", {"issue_number": 2}),
        ("propose_triage", {"issue_number": 2, "issue_type": "bug", "labels": ["duplicate"],
                            "comment": "Parece el mismo problema que #1.", "close": True,
                            "duplicate_of": 1, "confidence": 0.9, "rationale": "Mismo síntoma."}),
    ]
    service = TriageService(tracker_gh, repo, lambda prompt, decls: ScriptedDecider(script))
    pid = {f.issue_number: f.proposal_id for f in service.fetch_issues()}[2]
    assert service.process_issue(pid).status == S.PENDING_REVIEW
    assert gh.writes() == []

    gh.fail(502, message="Bad Gateway", when=lambda request: request.method == "PATCH")
    assert service.approve(pid).status == S.APPLY_FAILED
    assert service.retry_apply(pid).status == S.APPLIED

    assert len(gh.comments[2]) == 1 and gh.issues[2]["state"] == "closed"
    assert [m for m, _, _ in gh.writes()] == ["POST", "POST", "PATCH", "POST", "PATCH"]
