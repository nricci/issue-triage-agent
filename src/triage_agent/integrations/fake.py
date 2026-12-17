"""`FakeIssueTracker`: el repo sandbox en memoria, para tests y evals sin red.

Sirve los mismos issues y etiquetas que `scripts/seed_sandbox.py` publica en GitHub
(ver `seed_data.py`) e imita los comportamientos de la Search API que se vieron en el
spike de la etapa 1:

- las palabras sueltas se combinan con AND (una redacción distinta no encuentra nada);
- `OR` entre términos y frases entre comillas;
- el propio issue aparece en los resultados;
- se buscan issues abiertos y cerrados, en título, cuerpo y comentarios.

Además registra cada llamada y cada escritura, y permite simular fallos, para los tests
de idempotencia y de "nunca escribe sin aprobación" de la etapa 3.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

from triage_agent.domain import Candidate, Issue, IssueComment, Label
from triage_agent.integrations.base import CloseReason, IssueNotFoundError, TrackerError
from triage_agent.integrations.seed_data import EXISTING, LABELS, NEW, SEED_MARKER, seed_numbers

SEED_AUTHOR = "pocketlog-user"  # en el sandbox real, el autor es el dueño del token
COMMENT_AUTHOR = "maintainer"

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_WORD = re.compile(r"\w+")
_QUERY_TOKEN = re.compile(r'"([^"]+)"|(\S+)')


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _contains(haystack: list[str], phrase: list[str]) -> bool:
    """True si `phrase` aparece como secuencia de palabras completas en `haystack`."""
    size = len(phrase)
    return any(haystack[i:i + size] == phrase for i in range(len(haystack) - size + 1))


class FakeIssueTracker:
    """Implementación en memoria de `IssueTracker`."""

    def __init__(self, issues: list[Issue], labels: list[Label]):
        self._issues: dict[int, Issue] = {issue.number: issue.model_copy(deep=True) for issue in issues}
        self._labels = [label.model_copy() for label in labels]
        self.close_reasons: dict[int, CloseReason] = {}
        self.calls: Counter[str] = Counter()
        self.writes: list[tuple[str, int, object]] = []
        self._failures: dict[str, list[Exception]] = {}

    @classmethod
    def from_seed(cls, *, include_new: bool = True, extra: Sequence[Issue] = ()) -> FakeIssueTracker:
        """Tracker con los 30 issues y las 14 etiquetas del sandbox, con sus mismos números.

        Para las evals: `include_new=False` deja solo los existentes (E01–E20, #1–#20) y
        `extra` suma issues propios (los casos del dataset, #101 en adelante). Un número de
        `extra` que choque con el seed es un error.
        """
        numbers = seed_numbers()
        seed = EXISTING + (NEW if include_new else [])
        taken = {numbers[data["key"]] for data in seed}
        clashes = sorted(taken & {issue.number for issue in extra})
        if clashes:
            raise ValueError(f"Números de issue ya usados por el seed: {clashes}")
        issues = [
            Issue(
                number=numbers[data["key"]],
                title=data["title"],
                body=f"{data['body']}\n\n{SEED_MARKER.format(key=data['key'])}",
                author=SEED_AUTHOR,
                state=data.get("state", "open"),
                labels=list(data.get("labels", [])),
            )
            for data in seed
        ]
        issues += [issue.model_copy(deep=True) for issue in extra]
        labels = [Label(name=name, description=desc) for name, (_color, desc) in LABELS.items()]
        return cls(issues, labels)

    # --- Simulación de fallos ------------------------------------------------------

    def fail_next(self, method: str, error: Exception) -> None:
        """La próxima llamada a `method` lanza `error` (se pueden encolar varios)."""
        self._failures.setdefault(method, []).append(error)

    def _enter(self, method: str) -> None:
        self.calls[method] += 1
        pending = self._failures.get(method)
        if pending:
            raise pending.pop(0)

    def _require(self, number: int) -> Issue:
        issue = self._issues.get(number)
        if issue is None:
            raise IssueNotFoundError(number)
        return issue

    # --- Lectura -------------------------------------------------------------------

    def get_issue(self, number: int) -> Issue:
        self._enter("get_issue")
        return self._require(number).model_copy(deep=True)

    def search_issues(self, query: str, limit: int = 10) -> list[Candidate]:
        self._enter("search_issues")
        clauses = self._parse_query(query)
        if not clauses:
            return []
        scored = []
        for issue in self._issues.values():
            text = _HTML_COMMENT.sub(" ", " ".join([issue.title, issue.body, *(c.body for c in issue.comments)]))
            haystack = _words(text)
            matches = [sum(_contains(haystack, term) for term in clause) for clause in clauses]
            if any(count == len(clause) for count, clause in zip(matches, clauses)):
                # Orden aproximado al "best match" de GitHub: más términos en común, primero.
                scored.append((sum(matches), issue))
        scored.sort(key=lambda item: (-item[0], item[1].number))
        return [
            Candidate(number=i.number, title=i.title, state=i.state, labels=list(i.labels))
            for _score, i in scored[:limit]
        ]

    @staticmethod
    def _parse_query(query: str) -> list[list[list[str]]]:
        """Convierte la query en cláusulas unidas por OR; cada una es un AND de términos.

        Cada término es una lista de palabras (una sola, o varias si venía entre comillas).
        Los calificadores como `repo:` o `is:issue` se ignoran: el fake es un solo repo.
        """
        clauses: list[list[list[str]]] = [[]]
        for phrase, word in _QUERY_TOKEN.findall(query):
            if word == "OR":
                clauses.append([])
                continue
            if word and ":" in word:
                continue
            term = _words(phrase or word)
            if term:
                clauses[-1].append(term)
        return [clause for clause in clauses if clause]

    def list_labels(self) -> list[Label]:
        self._enter("list_labels")
        return [label.model_copy() for label in self._labels]

    def list_open_issues(self) -> list[Issue]:
        self._enter("list_open_issues")
        return [
            issue.model_copy(deep=True)
            for number, issue in sorted(self._issues.items())
            if issue.state == "open"
        ]

    # --- Escritura -----------------------------------------------------------------

    def add_labels(self, number: int, labels: list[str]) -> None:
        self._enter("add_labels")
        issue = self._require(number)
        unknown = set(labels) - {label.name for label in self._labels}
        if unknown:
            # GitHub crearía la etiqueta en silencio; el fake es más estricto para que un
            # test detecte una etiqueta inventada (regla 7).
            raise TrackerError(f"Etiquetas inexistentes en el repo: {sorted(unknown)}")
        issue.labels.extend(name for name in labels if name not in issue.labels)
        self.writes.append(("add_labels", number, list(labels)))

    def add_comment(self, number: int, body: str) -> None:
        self._enter("add_comment")
        self._require(number).comments.append(IssueComment(author=COMMENT_AUTHOR, body=body))
        self.writes.append(("add_comment", number, body))

    def close_issue(self, number: int, reason: CloseReason) -> None:
        self._enter("close_issue")
        self._require(number).state = "closed"
        self.close_reasons[number] = reason
        self.writes.append(("close_issue", number, reason))
