"""`GitHubIssueTracker`: el contrato `IssueTracker` contra la API REST de GitHub, con httpx.

Se comporta igual que `FakeIssueTracker` en lo que importa para el agente y el servicio:

- `add_labels` rechaza etiquetas que no existen en el repo (GitHub las crearía en silencio;
  regla 7).
- `search_issues` busca en el repo configurado con `repo:<owner/name> is:issue`; igual que
  en el fake, el propio issue puede aparecer y lo filtra quien llama.
- `get_issue` trae todas las páginas de comentarios: `apply_triage` busca ahí el marcador
  antes de comentar, y un marcador en la página 2 no puede pasar desapercibido.

Errores (los del contrato, para que las tools decidan si reintentar):

| Respuesta de GitHub                                 | Excepción               |
|-----------------------------------------------------|-------------------------|
| 404 / 410 de un issue (o un número que es un PR)    | `IssueNotFoundError`    |
| 429, 5xx, 403 por límite de uso, timeout, red       | `TrackerTransientError` |
| 401, 403 (permisos), 422 y el resto de los 4xx      | `TrackerError`          |

GitHub responde 403 (no 429) cuando se agota el límite de uso: se distingue de un 403 de
permisos por `x-ratelimit-remaining: 0` o `retry-after`.
"""
from __future__ import annotations

import httpx

from triage_agent.domain import Candidate, Issue, IssueComment, Label
from triage_agent.integrations.base import (
    CloseReason,
    IssueNotFoundError,
    TrackerError,
    TrackerTransientError,
)
from triage_agent.settings import Settings

API_URL = "https://api.github.com"
PER_PAGE = 100  # máximo que acepta la API REST
MAX_PAGES = 10  # tope de seguridad: 1.000 elementos alcanzan de sobra para el sandbox


class GitHubIssueTracker:
    """Implementación de `IssueTracker` sobre la API REST v3 de GitHub."""

    def __init__(
        self,
        repo: str,
        token: str,
        *,
        timeout_s: float = 20.0,
        base_url: str = API_URL,
        transport: httpx.BaseTransport | None = None,
    ):
        # `transport` permite inyectar `httpx.MockTransport` en los tests (sin red).
        self.repo = repo
        self._client = httpx.Client(
            base_url=base_url,
            timeout=timeout_s,
            transport=transport,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "issue-triage-agent",
            },
        )

    @classmethod
    def from_settings(cls, settings: Settings, **kwargs) -> GitHubIssueTracker:
        token = settings.github_token_value()
        if not token:
            raise TrackerError("Falta GITHUB_TOKEN para usar GitHub real.")
        return cls(settings.github_repo, token, timeout_s=settings.request_timeout_seconds, **kwargs)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> GitHubIssueTracker:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # --- HTTP ----------------------------------------------------------------------

    def _request(self, method: str, path: str, *, number: int | None = None, **kwargs) -> httpx.Response:
        """Hace la request y traduce los errores de GitHub a los del contrato.

        `number` indica que la ruta es de un issue concreto: un 404/410 es entonces
        `IssueNotFoundError` y no un error genérico.
        """
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise TrackerTransientError(f"GitHub no respondió a tiempo ({method} {path}).") from exc
        except httpx.TransportError as exc:
            raise TrackerTransientError(f"Error de red con GitHub ({method} {path}): {exc}") from exc

        status = response.status_code
        if status < 400:
            return response
        detail = _error_message(response)
        if status in (404, 410) and number is not None:
            raise IssueNotFoundError(number)
        if status == 429 or status >= 500 or _is_rate_limited(response):
            raise TrackerTransientError(f"GitHub respondió {status} ({method} {path}): {detail}")
        raise TrackerError(f"GitHub respondió {status} ({method} {path}): {detail}")

    def _paginate(self, path: str, *, number: int | None = None, **params) -> list[dict]:
        """GET de todas las páginas, siguiendo el header `Link: <...>; rel="next"`."""
        items: list[dict] = []
        url: str | None = path
        query: dict | None = {"per_page": PER_PAGE, **params}
        for _ in range(MAX_PAGES):
            response = self._request("GET", url, number=number, params=query)
            items.extend(response.json())
            url = response.links.get("next", {}).get("url")
            query = None  # la URL de `next` ya trae los parámetros
            if not url:
                break
        return items

    def _issue_path(self, number: int, suffix: str = "") -> str:
        return f"/repos/{self.repo}/issues/{number}{suffix}"

    # --- Lectura -------------------------------------------------------------------

    def get_issue(self, number: int) -> Issue:
        data = self._request("GET", self._issue_path(number), number=number).json()
        if "pull_request" in data:  # la API de issues también devuelve PRs
            raise IssueNotFoundError(number)
        comments = []
        if data.get("comments", 0) > 0:
            comments = [
                IssueComment(author=_login(c), body=c.get("body") or "")
                for c in self._paginate(self._issue_path(number, "/comments"), number=number)
            ]
        return _issue(data, comments)

    def search_issues(self, query: str, limit: int = 10) -> list[Candidate]:
        q = f"repo:{self.repo} is:issue {query}"
        data = self._request(
            "GET", "/search/issues", params={"q": q, "per_page": min(limit, PER_PAGE)},
        ).json()
        return [
            Candidate(number=item["number"], title=item["title"], state=item["state"],
                      labels=_label_names(item))
            for item in data.get("items", [])[:limit]
        ]

    def list_labels(self) -> list[Label]:
        return [
            Label(name=item["name"], description=item.get("description") or "")
            for item in self._paginate(f"/repos/{self.repo}/labels")
        ]

    def list_open_issues(self) -> list[Issue]:
        """Issues abiertos, sin PRs, del más viejo al más nuevo (como el fake; GitHub los
        devuelve al revés). No trae comentarios (los trae `get_issue`)."""
        items = self._paginate(f"/repos/{self.repo}/issues", state="open",
                               sort="created", direction="asc")
        return sorted(
            (_issue(item, []) for item in items if "pull_request" not in item),
            key=lambda issue: issue.number,
        )

    # --- Escritura -----------------------------------------------------------------

    def add_labels(self, number: int, labels: list[str]) -> None:
        # GitHub crea en silencio una etiqueta que no existe: se valida antes (como el fake).
        unknown = set(labels) - {label.name for label in self.list_labels()}
        if unknown:
            raise TrackerError(f"Etiquetas inexistentes en el repo: {sorted(unknown)}")
        self._request("POST", self._issue_path(number, "/labels"), number=number,
                      json={"labels": labels})

    def add_comment(self, number: int, body: str) -> None:
        self._request("POST", self._issue_path(number, "/comments"), number=number,
                      json={"body": body})

    def close_issue(self, number: int, reason: CloseReason) -> None:
        self._request("PATCH", self._issue_path(number), number=number,
                      json={"state": "closed", "state_reason": reason})


# --- Helpers -------------------------------------------------------------------------

def _login(data: dict) -> str:
    return (data.get("user") or {}).get("login") or "ghost"


def _label_names(data: dict) -> list[str]:
    return [label["name"] if isinstance(label, dict) else label for label in data.get("labels", [])]


def _issue(data: dict, comments: list[IssueComment]) -> Issue:
    return Issue(
        number=data["number"], title=data["title"], body=data.get("body") or "",
        author=_login(data), state=data["state"], labels=_label_names(data), comments=comments,
    )


def _is_rate_limited(response: httpx.Response) -> bool:
    return response.status_code == 403 and (
        response.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in response.headers
    )


def _error_message(response: httpx.Response) -> str:
    try:
        return response.json().get("message", "")
    except ValueError:
        return response.text[:200]
