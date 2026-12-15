"""Spike GitHub (etapa 1): ¿la API REST alcanza para las tools del agente y para apply_triage?

Descartable: no se testea ni se importa desde src/. Qué valida:

1. Listar issues del sandbox (base de get_issue y del "traer issues" de la UI).
2. Buscar por texto (base de search_similar_issues): ¿la búsqueda de GitHub encuentra los
   duplicados sembrados, incluso el redactado distinto?
3. Comentar con el marcador oculto `<!-- triage-agent:proposal=<id> -->` y verificarlo
   antes de reintentar (la idempotencia de apply_triage, regla 3 de CLAUDE.md).

Por defecto solo lee. La escritura se pide explícitamente y va sobre un issue cerrado
(#9 por defecto), para no ensuciar los issues nuevos que va a triagear el agente.

Uso (desde la raíz del repo, con GITHUB_TOKEN y GITHUB_REPO en .env):
    python scripts/spikes/github_api.py                 # listar + buscar (solo lectura)
    python scripts/spikes/github_api.py --comment       # comenta con marcador (2 veces: la 2.ª no escribe)
    python scripts/spikes/github_api.py --cleanup       # borra los comentarios del spike
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from triage_agent.settings import Settings  # noqa: E402

API = "https://api.github.com"
PROPOSAL_ID = "spike-github-1"  # fijo a propósito: correr dos veces debe dar un solo comentario
MARKER = f"<!-- triage-agent:proposal={PROPOSAL_ID} -->"
ANY_MARKER_RE = re.compile(r"<!-- triage-agent:proposal=([\w-]+) -->")

# Búsquedas como las haría el agente para los issues nuevos del seed: (para qué, query, esperado).
SEARCHES = [
    ("N01 → duplicado de #1", "notas duplicadas sincronizar", 1),
    ("N10 → duplicado de #12 (otra redacción)", "Too Many Requests sync", 12),
    ("N10 con sus propias palabras", "sync importar notas", 12),
    ("N03 → falso amigo de #3", "sesión expira", 3),
]


def client_from_settings() -> tuple[httpx.Client, str]:
    settings = Settings.from_env(ROOT / ".env")
    token = settings.github_token_value()
    if not token:
        sys.exit("Falta GITHUB_TOKEN en .env")
    client = httpx.Client(base_url=API, timeout=settings.request_timeout_seconds, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    return client, settings.github_repo


def get(client: httpx.Client, path: str, **params) -> httpx.Response:
    started = time.perf_counter()
    response = client.get(path, params=params)
    elapsed = (time.perf_counter() - started) * 1000
    remaining = response.headers.get("x-ratelimit-remaining")
    print(f"  GET {path} → {response.status_code} ({elapsed:.0f} ms, quedan {remaining} requests)")
    response.raise_for_status()
    return response


def list_issues(client: httpx.Client, repo: str) -> None:
    print("\n1) Listar issues abiertos")
    issues = [i for i in get(client, f"/repos/{repo}/issues", state="open", per_page=100).json()
              if "pull_request" not in i]
    unlabeled = [i for i in issues if not i["labels"]]
    print(f"  {len(issues)} abiertos, {len(unlabeled)} sin etiquetas (los nuevos a triagear):")
    for issue in unlabeled:
        print(f"    #{issue['number']} {issue['title']}")


def search(client: httpx.Client, repo: str) -> None:
    print("\n2) Buscar por texto (Search API: límite propio de 30 requests/min)")
    for purpose, query, expected in SEARCHES:
        q = f"repo:{repo} is:issue {query}"
        items = get(client, "/search/issues", q=q, per_page=5).json()["items"]
        numbers = [i["number"] for i in items]
        mark = "✅" if expected in numbers else "❌"
        print(f"  {mark} {purpose}\n     q='{query}' → {numbers or 'sin resultados'}")


def find_marker(client: httpx.Client, repo: str, number: int) -> dict | None:
    comments = get(client, f"/repos/{repo}/issues/{number}/comments", per_page=100).json()
    return next((c for c in comments if MARKER in (c.get("body") or "")), None)


def comment_once(client: httpx.Client, repo: str, number: int) -> None:
    """Comenta solo si el marcador no está: lo que hará apply_triage antes de reintentar."""
    existing = find_marker(client, repo, number)
    if existing:
        print(f"  = Ya existe el comentario con el marcador (id {existing['id']}): no se escribe de nuevo.")
        return
    body = ("Comentario de prueba del spike de GitHub (triage-agent). Se puede borrar.\n\n" + MARKER)
    response = client.post(f"/repos/{repo}/issues/{number}/comments", json={"body": body})
    response.raise_for_status()
    created = response.json()
    stored = ANY_MARKER_RE.search(created["body"])
    print(f"  + Comentario creado (id {created['id']}): {created['html_url']}")
    print(f"    ¿El marcador quedó guardado tal cual? {'sí' if stored else 'NO'} "
          f"(en la web no se ve: es un comentario HTML)")


def cleanup(client: httpx.Client, repo: str, number: int) -> None:
    comments = get(client, f"/repos/{repo}/issues/{number}/comments", per_page=100).json()
    ours = [c for c in comments if MARKER in (c.get("body") or "")]
    for c in ours:
        client.delete(f"/repos/{repo}/issues/comments/{c['id']}").raise_for_status()
        print(f"  - Borrado el comentario {c['id']}")
    if not ours:
        print("  No hay comentarios del spike.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--comment", action="store_true", help="Comenta con marcador (dos intentos).")
    parser.add_argument("--cleanup", action="store_true", help="Borra los comentarios del spike.")
    parser.add_argument("--issue", type=int, default=9, help="Issue donde comentar (default: #9, cerrado).")
    opts = parser.parse_args()

    client, repo = client_from_settings()
    print(f"Repo: {repo}")
    with client:
        if opts.cleanup:
            print(f"\nBorrar comentarios del spike en #{opts.issue}")
            cleanup(client, repo, opts.issue)
            return
        list_issues(client, repo)
        search(client, repo)
        if opts.comment:
            print(f"\n3) Comentar con marcador en #{opts.issue}: dos intentos seguidos")
            for attempt in (1, 2):
                print(f" Intento {attempt}:")
                comment_once(client, repo, opts.issue)
        else:
            print("\n3) Escritura omitida (usar --comment).")


if __name__ == "__main__":
    main()
