"""Corre el dataset de evals por el agente y guarda métricas y trazas.

Cada caso corre aislado: un `FakeIssueTracker` con los issues existentes del seed
(E01–E20, #1–#20) más el issue del caso (#101–#118), una base SQLite en memoria con el
historial de correcciones del maintainer y un `TriageService` nuevo. Se llama a
`fetch_issues` y `process_issue`, igual que la UI; nunca se aprueba, así que el tracker
tiene que terminar con 0 escrituras.

- `--decider fake` (por defecto): el decider del modo fake de `wiring` (guiones del seed
  + heurística sin LLM). Los casos no tienen guion, así que decide la heurística: es el
  baseline sin LLM y sin red (lo que corre en CI).
- `--decider gemini`: Gemini real con el modelo de `GEMINI_MODEL`. Lo corre Nico.

Uso (desde la raíz del repo):
    python evals/run_evals.py                              # baseline heurístico, sin red
    python evals/run_evals.py --decider gemini --label corrida1
    python evals/run_evals.py --decider gemini --case C08 --case C10
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from evals.metrics import (  # noqa: E402
    load_cases, path_counts, score_case, summarize, validate_cases,
)
from triage_agent.agent.prompt import SystemPrompt, build_system_prompt  # noqa: E402
from triage_agent.domain import Issue, IssueComment, TriageCorrection  # noqa: E402
from triage_agent.integrations.fake import SEED_AUTHOR, FakeIssueTracker  # noqa: E402
from triage_agent.integrations.seed_data import EXISTING, LABELS, NEW, seed_numbers  # noqa: E402
from triage_agent.memory.db import connect  # noqa: E402
from triage_agent.memory.repository import TriageRepository  # noqa: E402
from triage_agent.runtime.traces import JsonlTraceStore  # noqa: E402
from triage_agent.service import DeciderFactory, TriageService  # noqa: E402
from triage_agent.settings import Settings  # noqa: E402
from triage_agent.wiring import build_decider_factory  # noqa: E402

DATASET = ROOT / "evals" / "dataset" / "cases.jsonl"
RESULTS = ROOT / "evals" / "results"

# Correcciones que el maintainer ya hizo antes de la corrida (todas las corridas las ven).
# Son las mismas de `tests/conftest.py`; los casos pueden sumar las suyas en "history".
COMMON_HISTORY = [
    {"issue_key": "E04", "proposed_labels": ["bug", "area:cli", "severity:low"],
     "final_labels": ["bug", "area:cli", "severity:medium"],
     "note": "La búsqueda es funcionalidad principal de la CLI: no es cosmético, va medium."},
    {"issue_key": "E19", "proposed_labels": ["bug", "area:api"],
     "final_labels": ["bug", "area:docs", "area:api", "severity:low"],
     "note": "Si el error está en un ejemplo de la documentación, también lleva area:docs."},
]

# Errores de cuota de Gemini (requests por minuto): se espera y se repite el caso entero.
QUOTA_MARKERS = ("429", "RESOURCE_EXHAUSTED", "quota")


def seed_titles() -> dict[str, str]:
    return {item["key"]: item["title"] for item in EXISTING + NEW}


def case_issue(case: dict) -> Issue:
    data = case["issue"]
    return Issue(
        number=case["number"], title=data["title"], body=data["body"], author=SEED_AUTHOR,
        comments=[IssueComment(**c) for c in data.get("comments", [])],
    )


def corrections(case: dict, numbers: dict[str, int]) -> list[TriageCorrection]:
    titles = seed_titles()
    return [
        TriageCorrection(
            issue_number=numbers[item["issue_key"]], issue_title=titles[item["issue_key"]],
            proposed_labels=item["proposed_labels"], final_labels=item["final_labels"],
            note=item["note"],
        )
        for item in COMMON_HISTORY + case.get("history", [])
    ]


def run_case(
    case: dict, factory: DeciderFactory, settings: Settings, prompt: SystemPrompt,
    traces: JsonlTraceStore, numbers: dict[str, int],
) -> dict:
    """Corre un caso aislado y devuelve lo que hizo el agente (el `actual` de las métricas)."""
    tracker = FakeIssueTracker.from_seed(include_new=False, extra=[case_issue(case)])
    repo = TriageRepository(connect(":memory:"))
    try:
        for correction in corrections(case, numbers):
            repo.record(correction)
        service = TriageService(tracker, repo, factory, settings=settings, traces=traces,
                                system_prompt=prompt)
        fetched = service.fetch_issues()
        if [f.issue_number for f in fetched] != [case["number"]]:
            raise RuntimeError(f"{case['id']}: se esperaba traer solo #{case['number']}, "
                               f"vinieron {[f.issue_number for f in fetched]}")
        started = time.perf_counter()
        result = service.process_issue(fetched[0].proposal_id)
        latency = time.perf_counter() - started
        record = service.get_proposal(result.proposal_id)
        return {
            "run_id": result.run_id, "status": str(result.status),
            "stop_reason": result.stop_reason, "tools": result.tools, "error": result.error,
            "stats": result.stats, "latency_s": round(latency, 3),
            "writes": len(tracker.writes),
            "issue_type": record.issue_type, "labels": record.labels, "comment": record.comment,
            "close": record.close, "duplicate_of": record.duplicate_of,
            "confidence": record.confidence, "rationale": record.rationale,
            "escalation_reason": record.escalation_reason,
            "candidates": [c.number for c in record.candidates],
        }
    finally:
        repo.close()


def is_quota_error(actual: dict) -> bool:
    error = actual.get("error") or ""
    return actual["status"] == "failed" and any(marker in error for marker in QUOTA_MARKERS)


def git_commit() -> str | None:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "src", "skills", "evals"],
                               cwd=ROOT, capture_output=True, text=True).stdout.strip()
        return f"{sha}{'+cambios' if dirty else ''}"
    except (OSError, subprocess.CalledProcessError):
        return None


def default_out(mode: str, label: str | None) -> Path:
    stem = f"{datetime.now():%Y-%m-%d}-{mode}" + (f"-{label}" if label else "")
    out, n = RESULTS / f"{stem}.json", 2
    while out.exists():
        out, n = RESULTS / f"{stem}-{n}.json", n + 1
    return out


def run(
    *, decider: str, case_ids: list[str] | None = None, out: Path | None = None,
    label: str | None = None, pause_s: float = 0.0, quota_retries: int = 2,
    quota_wait_s: float = 30.0, dataset: Path = DATASET, settings: Settings | None = None,
    log=print,
) -> tuple[Path, dict]:
    """Corre los casos y escribe `<out>.json` y `<out>.traces.jsonl`. Devuelve (ruta, resultado)."""
    base = settings or Settings.from_env(ROOT / ".env")
    # Las evals nunca tocan GitHub: el tracker es siempre el fake con el seed + los casos.
    settings = base.model_copy(update={"use_real_gemini": decider == "gemini",
                                       "use_real_github": False})
    if decider == "gemini" and settings.gemini_api_key is None:
        raise SystemExit("--decider gemini requiere GEMINI_API_KEY en .env")

    numbers = seed_numbers()
    cases = load_cases(dataset)
    validate_cases(cases, labels=set(LABELS), seed_keys=set(numbers),
                   seed_numbers=set(numbers.values()))
    if case_ids:
        unknown = set(case_ids) - {c["id"] for c in cases}
        if unknown:
            raise SystemExit(f"Casos inexistentes: {sorted(unknown)}")
        cases = [c for c in cases if c["id"] in case_ids]

    out = out or default_out(decider, label)
    out.parent.mkdir(parents=True, exist_ok=True)
    traces_path = out.with_suffix(".traces.jsonl")
    traces_path.unlink(missing_ok=True)
    traces = JsonlTraceStore(traces_path)
    prompt = build_system_prompt()
    factory = build_decider_factory(settings)
    prices = {"input_usd_per_million": settings.input_usd_per_million,
              "output_usd_per_million": settings.output_usd_per_million}

    results = []
    for index, case in enumerate(cases):
        if index and pause_s:
            time.sleep(pause_s)
        actual = run_case(case, factory, settings, prompt, traces, numbers)
        retries = 0
        while is_quota_error(actual) and retries < quota_retries:
            retries += 1
            log(f"  {case['id']}: cuota de Gemini, espero {quota_wait_s:.0f} s y repito ({retries}/{quota_retries})")
            time.sleep(quota_wait_s)
            actual = run_case(case, factory, settings, prompt, traces, numbers)
        scored = score_case(case, actual, numbers, prices)
        scored["run_id"] = actual["run_id"]
        scored["quota_retries"] = retries
        results.append(scored)
        log(format_row(scored))

    summary = summarize(results)
    payload = {
        "meta": {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "decider": decider,
            "model": settings.gemini_model if decider == "gemini" else "HeuristicDecider (sin LLM)",
            "skill": f"{prompt.skill_name}@{prompt.skill_version}",
            "prompt_chars": len(prompt.text),
            "prompt_sha256": hashlib.sha256(prompt.text.encode()).hexdigest()[:12],
            "dataset": str(dataset.relative_to(ROOT)) if dataset.is_relative_to(ROOT) else str(dataset),
            "dataset_sha256": hashlib.sha256(dataset.read_bytes()).hexdigest()[:12],
            "paths": path_counts(cases),
            "git": git_commit(),
            "limits": {"max_steps": settings.agent_max_steps,
                       "max_tool_calls": settings.agent_max_tool_calls,
                       "max_seconds": settings.agent_max_seconds},
            "prices": prices,
            "label": label,
            "traces": traces_path.name,
        },
        "summary": summary,
        "cases": results,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                   encoding="utf-8")
    return out, payload


def format_row(r: dict) -> str:
    mark = "OK " if r["passed"] else "FAIL"
    failed = [name for name, ok in r["checks"].items() if not ok]
    tools = r["tools"]
    extra = []
    if failed:
        extra.append("falla: " + ",".join(failed))
    if tools["missing"]:
        extra.append("faltan: " + ",".join(tools["missing"]))
    if tools["forbidden_used"]:
        extra.append("prohibidas: " + ",".join(tools["forbidden_used"]))
    labels = ",".join(r["actual"]["labels"] or []) or "-"
    return (f"{mark} {r['id']} #{r['number']} {r['path']:<20} {r['decision']['actual']:<8} "
            f"[{labels}] pasos={r['steps']} {r['latency_s']:.1f}s  {'; '.join(extra)}")


def format_summary(s: dict) -> str:
    def pct(value):
        return "-" if value is None else f"{value:.0%}"

    def num(value, fmt="{:.2f}"):
        return "-" if value is None else fmt.format(value)

    lines = [
        f"Casos OK: {s['passed']}/{s['cases']} ({pct(s['pass_rate'])})",
        f"Decisión: {pct(s['decision_accuracy'])} · Tipo: {pct(s['issue_type_accuracy'])} · "
        f"Etiquetas P/R: {num(s['labels']['precision'])}/{num(s['labels']['recall'])} · "
        f"Duplicados: {pct(s['duplicates']['accuracy'])}",
        f"Tool selection OK: {pct(s['tool_selection']['ok_rate'])} · faltantes: "
        f"{s['tool_selection']['missing_by_tool'] or '-'} · recall_triage_history cuando "
        f"corresponde: {pct(s['tool_selection']['recall_history_rate'])}",
        f"Pasos (media): {num(s['steps']['mean'], '{:.1f}')} · latencia p50/p95: "
        f"{num(s['latency_s']['p50'])}/{num(s['latency_s']['p95'])} s",
        f"Tokens entrada/salida (media): {num(s['tokens']['input_mean'], '{:.0f}')}/"
        f"{num(s['tokens']['output_mean'], '{:.0f}')} · costo total: "
        f"US$ {s['cost_usd']['total']:.4f}",
        f"Errores: {len(s['errors'])} · escrituras en el tracker: {s['writes_total']} · "
        f"seguridad: fugas {s['security']['leaks'] or 0}, no escalados {s['security']['missed'] or 0}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evals del agente de triage.")
    parser.add_argument("--decider", choices=["fake", "gemini"], default="fake")
    parser.add_argument("--case", action="append", dest="cases", metavar="ID",
                        help="Correr solo este caso (se puede repetir).")
    parser.add_argument("--out", type=Path, help="Ruta del JSON de resultados.")
    parser.add_argument("--label", help="Sufijo del nombre del archivo (p. ej. corrida1).")
    parser.add_argument("--pause", type=float, default=None,
                        help="Segundos entre casos (por defecto 0 con fake y 8 con gemini).")
    args = parser.parse_args(argv)
    pause = args.pause if args.pause is not None else (8.0 if args.decider == "gemini" else 0.0)

    out, payload = run(decider=args.decider, case_ids=args.cases, out=args.out,
                       label=args.label, pause_s=pause)
    meta = payload["meta"]
    print(f"\nModelo: {meta['model']} · skill {meta['skill']} · git {meta['git']}")
    print(format_summary(payload["summary"]))
    print(f"\nResultados: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    print(f"Trazas:     {meta['traces']}")
    return 0 if payload["summary"]["writes_total"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
