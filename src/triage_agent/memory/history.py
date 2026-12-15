"""Historial de correcciones del maintainer: contrato y versión en memoria.

`recall_triage_history` depende solo de `TriageHistory`. En la etapa 3 el repositorio
SQLite cumple el mismo contrato y reemplaza a `InMemoryTriageHistory` sin tocar la tool.
"""
from __future__ import annotations

import re
from typing import Protocol, runtime_checkable

from triage_agent.domain import TriageCorrection

_WORD = re.compile(r"\w+")


def _words(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.lower()) if len(word) > 2}


@runtime_checkable
class TriageHistory(Protocol):
    """Guarda correcciones y devuelve las más parecidas a un texto."""

    def record(self, correction: TriageCorrection) -> None:
        """Agrega una corrección (la registra el servicio cuando el maintainer edita)."""
        ...

    def search(self, query: str, limit: int = 3) -> list[TriageCorrection]:
        """Correcciones más parecidas a `query`, de la más a la menos parecida."""
        ...


class InMemoryTriageHistory:
    """Implementación en memoria: parecido = palabras en común con el título y la nota."""

    def __init__(self, corrections: list[TriageCorrection] | None = None):
        self._corrections: list[TriageCorrection] = [c.model_copy() for c in corrections or []]

    def record(self, correction: TriageCorrection) -> None:
        self._corrections.append(correction.model_copy())

    def search(self, query: str, limit: int = 3) -> list[TriageCorrection]:
        return rank_corrections(self._corrections, query, limit)


def rank_corrections(
    corrections: list[TriageCorrection], query: str, limit: int,
) -> list[TriageCorrection]:
    """Ordena por parecido (palabras en común con el título y la nota) y corta en `limit`.

    `corrections` va de la más vieja a la más nueva: ante empate gana la más reciente.
    La comparten `InMemoryTriageHistory` y el repositorio SQLite.
    """
    wanted = _words(query)
    scored = [
        (len(wanted & _words(f"{c.issue_title} {c.note}")), index, c)
        for index, c in enumerate(corrections)
    ]
    scored.sort(key=lambda item: (-item[0], -item[1]))
    return [c.model_copy() for score, _index, c in scored if score > 0][:limit]
