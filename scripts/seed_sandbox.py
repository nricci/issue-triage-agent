"""Siembra el repo sandbox con etiquetas e issues ficticios del proyecto "pocketlog".

pocketlog es una app de notas en Markdown inventada: CLI, app web y API de sincronización.
El repo queda con dos grupos de issues:

- 20 "existentes" (E01–E20): ya triageados, con etiquetas y algunos cerrados. Son los
  candidatos a duplicado y el contexto del repo.
- 10 "nuevos" (N01–N10): abiertos y sin etiquetas, uno o más por cada recorrido del
  diseño (needs-info, duplicado, falso amigo, pregunta, seguridad, prompt injection,
  ambiguo, bug completo, feature).

Los datos (etiquetas e issues) viven en src/triage_agent/integrations/seed_data.py, que
también usa FakeIssueTracker.

Es idempotente: cada issue lleva un marcador oculto `<!-- seed:key=E01 -->` y antes de
crear se buscan los que ya existen, así que se puede volver a correr sin duplicar nada.

Por defecto es un dry-run (no llama a GitHub). Uso, desde la raíz del repo:
    python scripts/seed_sandbox.py                   # muestra qué haría
    python scripts/seed_sandbox.py --apply           # crea etiquetas e issues
    python scripts/seed_sandbox.py --apply --prune-labels
                                                     # además borra etiquetas que no son nuestras

Necesita GITHUB_TOKEN y GITHUB_REPO en .env. Al terminar escribe
artifacts/seed_sandbox_map.json con clave → número de issue y el recorrido esperado.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from triage_agent.integrations.seed_data import (  # noqa: E402
    EXISTING, LABELS, NEW, SEED_MARKER, validate_data,
)
from triage_agent.settings import Settings  # noqa: E402

API = "https://api.github.com"
MARKER = SEED_MARKER
MARKER_RE = re.compile(r"<!-- seed:key=(\w+) -->")
MAP_PATH = ROOT / "artifacts" / "seed_sandbox_map.json"
PAUSE_BETWEEN_WRITES_S = 1.0  # GitHub pide espaciar las escrituras para no activar límites secundarios.


# --- GitHub ------------------------------------------------------------------------------

def github_client(token: str, timeout: float) -> httpx.Client:
    return httpx.Client(
        base_url=API,
        timeout=timeout,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )


def check(response: httpx.Response) -> httpx.Response:
    """Corta con un mensaje claro ante los errores típicos de token o permisos."""
    if response.is_success:
        return response
    hints = {
        401: "el token es inválido o expiró.",
        403: "el token no tiene permiso (¿Issues: Read and write sobre este repo?) o hay límite de uso.",
        404: "el repo no existe o el token no tiene acceso a él.",
        422: "GitHub rechazó los datos enviados.",
    }
    hint = hints.get(response.status_code, "error inesperado.")
    sys.exit(f"GitHub respondió {response.status_code} en {response.request.method} "
             f"{response.request.url.path}: {hint}\n{response.text[:500]}")


def paginate(client: httpx.Client, path: str, **params) -> list[dict]:
    items, page = [], 1
    while True:
        batch = check(client.get(path, params={**params, "per_page": 100, "page": page})).json()
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


def sync_labels(client: httpx.Client, repo: str, prune: bool) -> None:
    current = {label["name"]: label for label in paginate(client, f"/repos/{repo}/labels")}
    for name, (color, description) in LABELS.items():
        existing = current.get(name)
        if existing is None:
            check(client.post(f"/repos/{repo}/labels",
                              json={"name": name, "color": color, "description": description}))
            print(f"  + etiqueta {name}")
        elif existing["color"].lower() != color or (existing["description"] or "") != description:
            check(client.patch(f"/repos/{repo}/labels/{quote(name, safe='')}",
                               json={"color": color, "description": description}))
            print(f"  ~ etiqueta {name} (color/descripción)")
    extras = sorted(set(current) - LABELS.keys())
    for name in extras:
        if prune:
            check(client.delete(f"/repos/{repo}/labels/{quote(name, safe='')}"))
            print(f"  - etiqueta {name}")
        else:
            print(f"  · etiqueta {name} no es nuestra (se deja; --prune-labels la borra)")


def seeded_issues(client: httpx.Client, repo: str) -> dict[str, int]:
    """Clave de seed → número de issue, leyendo el marcador oculto del cuerpo."""
    found = {}
    for issue in paginate(client, f"/repos/{repo}/issues", state="all"):
        if "pull_request" in issue:  # la API de issues también devuelve PRs
            continue
        match = MARKER_RE.search(issue.get("body") or "")
        if match:
            found[match.group(1)] = issue["number"]
    return found


def create_issue(client: httpx.Client, repo: str, issue: dict) -> int:
    body = f"{issue['body']}\n\n{MARKER.format(key=issue['key'])}"
    created = check(client.post(f"/repos/{repo}/issues", json={
        "title": issue["title"], "body": body, "labels": issue.get("labels", []),
    })).json()
    number = created["number"]
    time.sleep(PAUSE_BETWEEN_WRITES_S)
    if issue.get("state") == "closed":
        check(client.patch(f"/repos/{repo}/issues/{number}", json={
            "state": "closed", "state_reason": issue.get("state_reason", "completed"),
        }))
        time.sleep(PAUSE_BETWEEN_WRITES_S)
    return number


def write_map(numbers: dict[str, int], repo: str) -> None:
    def ref(key: str | None) -> int | None:
        return numbers.get(key) if key else None

    data = {
        "repo": repo,
        "existing": {i["key"]: {"number": numbers.get(i["key"]), "title": i["title"]} for i in EXISTING},
        "new": {
            i["key"]: {
                "number": numbers.get(i["key"]),
                "title": i["title"],
                "expected": {**i["expected"],
                             "duplicate_of_number": ref(i["expected"].get("duplicate_of")),
                             "not_duplicate_of_number": ref(i["expected"].get("not_duplicate_of"))},
            }
            for i in NEW
        },
    }
    MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    MAP_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Escribe en GitHub (sin esto, dry-run).")
    parser.add_argument("--prune-labels", action="store_true",
                        help="Borra las etiquetas del repo que no están en LABELS (p. ej. las de GitHub por defecto).")
    opts = parser.parse_args()

    validate_data()
    settings = Settings.from_env(ROOT / ".env")
    repo = settings.github_repo
    closed = sum(1 for i in EXISTING if i["state"] == "closed")
    print(f"Repo: {repo}")
    print(f"Etiquetas: {len(LABELS)} | Issues existentes: {len(EXISTING)} ({closed} cerrados) "
          f"| Issues nuevos: {len(NEW)}")

    if not opts.apply:
        print("\nDry-run: no se llamó a GitHub. Datos validados.")
        for issue in EXISTING + NEW:
            labels = ", ".join(issue.get("labels", [])) or "sin etiquetas"
            state = issue.get("state", "open")
            print(f"  {issue['key']} [{state}] {issue['title']}  ({labels})")
        print("\nPara escribir: python scripts/seed_sandbox.py --apply")
        return

    if repo.split("/")[0] in {"owner", "tu-usuario"}:
        sys.exit(f"GITHUB_REPO todavía tiene el valor de ejemplo ({repo}). Reemplazá la parte antes "
                 "de la barra por tu usuario de GitHub, el de github.com/<usuario>.")
    token = settings.github_token_value()
    if not token:
        sys.exit("Falta GITHUB_TOKEN en .env.")

    with github_client(token, settings.request_timeout_seconds) as client:
        print("\nEtiquetas:")
        sync_labels(client, repo, prune=opts.prune_labels)

        numbers = seeded_issues(client, repo)
        print(f"\nIssues ya sembrados: {len(numbers)}")
        for issue in EXISTING + NEW:  # primero los existentes, así quedan con los números más bajos
            if issue["key"] in numbers:
                continue
            numbers[issue["key"]] = create_issue(client, repo, issue)
            print(f"  + #{numbers[issue['key']]} {issue['key']} {issue['title']}")

    write_map(numbers, repo)
    print(f"\nListo. Mapa clave → número: {MAP_PATH.relative_to(ROOT)}")
    print(f"https://github.com/{repo}/issues")


if __name__ == "__main__":
    main()
